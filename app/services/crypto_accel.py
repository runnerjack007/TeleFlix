"""Fast Telegram (MTProto) AES-256-IGE for Telethon, using the OpenSSL that ships with Python.

Telethon encrypts and decrypts every Telegram message, including every chunk of a
streamed video, with AES-IGE. It uses the first backend it finds:

1. ``cryptg``, a compiled extension that is installed separately;
2. OpenSSL, if ``ctypes.util.find_library("ssl")`` locates it;
3. pure Python (``pyaes``), which is hundreds of times slower.

On Windows, step 2 never succeeds. Smart App Control may also block ``cryptg``
because its binary is unsigned. Python's own ``libcrypto`` DLL, which backs the
``ssl`` module and is signed by the Python Software Foundation on official builds,
exports ``AES_ige_encrypt``. :func:`install_openssl_ige` connects it to Telethon
through Telethon's existing ``telethon.crypto.libssl`` hooks. It first proves the
DLL produces exactly what Telethon's pure-Python code produces, and that Telethon
really calls it. If anything is off, Telethon keeps its own behaviour.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path
from typing import Any

from telethon.crypto import aes as telethon_aes
from telethon.crypto import libssl as telethon_libssl

logger = logging.getLogger(__name__)

PURE_PYTHON = "pure Python (slow)"
CRYPTG = "cryptg"
TELETHON_LIBSSL = "OpenSSL (found by Telethon)"

_BLOCK_SIZE = 16
_IV_SIZE = 32
_AES_ENCRYPT = 1
_AES_DECRYPT = 0
_AES_MAXNR = 14
_OPENSSL_VERSION = 0


class _AesKey(ctypes.Structure):
    """Mirror of OpenSSL's ``AES_KEY`` from ``openssl/aes.h``."""

    _fields_ = [
        ("rd_key", ctypes.c_uint32 * (4 * (_AES_MAXNR + 1))),
        ("rounds", ctypes.c_int),
    ]


def _as_bytes(value: Any) -> bytes:
    return value if type(value) is bytes else bytes(value)


def _openssl_version(lib: ctypes.CDLL) -> str:
    try:
        version_fn = lib.OpenSSL_version
    except AttributeError:
        return "OpenSSL"
    version_fn.argtypes = [ctypes.c_int]
    version_fn.restype = ctypes.c_char_p
    raw = version_fn(_OPENSSL_VERSION)
    return raw.decode("ascii", "replace") if raw else "OpenSSL"


class OpenSslIge:
    """AES-IGE encryption and decryption through an OpenSSL ``libcrypto`` loaded by absolute path."""

    def __init__(self, library_path: Path) -> None:
        self.library_path = Path(library_path)
        lib = ctypes.CDLL(str(self.library_path))
        try:
            set_encrypt_key = lib.AES_set_encrypt_key
            set_decrypt_key = lib.AES_set_decrypt_key
            ige = lib.AES_ige_encrypt
        except AttributeError as exc:
            raise OSError(f"{self.library_path.name} does not export the AES-IGE functions") from exc

        for set_key in (set_encrypt_key, set_decrypt_key):
            set_key.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(_AesKey)]
            set_key.restype = ctypes.c_int
        ige.argtypes = [
            ctypes.c_char_p,  # in
            ctypes.c_void_p,  # out
            ctypes.c_size_t,  # length, must be a multiple of 16
            ctypes.POINTER(_AesKey),
            ctypes.c_void_p,  # ivec: 32 bytes, updated in place
            ctypes.c_int,  # AES_ENCRYPT or AES_DECRYPT
        ]
        ige.restype = None

        self._set_encrypt_key = set_encrypt_key
        self._set_decrypt_key = set_decrypt_key
        self._ige = ige
        self.version = _openssl_version(lib)

    def describe(self) -> str:
        return f"{self.version} ({self.library_path})"

    def encrypt_ige(self, plain_text: Any, key: Any, iv: Any) -> bytes:
        return self._process(plain_text, key, iv, encrypt=True)

    def decrypt_ige(self, cipher_text: Any, key: Any, iv: Any) -> bytes:
        return self._process(cipher_text, key, iv, encrypt=False)

    def _process(self, data: Any, key: Any, iv: Any, *, encrypt: bool) -> bytes:
        data, key, iv = _as_bytes(data), _as_bytes(key), _as_bytes(iv)
        if len(key) not in (16, 24, 32):
            raise ValueError(f"AES key must be 16, 24 or 32 bytes, got {len(key)}")
        if len(iv) != _IV_SIZE:
            raise ValueError(f"AES-IGE needs a {_IV_SIZE}-byte IV, got {len(iv)}")

        # Like Telethon's pure-Python code, ignore a trailing partial block.
        # OpenSSL would abort the whole process on a length that isn't a multiple of 16.
        length = len(data) - len(data) % _BLOCK_SIZE
        if length == 0:
            return b""
        if length != len(data):
            data = data[:length]

        aes_key = _AesKey()
        set_key = self._set_encrypt_key if encrypt else self._set_decrypt_key
        if set_key(key, len(key) * 8, ctypes.byref(aes_key)) != 0:
            raise ValueError("OpenSSL rejected the AES key")
        out = ctypes.create_string_buffer(length)
        iv_buffer = ctypes.create_string_buffer(iv, _IV_SIZE)
        self._ige(
            data,
            out,
            length,
            ctypes.byref(aes_key),
            iv_buffer,
            _AES_ENCRYPT if encrypt else _AES_DECRYPT,
        )
        return out.raw


