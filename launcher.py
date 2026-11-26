"""Desktop launcher: start the FastAPI server, wait until healthy, open the app window.

Prefers a native pywebview window; falls back to the default browser.
Ollama is NOT started here - it must be running separately.
"""
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

# Optional config.env next to the exe (KEY=VALUE lines), loaded before app.config is imported.
_base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
_env = _base / "config.env"
if _env.is_file():
    for line in _env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

import uvicorn  # noqa: E402

from app import config  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402

URL_HOST = "127.0.0.1" if config.HOST in ("0.0.0.0", "") else config.HOST
URL = f"http://{URL_HOST}:{config.PORT}/"
READY_URL = URL + "api/stats"   # DB-backed, no Ollama call; answers only after startup finished
WAIT_SECONDS = 60


def healthy(timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(READY_URL, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def wait_healthy(server: "uvicorn.Server | None", seconds: float = WAIT_SECONDS) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if healthy():
            return True
        if server is not None and server.should_exit:
            return False
        time.sleep(0.25)
    return False


def open_window() -> None:
    try:
        import webview  # pywebview
        webview.create_window("本地政策文件索引库", URL, width=1200, height=820)
        webview.start()          # blocks until the window is closed
        return
    except Exception as e:      # missing module or no webview runtime
        print(f"pywebview unavailable ({e!r}); opening default browser", file=sys.stderr)
    webbrowser.open(URL)
    print(f"App running at {URL} - close this window / press Ctrl+C to quit.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def main() -> int:
    if healthy():               # an instance is already serving this port: just open it
        open_window()
        return 0
    server = uvicorn.Server(uvicorn.Config(fastapi_app, host=config.HOST, port=config.PORT,
                                           log_level="info", log_config=None))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    if not wait_healthy(server):
        print(f"Server did not become healthy within {WAIT_SECONDS}s", file=sys.stderr)
        server.should_exit = True
        return 1
    if os.environ.get("POLICY_INDEX_NO_WINDOW") == "1":   # smoke tests
        print(f"READY {URL}")
        server.should_exit = True
        t.join(5)
        return 0
    open_window()
    server.should_exit = True
    t.join(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
