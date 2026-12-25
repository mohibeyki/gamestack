import httpx

from . import VERSION, CliError, auth

PROTOCOL_VERSION = "2026-07-28"
TOOL_ERROR_PREFIX = "Error executing tool "
TIMEOUT_SECONDS = 60
READ_ONLY_PREFIX = "This app has read-only access."
CLI_WORDING = {
    "Use list_games to find ids.": "Use gamestack ls to find ids.",
    "Use list_games or search_igdb to find ids.": "Use gamestack ls to find ids.",
    "Unhide them with set_hidden first.": "Unhide them in the Gamestack app first.",
}


def new_http_client(loopback: bool) -> httpx.Client:
    try:
        return httpx.Client(
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=not loopback,
            headers={"User-Agent": f"gamestack-cli/{VERSION}"},
        )
    except (ImportError, ValueError) as exc:
        raise CliError("Cannot use your proxy settings. Check ALL_PROXY, HTTP_PROXY and HTTPS_PROXY.") from exc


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
        return _expected(result.get("structuredContent"), dict)

    def tool_names(self) -> set[str]:
        return {tool["name"] for tool in _expected(self._request("tools/list", {}, {}).get("tools"), list)}

    def _renewed(self, tokens: dict, refused: str | None = None) -> dict:
        latest = self.store.load() or tokens
        if latest["access_token"] != refused and not auth.expires_soon(latest):
            return latest
        renewed = auth.refresh(self.http, latest)
        try:
            self.store.save(renewed)
        except CliError:
            stored = self.store.load()
            if not stored or stored["refresh_token"] == latest["refresh_token"]:
                raise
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
            return _expected(body["result"], dict)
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


def _expected(value, kind: type):
    if not isinstance(value, kind):
        raise CliError(auth.NOT_GAMESTACK)
    return value


def _tool_message(tool: str, result: dict) -> str:
    content = result.get("content") or [{}]
    text = content[0].get("text") or "The server could not do that."
    text = text.removeprefix(f"{TOOL_ERROR_PREFIX}{tool}: ")
    for server_words, cli_words in CLI_WORDING.items():
        text = text.replace(server_words, cli_words)
    if text.startswith(READ_ONLY_PREFIX):
        return f"{text} Run gamestack login to allow changes."
    return text
