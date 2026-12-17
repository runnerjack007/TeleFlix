"""Tests for windows/launcher.py, which the Windows Start menu shortcut runs."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import socket
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8123/"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only launcher")


@pytest.fixture(scope="module")
def launcher():
    spec = importlib.util.spec_from_file_location(
        "teleflix_windows_launcher", ROOT / "windows" / "launcher.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeProcess:
    def __init__(self, exit_code: int | None = None) -> None:
        self.exit_code = exit_code

    def poll(self) -> int | None:
        return self.exit_code


@contextlib.contextmanager
def http_server(status: int, body: bytes) -> Iterator[str]:
    """Serve `body` with `status` for every GET on a free localhost port."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def calls(launcher, monkeypatch):
    """Stub out everything launch() does outside this process and record it."""
    record = {"errors": [], "opened": [], "started": 0}
    monkeypatch.chdir(ROOT)  # launch() changes directory; this restores it afterwards
    monkeypatch.setattr(launcher, "load_server_address", lambda: ("0.0.0.0", 8123))
    monkeypatch.setattr(launcher, "show_error", record["errors"].append)
    monkeypatch.setattr(launcher, "open_app_window", record["opened"].append)
    monkeypatch.setattr(launcher.time, "sleep", lambda seconds: None)

    def fake_start_server() -> FakeProcess:
        record["started"] += 1
        return FakeProcess()

    monkeypatch.setattr(launcher, "start_server", fake_start_server)
    return record


def statuses(*values: str):
    """Return a fake server_status that answers with `values` in order, then repeats the last."""
    remaining = list(values)
    return lambda url: remaining.pop(0) if len(remaining) > 1 else remaining[0]


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("0.0.0.0", "http://127.0.0.1:8000/"),
        ("127.0.0.1", "http://127.0.0.1:8000/"),
        ("localhost", "http://127.0.0.1:8000/"),
        ("", "http://127.0.0.1:8000/"),
        ("::", "http://[::1]:8000/"),
        ("192.168.1.20", "http://192.168.1.20:8000/"),
        ("fe80::1", "http://[fe80::1]:8000/"),
    ],
)
def test_local_url(launcher, host, expected):
    assert launcher.local_url(host, 8000) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            r'"C:\Program Files\Google\Chrome\Application\chrome.exe" --single-argument %1',
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ),
        (r"C:\Browsers\firefox.exe -osint -url %1", r"C:\Browsers\firefox.exe"),
        ('""', None),
        ("", None),
    ],
)
def test_executable_from_command(launcher, command, expected):
    assert launcher.executable_from_command(command) == expected


@pytest.mark.parametrize(
    "exe",
    [r"C:\Chrome\chrome.exe", r"C:\Edge\MSEDGE.EXE", r"C:\Brave\brave.exe", r"C:\Vivaldi\vivaldi.exe"],
)
def test_app_window_command_for_app_mode_browsers(launcher, exe):
    assert launcher.app_window_command(URL, exe) == [exe, f"--app={URL}"]


@pytest.mark.parametrize("exe", [r"C:\Firefox\firefox.exe", None])
def test_app_window_command_is_none_for_other_browsers(launcher, exe):
    assert launcher.app_window_command(URL, exe) is None


def test_open_app_window_uses_app_mode(launcher, monkeypatch):
    launched = []
    monkeypatch.setattr(launcher, "default_browser_exe", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda command, **kwargs: launched.append(command))
    launcher.open_app_window(URL)
    assert launched == [[r"C:\Chrome\chrome.exe", f"--app={URL}"]]


def test_open_app_window_opens_a_tab_in_other_browsers(launcher, monkeypatch):
    opened = []
    monkeypatch.setattr(launcher, "default_browser_exe", lambda: r"C:\Firefox\firefox.exe")
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    launcher.open_app_window(URL)
    assert opened == [URL]


