from __future__ import annotations

import logging
import random
import types
from pathlib import Path

import pytest
from telethon.crypto import aes as telethon_aes
from telethon.crypto import libssl as telethon_libssl

from app.config import Settings
from app.main import create_app
from app.services import crypto_accel
from app.services.crypto_accel import (
    CRYPTG,
    PURE_PYTHON,
    OpenSslIge,
    find_python_libcrypto,
    install_openssl_ige,
)

LIBCRYPTO = find_python_libcrypto()
needs_openssl = pytest.mark.skipif(
    LIBCRYPTO is None, reason="needs the OpenSSL DLL bundled with Python on Windows"
)

# (key, iv, plaintext, ciphertext) as hex.
# The first two are the published AES-IGE vectors from OpenSSL's test/igetest.c
# (AES-128); igetest.c lists the second one as a decryption, which is the same pair.
# The third is AES-256, which Telegram uses, as computed by Telethon's
# pure-Python implementation.
AES256_CIPHER_HEX = (
    "42e66e1a756cccf5b27acc47523ad074ee39bf54e3db37bbdf415df6b400fca9"
    "77f708327c9e9341cc3dc8efd31e76463daa65b1f0d0252f790d77f1824a662c"
)
IGE_VECTORS = [
    pytest.param(
        "000102030405060708090a0b0c0d0e0f",
        "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",
        "00" * 32,
        "1a8519a6557be652e9da8e43da4ef4453cf456b4ca488aa383c79c98b34797cb",
        id="openssl-vector-0",
    ),
    pytest.param(
        "5468697320697320616e20696d706c65",
        "6d656e746174696f6e206f6620494745206d6f646520666f72204f70656e5353",
        "99706487a1cde613bc6de0b6f24b1c7aa448c8b9c3403e3467a8cad89340f53b",
        "4c2e204c6574277320686f70652042656e20676f74206974207269676874210a",
        id="openssl-vector-1",
    ),
    pytest.param(
        bytes(range(32)).hex(),
        bytes(range(32, 64)).hex(),
        bytes(range(64)).hex(),
        AES256_CIPHER_HEX,
        id="aes-256",
    ),
]


