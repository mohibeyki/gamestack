"""A tiny URL router standing in for httpx in the probe tests."""

import httpx


class Router:
    def __init__(self, monkeypatch):
        self.routes: list[tuple[str, str, object]] = []
        self.calls: list[tuple[str, str, dict]] = []
        monkeypatch.setattr(httpx, "request", self.request)
        monkeypatch.setattr(httpx, "get", lambda url, **kw: self.request("GET", url, **kw))

    def on(self, method, fragment, answer, status=200):
        """answer: JSON-able value, or a callable(kwargs) returning it or an httpx.Response."""
        self.routes.append((method, fragment, (answer, status)))

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for m, fragment, (answer, status) in self.routes:
            if m == method and fragment in url:
                value = answer(kwargs) if callable(answer) else answer
                if isinstance(value, httpx.Response):
                    return value
                return httpx.Response(status, json=value, headers={"content-type": "application/json"})
        return httpx.Response(404, json={"error": "no route"})
