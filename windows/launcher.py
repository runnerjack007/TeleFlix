"""Start TeleFlix on Windows and open it in its own window.

The Start menu and desktop shortcuts that install.ps1 creates run this file with the
virtual environment's pythonw.exe, so no console window flashes:

    .venv\\Scripts\\pythonw.exe windows\\launcher.py [--no-browser]

If TeleFlix isn't running yet, the launcher starts the server in a minimized
"TeleFlix server" console window and waits until it answers. Then it opens TeleFlix:
Chrome, Edge and Brave show it as an app window without tabs or an address bar, and
other browsers open it in a tab.

Everything runs through python.exe and pythonw.exe, which the Python Software
Foundation signs, so Windows Smart App Control allows it. Smart App Control blocks the
unsigned .venv\\Scripts\\uvicorn.exe that pip creates, which is why this doesn't use it.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import socket
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

APP_TITLE = "TeleFlix"
SERVER_WINDOW_TITLE = "TeleFlix server"
STARTUP_TIMEOUT_SECONDS = 90.0
LAUNCH_LOCK_NAME = "Local\\TeleFlixLauncher"
# Browsers whose --app switch opens a page in its own window without browser controls
APP_MODE_BROWSERS = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe"})

# Talk to the local server directly, even when Windows has a proxy configured
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def load_server_address() -> tuple[str, int]:
    """Return the (host, port) TeleFlix listens on, from .env and environment variables."""
    from app.config import Settings

    settings = Settings()
    return settings.host, settings.port


def local_url(host: str, port: int) -> str:
    """Return the URL this PC uses to reach a server bound to host:port."""
    if host in ("", "0.0.0.0", "localhost", "127.0.0.1"):
        host = "127.0.0.1"
    elif host in ("::", "::1"):
        host = "[::1]"
    elif ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}/"


def server_status(url: str) -> str:
    """Return "teleflix" if TeleFlix answers at url, "other" if another program does, else "none"."""
    parts = urllib.parse.urlsplit(url)
    try:
        # Windows takes about 2 seconds to report a refused connection; don't wait that long.
        with socket.create_connection((parts.hostname, parts.port), timeout=0.5):
            pass
    except OSError:
        return "none"
    try:
        with _NO_PROXY.open(url + "api/health", timeout=5) as response:
            health = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):  # includes HTTP errors and non-JSON answers
        return "other"
    return "teleflix" if isinstance(health, dict) and health.get("status") == "ok" else "other"


def show_error(message: str) -> None:
    """Show an error dialog, since pythonw.exe has no console to print to."""
    try:
        ctypes.windll.user32.MessageBoxW(None, message, APP_TITLE, 0x10)  # MB_ICONERROR
    except (AttributeError, OSError):
        print(message, file=sys.stderr)


@contextlib.contextmanager
def launch_lock(timeout_ms: int = 120_000) -> Iterator[None]:
    """Let one launcher at a time start the server, so clicking twice starts only one."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

    handle = kernel32.CreateMutexW(None, False, LAUNCH_LOCK_NAME)
    # WAIT_OBJECT_0 = 0; WAIT_ABANDONED = 0x80 (the previous holder exited without releasing)
    acquired = bool(handle) and kernel32.WaitForSingleObject(handle, timeout_ms) in (0x0, 0x80)
    try:
        yield
    finally:
        if acquired:
            kernel32.ReleaseMutex(handle)
        if handle:
            kernel32.CloseHandle(handle)


def start_server() -> subprocess.Popen[bytes]:
    """Start the server in its own minimized console window and return the process."""
    console_python = Path(sys.executable).with_name("python.exe")
    if not console_python.exists():
        console_python = Path(sys.executable)
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 7  # SW_SHOWMINNOACTIVE: minimized, without taking focus
    return subprocess.Popen(
        [str(console_python), str(Path(__file__).resolve()), "--serve"],
        cwd=ROOT,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        startupinfo=startupinfo,
    )