def test_open_app_window_opens_a_tab_if_the_browser_fails_to_start(launcher, monkeypatch):
    opened = []

    def broken_popen(command, **kwargs):
        raise OSError("browser missing")

    monkeypatch.setattr(launcher, "default_browser_exe", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(launcher.subprocess, "Popen", broken_popen)
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    launcher.open_app_window(URL)
    assert opened == [URL]


def test_default_browser_exe_is_a_real_program_or_unknown(launcher):
    exe = launcher.default_browser_exe()
    assert exe is None or Path(exe).is_file()


def test_server_status_recognizes_teleflix(launcher):
    health = json.dumps({"status": "ok", "auth_state": "AuthState.READY"}).encode()
    with http_server(200, health) as url:
        assert launcher.server_status(url) == "teleflix"


@pytest.mark.parametrize(("status", "body"), [(404, b"not found"), (200, b"<html>hello</html>")])
def test_server_status_recognizes_other_programs(launcher, status, body):
    with http_server(status, body) as url:
        assert launcher.server_status(url) == "other"


def test_server_status_when_nothing_is_listening(launcher):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    assert launcher.server_status(f"http://127.0.0.1:{port}/") == "none"


def test_launch_opens_running_teleflix_without_starting_another(launcher, calls, monkeypatch):
    monkeypatch.setattr(launcher, "server_status", statuses("teleflix"))
    assert launcher.launch() == 0
    assert calls == {"errors": [], "opened": [URL], "started": 0}


def test_launch_starts_the_server_then_opens_the_window(launcher, calls, monkeypatch):
    monkeypatch.setattr(launcher, "server_status", statuses("none", "none", "teleflix"))
    assert launcher.launch() == 0
    assert calls == {"errors": [], "opened": [URL], "started": 1}


def test_launch_without_a_window_only_starts_the_server(launcher, calls, monkeypatch):
    monkeypatch.setattr(launcher, "server_status", statuses("none", "teleflix"))
    assert launcher.launch(open_window=False) == 0
    assert calls == {"errors": [], "opened": [], "started": 1}


def test_launch_refuses_a_port_used_by_another_program(launcher, calls, monkeypatch):
    monkeypatch.setattr(launcher, "server_status", statuses("other"))
    assert launcher.launch() == 1
    assert calls["started"] == 0
    assert calls["opened"] == []
    assert "port 8123" in calls["errors"][0]


def test_launch_reports_unreadable_settings(launcher, calls, monkeypatch):
    def broken_settings():
        raise ValueError("PORT is not a number")

    monkeypatch.setattr(launcher, "load_server_address", broken_settings)
    assert launcher.launch() == 1
    assert calls["started"] == 0
    assert "PORT is not a number" in calls["errors"][0]


def test_launch_reports_a_server_that_cannot_start(launcher, calls, monkeypatch):
    def blocked():
        raise OSError("python.exe was blocked")

    monkeypatch.setattr(launcher, "server_status", statuses("none"))
    monkeypatch.setattr(launcher, "start_server", blocked)
    assert launcher.launch() == 1
    assert "python.exe was blocked" in calls["errors"][0]
    assert calls["opened"] == []


def test_wait_until_ready_stops_quietly_when_the_server_exits(launcher, calls, monkeypatch):
    monkeypatch.setattr(launcher, "server_status", statuses("none"))
    assert launcher.wait_until_ready(URL, FakeProcess(exit_code=1)) is False
    assert calls["errors"] == []  # the server window already showed the error


def test_wait_until_ready_gives_up_after_the_timeout(launcher, calls, monkeypatch):
    monkeypatch.setattr(launcher, "server_status", statuses("none"))
    assert launcher.wait_until_ready(URL, FakeProcess(), timeout=0.05) is False
    assert "didn't start within" in calls["errors"][0]


def test_launch_lock_can_be_taken_again_after_release(launcher):
    with launcher.launch_lock(timeout_ms=1000):
        pass
    with launcher.launch_lock(timeout_ms=1000):
        pass


@pytest.fixture
def serve_env(launcher, monkeypatch):
    """Stub the console window and settings for serve(); record prompts shown to the user."""
    import uvicorn

    prompts: list[str] = []
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(
            kernel32=SimpleNamespace(SetConsoleTitleW=lambda title: None, GetConsoleWindow=lambda: 0),
            user32=SimpleNamespace(ShowWindow=lambda hwnd, cmd: None),
        )
    )
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(launcher, "load_server_address", lambda: ("0.0.0.0", 8123))
    monkeypatch.setattr("builtins.input", prompts.append)
    return SimpleNamespace(uvicorn=uvicorn, prompts=prompts)


def test_serve_runs_uvicorn_on_the_configured_address(launcher, serve_env, monkeypatch):
    runs = []
    monkeypatch.setattr(serve_env.uvicorn, "run", lambda *args, **kwargs: runs.append((args, kwargs)))
    assert launcher.serve() == 0
    assert runs == [(("app.main:app",), {"host": "0.0.0.0", "port": 8123})]
    assert serve_env.prompts == []


@pytest.mark.parametrize("error", [SystemExit(1), RuntimeError("database is locked")])
def test_serve_keeps_the_window_open_after_a_startup_error(launcher, serve_env, monkeypatch, error):
    def failing_run(*args, **kwargs):
        raise error

    monkeypatch.setattr(serve_env.uvicorn, "run", failing_run)
    assert launcher.serve() == 1
    assert "error above" in serve_env.prompts[0]


def test_serve_exits_quietly_on_ctrl_c(launcher, serve_env, monkeypatch):
    def interrupted_run(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(serve_env.uvicorn, "run", interrupted_run)
    assert launcher.serve() == 0
    assert serve_env.prompts == []


def test_main_dispatches_each_mode(launcher, monkeypatch):
    seen = []
    monkeypatch.setattr(launcher, "serve", lambda: seen.append("serve") or 0)
    monkeypatch.setattr(launcher, "launch", lambda open_window=True: seen.append(("launch", open_window)) or 0)
    launcher.main([])
    launcher.main(["--no-browser"])
    launcher.main(["--serve"])
    assert seen == [("launch", True), ("launch", False), "serve"]