@pytest.fixture
def pure_telethon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put Telethon on its pure-Python AES-IGE; monkeypatch restores its real backends afterwards."""
    monkeypatch.setattr(telethon_aes, "cryptg", None)
    monkeypatch.setattr(telethon_libssl, "encrypt_ige", None)
    monkeypatch.setattr(telethon_libssl, "decrypt_ige", None)
    monkeypatch.setattr(crypto_accel, "_active", None)


@pytest.fixture
def backend() -> OpenSslIge:
    assert LIBCRYPTO is not None
    return OpenSslIge(LIBCRYPTO)


@pytest.mark.parametrize(("key", "iv", "plain", "cipher"), IGE_VECTORS)
def test_vectors_match_telethon_pure_python(pure_telethon: None, key: str, iv: str, plain: str, cipher: str) -> None:
    key_b, iv_b, plain_b, cipher_b = (bytes.fromhex(v) for v in (key, iv, plain, cipher))
    assert telethon_aes.AES.encrypt_ige(plain_b, key_b, iv_b) == cipher_b
    assert telethon_aes.AES.decrypt_ige(cipher_b, key_b, iv_b) == plain_b


@needs_openssl
@pytest.mark.parametrize(("key", "iv", "plain", "cipher"), IGE_VECTORS)
def test_vectors_match_openssl(backend: OpenSslIge, key: str, iv: str, plain: str, cipher: str) -> None:
    key_b, iv_b, plain_b, cipher_b = (bytes.fromhex(v) for v in (key, iv, plain, cipher))
    assert backend.encrypt_ige(plain_b, key_b, iv_b) == cipher_b
    assert backend.decrypt_ige(cipher_b, key_b, iv_b) == plain_b


@needs_openssl
@pytest.mark.parametrize("size", [16, 48, 1024, 4096 + 7])
def test_matches_telethon_pure_python_on_random_data(pure_telethon: None, backend: OpenSslIge, size: int) -> None:
    rng = random.Random(size)
    key, iv, data = rng.randbytes(32), rng.randbytes(32), rng.randbytes(size)
    assert backend.decrypt_ige(data, key, iv) == telethon_aes.AES.decrypt_ige(data, key, iv)
    aligned = data[: len(data) - len(data) % 16]
    assert backend.encrypt_ige(aligned, key, iv) == telethon_aes.AES.encrypt_ige(aligned, key, iv)


@needs_openssl
def test_round_trips_a_full_stream_chunk(backend: OpenSslIge) -> None:
    rng = random.Random(512)
    key, iv, chunk = rng.randbytes(32), rng.randbytes(32), rng.randbytes(512 * 1024)
    assert backend.decrypt_ige(backend.encrypt_ige(chunk, key, iv), key, iv) == chunk


@needs_openssl
def test_accepts_bytes_like_inputs(backend: OpenSslIge) -> None:
    key, iv, plain = bytes(range(32)), bytes(range(32, 64)), bytes(range(64))
    assert backend.encrypt_ige(bytearray(plain), memoryview(key), bytearray(iv)).hex() == AES256_CIPHER_HEX


@needs_openssl
def test_bad_input_raises_or_truncates_instead_of_crashing(backend: OpenSslIge) -> None:
    # OpenSSL aborts the process on these; the wrapper must never pass them through.
    with pytest.raises(ValueError):
        backend.decrypt_ige(bytes(32), bytes(31), bytes(32))
    with pytest.raises(ValueError):
        backend.decrypt_ige(bytes(32), bytes(32), bytes(16))
    assert backend.decrypt_ige(b"", bytes(32), bytes(32)) == b""
    assert backend.decrypt_ige(bytes(15), bytes(32), bytes(32)) == b""


@needs_openssl
def test_install_routes_telethon_through_openssl(pure_telethon: None) -> None:
    description = install_openssl_ige()
    assert description.startswith("OpenSSL")
    assert isinstance(telethon_libssl.encrypt_ige.__self__, OpenSslIge)
    assert isinstance(telethon_libssl.decrypt_ige.__self__, OpenSslIge)

    key, iv, plain = bytes(range(32)), bytes(range(32, 64)), bytes(range(64))
    cipher = telethon_aes.AES.encrypt_ige(plain, key, iv)
    assert cipher.hex() == AES256_CIPHER_HEX
    assert telethon_aes.AES.decrypt_ige(cipher, key, iv) == plain

    # A second app instance (tests, the desktop wrapper) reuses the same backend.
    assert install_openssl_ige() == description


def test_install_keeps_cryptg_when_it_loads(pure_telethon: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(telethon_aes, "cryptg", object())
    assert install_openssl_ige() == CRYPTG
    assert telethon_libssl.decrypt_ige is None


def test_install_respects_the_setting(pure_telethon: None) -> None:
    assert install_openssl_ige(enabled=False) == PURE_PYTHON
    assert telethon_libssl.decrypt_ige is None


def test_install_without_a_library_stays_pure_python(pure_telethon: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crypto_accel, "find_python_libcrypto", lambda: None)
    assert install_openssl_ige() == PURE_PYTHON
    assert telethon_libssl.decrypt_ige is None


@needs_openssl
def test_install_backs_out_when_output_differs(
    pure_telethon: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(OpenSslIge, "encrypt_ige", lambda self, data, key, iv: bytes(len(data)))
    with caplog.at_level(logging.WARNING, logger="app.services.crypto_accel"):
        assert install_openssl_ige() == PURE_PYTHON
    assert telethon_libssl.encrypt_ige is None and telethon_libssl.decrypt_ige is None
    assert "self-test" in caplog.text


@needs_openssl
def test_install_backs_out_if_telethon_stops_using_its_hooks(
    pure_telethon: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulate a future Telethon whose AES class no longer consults telethon.crypto.libssl.
    monkeypatch.setattr(telethon_aes, "libssl", types.SimpleNamespace(encrypt_ige=None, decrypt_ige=None))
    assert install_openssl_ige() == PURE_PYTHON
    assert telethon_libssl.encrypt_ige is None and telethon_libssl.decrypt_ige is None


def test_setting_defaults_on_and_can_be_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None, data_dir=tmp_path / "data").use_openssl_ige is True
    monkeypatch.setenv("USE_OPENSSL_IGE", "false")
    assert Settings(_env_file=None, data_dir=tmp_path / "data").use_openssl_ige is False


def test_create_app_records_the_backend(pure_telethon: None, tmp_path: Path) -> None:
    app = create_app(Settings(_env_file=None, data_dir=tmp_path / "data"))
    expected = "OpenSSL" if LIBCRYPTO is not None else PURE_PYTHON
    assert app.state.crypto_backend.startswith(expected)
