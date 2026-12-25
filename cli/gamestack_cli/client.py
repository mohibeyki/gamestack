import httpx

from . import VERSION, CliError, auth

PROTOCOL_VERSION = "2026-07-28"
TOOL_ERROR_PREFIX = "Error executing tool "
TIMEOUT_SECONDS = 60


def new_http_client(origin: str, loopback: bool) -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
        trust_env=not loopback,
        headers={"User-Agent": f"gamestack-cli/{VERSION}"},
    )


class McpClient:
    def __init__(self, http: httpx.Client, origin: str, store):
        self.http = http
        self.origin = origin
        self.store = store

    def call(self, tool: str, /, **arguments) -> dict:
        sent = {key: value for key, value in arguments.items() if value is not None}
        result = self._request("tools/call", {"name": tool, "arguments": sent}, {"Mcp-Name": tool})
        if result.get("isError"):
            raise CliError(_tool_message(tool, result))
        return result["structuredContent"]

    def tool_names(self) -> set[str]:
        return {tool["name"] for tool in self._request("tools/list", {}, {})["tools"]}

    def _renewed(self, tokens: dict, refused: str | None = None) -> dict:
        latest = self.store.load() or tokens
        if latest["access_token"] != refused and not auth.expires_soon(latest):
            return latest
        renewed = auth.refresh(self.http, latest)
        self.store.save(renewed)
        return renewed

    def _request(self, method: str, params: dict, headers: dict) -> dict:
        tokens = self.store.load()
        if tokens and auth.expires_soon(tokens):
            tokens = self._renewed(tokens)
        response = self._post(method, params, headers, tokens)
        if response.status_code == 401 and tokens:
            tokens = self._renewed(tokens, refused=tokens["access_token"])
            response = self._post(method, params, headers, tokens)
        if response.status_code == 401:
            if tokens:
                raise auth.ExpiredSignIn
            raise CliError("You are not signed in. Run gamestack login.")
        if response.status_code == 429:
            wait = response.headers.get("retry-after", "a few")
            raise CliError(f"Too many requests. Try again in {wait} seconds.")
        try:
            body = response.json()
            if "error" in body:
                raise CliError(f"The server refused the request: {body['error']['message']}")
            return body["result"]
        except (ValueError, KeyError, TypeError) as exc:
            raise CliError(f"The server answered with status {response.status_code}.") from exc

    def _post(self, method: str, params: dict, headers: dict, tokens: dict | None) -> httpx.Response:
        meta = {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientInfo": {"name": "gamestack-cli", "version": VERSION},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        authorization = {"Authorization": f"Bearer {tokens['access_token']}"} if tokens else {}
        return self.http.post(
            f"{self.origin}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}},
            headers={
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": PROTOCOL_VERSION,
                "Mcp-Method": method,
                **headers,
                **authorization,
            },
        )


def _tool_message(tool: str, result: dict) -> str:
    content = result.get("content") or [{}]
    text = content[0].get("text") or "The server could not do that."
    return text.removeprefix(f"{TOOL_ERROR_PREFIX}{tool}: ")
