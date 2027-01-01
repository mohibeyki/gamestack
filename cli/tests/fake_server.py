import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx

from gamestack_cli.resolve import folded

ORIGIN = "https://games.example"


class FakeServer:
    def __init__(self):
        self.requests = []
        self.revoked = []
        self.games = []
        self.up_next = []
        self.calls = []
        self.tool_error = None
        self.shared = None
        self.suggested = []
        self.person = "Alex"
        self.statuses = ["Wishlist", "Owned", "Playing", "Paused", "Finished"]
        self.valid_access = {"access-1"}
        self.refresh_error = None
        self.offline = set()
        self.challenge = None
        self.issued = 0
        self.metadata = {
            "issuer": ORIGIN,
            "authorization_endpoint": f"{ORIGIN}/oauth/authorize",
            "token_endpoint": f"{ORIGIN}/oauth/token",
            "revocation_endpoint": f"{ORIGIN}/oauth/revoke",
            "code_challenge_methods_supported": ["S256"],
        }

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(path)
        if path in self.offline:
            raise httpx.ConnectError("offline", request=request)
        if path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json={"resource": f"{ORIGIN}/mcp", "authorization_servers": [ORIGIN]})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json=self.metadata)
        if path == "/oauth/token":
            return self.token({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        if path == "/oauth/revoke":
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200)
        if path == "/mcp":
            return self.mcp(request)
        return httpx.Response(404)

    def token(self, form: dict) -> httpx.Response:
        if form["grant_type"] == "refresh_token" and self.refresh_error:
            return httpx.Response(400, json={"error": self.refresh_error})
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != self.challenge:
                return httpx.Response(400, json={"error": "invalid_grant"})
        self.issued += 1
        self.valid_access = {f"access-{self.issued}"}
        return httpx.Response(
            200,
            json={
                "access_token": f"access-{self.issued}",
                "refresh_token": f"refresh-{self.issued}",
                "expires_in": 3600,
                "scope": "gamestack:read gamestack:write",
            },
        )

    def browser(self, url: str, **changes) -> httpx.Response:
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.challenge = query["code_challenge"]
        answer = {"code": "the-code", "state": query["state"], "iss": ORIGIN, **changes}
        answer = {key: value for key, value in answer.items() if value is not None}
        return httpx.get(query["redirect_uri"], params=answer, trust_env=False)

    def mcp(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization", "").removeprefix("Bearer ") not in self.valid_access:
            return httpx.Response(401, json={"error": "Sign in to use this server"})
        params = json.loads(request.content)["params"]
        arguments = params.get("arguments", {})
        if request.headers.get("mcp-method") == "tools/list":
            data = {"tools": [{"name": "move_games"}]}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": data})
        self.calls.append((params["name"], arguments))
        if self.tool_error and params["name"] == self.tool_error[0]:
            text = f"Error executing tool {params['name']}: {self.tool_error[1]}"
            result = {"isError": True, "content": [{"type": "text", "text": text}]}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})
        if params["name"] in ("get_up_next", "set_up_next"):
            if params["name"] == "set_up_next":
                self.up_next = arguments["igdb_ids"]
            named = {item["igdb_id"]: item for item in self.games}
            data = {"games": [named.get(i) or game(i, f"Game {i}") for i in self.up_next]}
        elif params["name"] == "play_next":
            data = {"round": arguments.get("round", 0), "has_more": False, "games": self.suggested}
        elif params["name"] == "play_together":
            data = self.shared
        elif params["name"] == "library_overview":
            statuses = [{"name": name, "count": 0} for name in self.statuses]
            data = {"person": self.person, "statuses": statuses}
        elif params["name"] == "list_games":
            found = [game for game in self.games if folded(arguments.get("search", "")) in folded(game["name"])]
            data = {"total": len(found), "games": found[arguments.get("offset", 0) :][: min(2, arguments["limit"])]}
        else:
            data = {"moved": [], "already_there": [], "name": "Game", "my_rating": 5, "got": arguments}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data}})


def game(igdb_id: int, name: str, status: str = "Owned") -> dict:
    return {
        "igdb_id": igdb_id,
        "name": name,
        "status": status,
        "playtime_hours": None,
        "hours_to_beat": 12.5,
        "my_rating": None,
        "stores": ["Steam"],
    }
