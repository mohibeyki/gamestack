import hmac
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import CliError

CALLBACK_PATH = "/callback"
IDLE_CONNECTION_SECONDS = 10

SIGNED_IN = "You're signed in to Gamestack. You can close this tab."
CANCELLED = "Sign-in was cancelled. You can close this tab."
FAILED = "Sign-in failed. Return to the terminal. You can close this tab."
CLOSE_TAB = "<script>window.close()</script>\n"

PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gamestack</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0b0d13; color: #e8eaf2;
  font: 16px/1.5 system-ui, sans-serif; }}
main {{ margin: 16px; max-width: 360px; padding: 32px; text-align: center; background: #12151d;
  border: 1px solid #ffffff12; border-radius: 16px; }}
h1 {{ margin: 0 0 8px; font-size: 20px; color: #a99bff; }}
p {{ margin: 0; }}
</style>
<main><h1>Gamestack</h1><p>{message}</p></main>
{script}</html>
"""

HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
}


class SignInCancelled(CliError):
    def __init__(self):
        super().__init__("Sign-in was cancelled.")


class CallbackListener:
    def __init__(self, state: str, on_answer: Callable[[dict[str, str]], None], port: int = 0):
        self.state = state
        self.on_answer = on_answer
        self.error: BaseException | None = None
        self.finished = threading.Event()
        self._claimed = threading.Lock()
        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        except OSError as exc:
            raise CliError(f"Cannot use port {port}. Choose another one with --port.") from exc
        self.server.daemon_threads = True
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_port}{CALLBACK_PATH}"

    def __enter__(self) -> "CallbackListener":
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        self.server.shutdown()
        self.server.server_close()

    def wait(self, seconds: float) -> None:
        if not self.finished.wait(seconds):
            raise CliError("Sign-in timed out. Run gamestack login again.")
        if self.error:
            raise self.error

    def _answer(self, query: dict[str, str]) -> str:
        try:
            self.on_answer(query)
        except SignInCancelled as exc:
            self.error = exc
            return CANCELLED
        except BaseException as exc:
            self.error = exc
            return FAILED
        return SIGNED_IN

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        listener = self

        class Handler(BaseHTTPRequestHandler):
            timeout = IDLE_CONNECTION_SECONDS

            def log_message(self, *_) -> None:
                pass

            def do_GET(self) -> None:
                url = urlsplit(self.path)
                if url.path != CALLBACK_PATH:
                    self.send_error(404)
                    return
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                if not hmac.compare_digest(query.get("state", "").encode(), listener.state.encode()):
                    self.send_error(400)
                    return
                if not listener._claimed.acquire(blocking=False):
                    self.send_error(409)
                    return
                try:
                    message = listener._answer(query)
                    script = CLOSE_TAB if message == SIGNED_IN else ""
                    body = PAGE.format(message=message, script=script).encode()
                    self.send_response(200)
                    for name, value in HEADERS.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                finally:
                    listener.finished.set()

        return Handler