def wait_until_ready(
    url: str,
    server: subprocess.Popen[bytes],
    timeout: float = STARTUP_TIMEOUT_SECONDS,
) -> bool:
    """Wait until TeleFlix answers at url. Return False if the server stops or takes too long."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server_status(url) == "teleflix":
            return True
        if server.poll() is not None:
            # The server window already showed the error and stayed open until it was read.
            return False
        time.sleep(0.25)
    show_error(
        f"TeleFlix didn't start within {int(timeout)} seconds.\n\n"
        f'Check the "{SERVER_WINDOW_TITLE}" window in the taskbar for errors.'
    )
    return False


def default_browser_exe() -> str | None:
    """Return the program path of the user's default web browser, or None if unknown."""
    try:
        import winreg
    except ImportError:
        return None
    choices = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https"
    prog_id = None
    # Recent Windows 11 builds keep the choice in UserChoiceLatest\ProgId, older ones in UserChoice.
    for subkey in (r"UserChoiceLatest\ProgId", "UserChoice"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{choices}\{subkey}") as key:
                prog_id = winreg.QueryValueEx(key, "ProgId")[0]
                break
        except OSError:
            continue
    if not prog_id:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command") as key:
            return executable_from_command(winreg.QueryValueEx(key, "")[0])
    except OSError:
        return None


def executable_from_command(command: str) -> str | None:
    """Return the program from a command line such as '"C:\\...\\chrome.exe" --single-argument %1'."""
    command = command.strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 1 else None
    return command.split(" ", 1)[0] or None


def app_window_command(url: str, browser_exe: str | None) -> list[str] | None:
    """Return a command that opens url in its own app window, if the browser supports that."""
    if browser_exe and Path(browser_exe).name.lower() in APP_MODE_BROWSERS:
        return [browser_exe, f"--app={url}"]
    return None


def open_app_window(url: str) -> None:
    """Open TeleFlix in its own window if the default browser supports it, else in a tab."""
    command = app_window_command(url, default_browser_exe())
    if command:
        try:
            subprocess.Popen(command, close_fds=True)
            return
        except OSError:
            pass
    webbrowser.open(url)


def launch(open_window: bool = True) -> int:
    """Make sure the TeleFlix server is running, then open TeleFlix."""
    os.chdir(ROOT)  # TeleFlix reads .env and data/ relative to the working directory
    try:
        host, port = load_server_address()
    except Exception as exc:  # noqa: BLE001 - any failure here means a broken install or .env
        show_error(
            f"TeleFlix couldn't load its settings:\n\n{exc}\n\n"
            "Run install.ps1 again to repair the installation."
        )
        return 1
    url = local_url(host, port)
    with launch_lock():
        status = server_status(url)
        if status == "other":
            show_error(
                f"Another program is already using port {port}, so TeleFlix can't start.\n\n"
                f"Close that program, or set a different PORT in {ROOT / '.env'}."
            )
            return 1
        if status == "none":
            try:
                server = start_server()
            except OSError as exc:
                show_error(f"TeleFlix couldn't start its server:\n\n{exc}")
                return 1
            if not wait_until_ready(url, server):
                return 1
    if open_window:
        open_app_window(url)
    return 0


def _restore_console_window() -> None:
    """Bring the minimized server window back so its error message is visible."""
    with contextlib.suppress(AttributeError, OSError):
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE


def serve() -> int:
    """Run the TeleFlix server in this console window (launch() starts this)."""
    os.chdir(ROOT)
    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.kernel32.SetConsoleTitleW(SERVER_WINDOW_TITLE)
    try:
        import uvicorn

        host, port = load_server_address()
        print(f"Starting TeleFlix at {local_url(host, port)}")
        print("Keep this window open while you use TeleFlix. Close it to stop TeleFlix.\n")
        uvicorn.run("app.main:app", host=host, port=port)
        return 0
    except KeyboardInterrupt:
        return 0
    except SystemExit as exc:  # uvicorn exits with code 1 after logging startup errors
        if exc.code in (0, None):
            return 0
    except Exception:  # noqa: BLE001 - show any startup error before the window closes
        traceback.print_exc()
    _restore_console_window()
    with contextlib.suppress(EOFError):
        input("\nTeleFlix stopped because of the error above. Press Enter to close this window.")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start TeleFlix and open it in its own window.")
    parser.add_argument(
        "--no-browser", action="store_true", help="start TeleFlix without opening a window"
    )
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.serve:
        return serve()
    return launch(open_window=not args.no_browser)


if __name__ == "__main__":
    sys.exit(main())