_active: OpenSslIge | None = None


def find_python_libcrypto() -> Path | None:
    """Return the ``libcrypto`` DLL that this Python's own ``ssl`` module uses (Windows only).

    Loading it by absolute path from the Python installation, never by bare name,
    keeps a DLL planted in the working directory or on PATH from being picked up.
    """
    if sys.platform != "win32":
        return None

    folders: list[Path] = []
    try:
        import _ssl  # the same libcrypto is loaded alongside it
    except ImportError:
        pass
    else:
        ssl_file = getattr(_ssl, "__file__", None)
        if ssl_file:
            folders.append(Path(ssl_file).parent)
    folders.append(Path(sys.base_prefix) / "DLLs")

    for folder in folders:
        try:
            candidates = sorted(folder.glob("libcrypto*.dll"), reverse=True)
        except OSError:
            continue
        if candidates:
            return candidates[0]
    return None


def _verify(backend: OpenSslIge) -> None:
    """Prove ``backend`` matches Telethon's pure-Python AES-IGE and that Telethon calls it.

    Runs while Telethon has no other backend, so ``telethon_aes.AES`` is still pure Python.
    Leaves counting hooks installed; the caller replaces them or restores the originals.
    """
    key, iv, plain = os.urandom(32), os.urandom(_IV_SIZE), os.urandom(_BLOCK_SIZE * 16)
    expected_cipher = telethon_aes.AES.encrypt_ige(plain, key, iv)
    if backend.encrypt_ige(plain, key, iv) != expected_cipher:
        raise ValueError("encryption self-test did not match Telethon's output")
    if backend.decrypt_ige(expected_cipher, key, iv) != plain:
        raise ValueError("decryption self-test did not match Telethon's output")

    calls = {"encrypt": 0, "decrypt": 0}

    def counting_encrypt(data: Any, k: Any, v: Any) -> bytes:
        calls["encrypt"] += 1
        return backend.encrypt_ige(data, k, v)

    def counting_decrypt(data: Any, k: Any, v: Any) -> bytes:
        calls["decrypt"] += 1
        return backend.decrypt_ige(data, k, v)

    telethon_libssl.encrypt_ige = counting_encrypt
    telethon_libssl.decrypt_ige = counting_decrypt
    round_trip_ok = (
        telethon_aes.AES.encrypt_ige(plain, key, iv) == expected_cipher
        and telethon_aes.AES.decrypt_ige(expected_cipher, key, iv) == plain
    )
    if not round_trip_ok:
        raise ValueError("self-test through Telethon returned different data")
    if not (calls["encrypt"] and calls["decrypt"]):
        raise ValueError("self-test found this Telethon version no longer uses telethon.crypto.libssl")


def install_openssl_ige(enabled: bool = True) -> str:
    """Give Telethon a fast AES-IGE backend if it has none; return a description of the backend in use."""
    global _active

    if telethon_aes.cryptg:
        return CRYPTG
    if _active is not None and telethon_libssl.decrypt_ige == _active.decrypt_ige:
        return _active.describe()
    if telethon_libssl.encrypt_ige and telethon_libssl.decrypt_ige:
        return TELETHON_LIBSSL
    if not enabled:
        logger.info("OpenSSL acceleration for Telegram decryption is disabled (USE_OPENSSL_IGE=false).")
        return PURE_PYTHON

    library_path = find_python_libcrypto()
    if library_path is None:
        return PURE_PYTHON

    original_hooks = (telethon_libssl.encrypt_ige, telethon_libssl.decrypt_ige)
    try:
        backend = OpenSslIge(library_path)
        _verify(backend)
    except Exception as exc:  # an optional speed-up must never stop TeleFlix from starting
        telethon_libssl.encrypt_ige, telethon_libssl.decrypt_ige = original_hooks
        logger.warning("Not using OpenSSL for Telegram decryption: %s: %s", type(exc).__name__, exc)
        return PURE_PYTHON

    telethon_libssl.encrypt_ige = backend.encrypt_ige
    telethon_libssl.decrypt_ige = backend.decrypt_ige
    _active = backend
    return backend.describe()
