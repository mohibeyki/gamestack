# HTTP API

The web app and other clients use the same JSON API under `/api/v1`. Every route except `/health`, `/ready` and `/api/auth/*` needs a signed-in session (the `gamestack_session` cookie, see [Authentication](#authentication)); without one the answer is `401` with the header `X-Gamestack-Auth: required`. Each account has exactly one library, and every data route works on the signed-in account's own, so there is nothing to select: no header and no ids of other accounts' data (another account's card or sync run id answers `404`). With `GAMESTACK_AUTH=none` there is no session and the lowest-id library is used (created on first use). Clients written for the earlier `X-Gamestack-Profile` header and `/profiles` routes (the iOS app) must drop them: the header is ignored and the routes are gone. Errors are `{"detail": "message"}`. Timestamps (`started_at`, `last_played_at`, `earned_at`, ...) are ISO 8601 in UTC with an explicit offset, for example `2026-11-25T02:51:07.037487+00:00`; the fraction may be absent. Date-only fields (`finish_date`, `release_date`) are plain `YYYY-MM-DD` dates. See [Security](DEPLOYMENT.md#security). Interactive docs (`/docs`) are off unless `ENABLE_DOCS=true`.

## Authentication

Accounts are provider-neutral: a user signs in with a linked **Discord** identity (OAuth2 authorization code flow with state and PKCE, scope `identify`) or **Steam** identity (OpenID 2.0, no secret), outside `/api/v1`. With `GAMESTACK_SIGNUP=open` (the default) any identity that is not linked yet creates an account when it signs in; with `GAMESTACK_SIGNUP=invite` only a person holding an unused [invite](#admin) does. An identity already linked to an account always signs in, in both modes. The session is the cookie `gamestack_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` unless `GAMESTACK_COOKIE_SECURE=false`), valid 30 days from the last use. A browser's `POST`, `PUT`, `PATCH` and `DELETE` requests under `/api` are refused with `403` when their `Origin` header names another site than the one served (the request's own host, `GAMESTACK_PUBLIC_ORIGIN` or the origin of `DISCORD_REDIRECT_URI`); requests without an `Origin` header (curl, apps) are not affected. A request for a `Host` not in `GAMESTACK_ALLOWED_HOSTS` gets `400`.

| Method and path | Purpose |
| --- | --- |
| `GET /api/auth/providers` | No session needed. `{"auth": "accounts", "providers": ["discord", "steam"], "signup": "open"}` (`signup` is `GAMESTACK_SIGNUP`): Steam is always listed, Discord only when its client id and secret are set. `{"auth": "none", "providers": []}` with `GAMESTACK_AUTH=none`. |
| `GET /api/auth/discord/login` | `302` to Discord's authorization page and a short-lived `gamestack_oauth` cookie that ties the sign-in to this browser. |
| `GET /api/auth/discord/callback` | Where Discord returns (`code`, `state`); `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/discord/callback` is the redirect URI to register with Discord. |
| `GET /api/auth/xbox/login`, `GET /api/auth/xbox/callback` | Microsoft sign-in (needs `XBOX_CLIENT_ID` and `XBOX_CLIENT_SECRET`; same state cookie, `?link=1` and invite handling as Discord). The callback exchanges the code, signs in to Xbox Live and takes the xuid and gamertag; the tokens are stored encrypted for the sync. Failures redirect with `auth_error` `xbox_error`, `xbox_no_profile` (no Xbox profile) or `xbox_child_account`. |
| `GET /api/auth/steam/login` | `302` to `https://steamcommunity.com/openid/login` (`checkid_setup`, identifier select, `return_to=<origin>/api/auth/steam/callback?state=...`, `realm=<origin>`), with the same cookie. |
| `GET /api/auth/steam/callback` | Where Steam returns. Requires `openid.mode=id_res`, Steam's exact `op_endpoint`, the `return_to` we sent (state included) and the matching state cookie, a `claimed_id` of `https://steamcommunity.com/openid/id/<17 digits>`, signed identity, nonce, return URL and endpoint, a fresh `response_nonce` not seen in the last ten minutes, and `is_valid:true` from Steam's `check_authentication`. The name and avatar come from GetPlayerSummaries when `STEAM_API_KEY` is set, else the SteamID is the name. |
| `GET /api/auth/{discord,steam}/login?link=1` | Needs a session: the callback attaches the identity to the signed-in user instead of signing in. |
| `GET /api/auth/{discord,steam}/login?invite=<token>` | With `GAMESTACK_SIGNUP=invite` the sign-in may create an account with this unused, unexpired invite (kept in an `HttpOnly` cookie across the round trip; used up when the account is created). The web app's `/invite/<token>` page links here. |
| `GET /api/auth/me` | `{"auth": "accounts", "signup": "open" \| "invite", "user": {"id", "display_name", "avatar_url", "is_admin", "providers": {"discord": {"id", "name", "avatar_url", "linked_at"} \| null, "steam": ... \| null, "xbox": ... \| null}, "connections": {"psn": {"online_id", "avatar_url", "linked_at", "expires_at", "needs_reconnect"} \| null, "gog": {"username", "linked_at", "needs_reconnect"} \| null, "nintendo": {"nickname", "linked_at", "needs_reconnect"} \| null}}}`, or `401` without a session. With `GAMESTACK_AUTH=none` it is `{"auth": "none", "user": null}` (no sign-in, nothing to sign out of). |
| `PATCH /api/auth/me` | Body `{"display_name"}` (1 to 100 characters; control characters are removed and runs of spaces collapse; `400` if nothing is left, `422` for a bad length). Answers like `GET /api/auth/me`. The name is also what exports are named after. |
| `DELETE /api/auth/me` | Delete your own account with its library and everything in it, your sessions and linked sign-ins. The JSON body must be `{"confirm": "<your display name>"}` (`400` when it differs, `422` without a body). `204` and the session cookie is cleared. There is no undo. |
| `DELETE /api/auth/{discord,steam}` | Unlink a provider: `204`. Unlinking Steam or Xbox also deletes that store's data (see "Deleting a store's data"). `404` if it is not linked, `409` if it is the user's last sign-in method. |
| `POST /api/auth/logout` | Deletes the session (the cookie's, else the bearer token's) and the cookie: `204`. |
| `GET /api/auth/{discord,steam,xbox}/login?native=1` | Native app sign-in. The flow ends at `gamestack://auth?code=<code>` (no session cookie) or `gamestack://auth?error=<code>` (same codes as the web, also for a failure before the provider page). A native flow is never silent: Discord gets `prompt=consent` and Microsoft `prompt=select_account` (the web keeps `prompt=none` and `approval_prompt=auto`). With `link=1` and `ticket=<ticket>` the callback links nothing: it ends at `gamestack://auth?link_code=<code>`, and the app finishes with `POST /api/auth/link/finish`. A missing, used, expired or wrong ticket ends at `?error=sign_in_required`. |
| `POST /api/auth/native/exchange` | Body `{"code"}`: the one-time code (60 seconds, in memory, used once) for `{"token"}`, a new session token. `400` for an unknown, used or expired code. Rate limited like the other auth routes. |
| `POST /api/auth/link/finish` | Needs a session (cookie or bearer). Body `{"code"}`: the `link_code` from the app redirect (60 seconds, in memory, used once, also when refused). Links the identity only when the signed-in user is the one who minted the ticket. `200 {"linked": "<provider>"}`; `400 {"detail": "link_code_invalid"}`; `401` without a session; `403 {"detail": "wrong_user"}` when another user is signed in (nothing is linked); `409 {"detail": "already_linked"}` or `"provider_linked"`. Xbox tokens are stored only now. The stores sync in the background after it. |
| `POST /api/auth/link/start` | Needs a session. `{"ticket"}`: a one-time ticket (60 seconds, in memory) for `login?link=1&native=1&ticket=...`, so the app can link an account without a cookie. |

**Bearer sessions.** Every route that takes the session cookie also takes `Authorization: Bearer <token>` with the token from `native/exchange`; when both are sent the cookie wins. A bearer request never gets a `Set-Cookie`. The `Origin` check is unchanged: the app sends no `Origin`, and a browser cannot add an `Authorization` header to a cross-site request without a CORS preflight, which the server never allows. After a native sign-in or link, the stores sync in the background as on the web.

Every callback answers `302 /` on success (`302 /?linked=<provider>` when linking), and on any failure `302 /?auth_error=<code>`; nothing from the provider is echoed. Codes: `state_mismatch` (expired, replayed or started in another browser), `denied` (the user cancelled), `discord_error` / `steam_error` (the provider did not answer properly or the assertion did not verify), `invite_required` (`GAMESTACK_SIGNUP=invite` and no invite was presented), `invite_invalid` (the invite is unknown, used, expired or revoked), `already_linked` (that identity belongs to another user), `provider_linked` (this user already has an account of that provider linked), `sign_in_required` (linking needs a session). A new account gets its one (empty) library when it is created. The Steam account that is synced is the linked one (`providers.steam.id`), so unlinking Steam disconnects it. After a successful sign-in (Discord or Steam, new or existing account) the response also starts, in the background and after the redirect is sent, the same overdue-store check as automatic sync (`AUTO_SYNC_HOURS`; a store synced within the interval, a connection that needs reconnecting and a server without IGDB credentials are skipped). Linking is not a sign-in and syncs nothing.

The auth endpoints answer `404` with `GAMESTACK_AUTH=none`, and for a provider that is not configured.

### Admin

Admin-only (`403` for other users, `401` without a session), under `/api/admin`. An admin is an account with a linked identity listed in `GAMESTACK_ADMINS`; nobody else is, and the first account is not.

| Method and path | Purpose |
| --- | --- |
| `POST /api/admin/invites` | Body `{"days": 7}` (1 to 30, default 7). `201` with `{"id", "status", "created_at", "expires_at", "token", "url"}`; the token and the link (`<GAMESTACK_PUBLIC_ORIGIN>/invite/<token>`) appear only in this answer, the database keeps a SHA-256. `409` at 50 unused invites. |
| `GET /api/admin/invites` | `{"invites": [{"id", "status": "pending" \| "used" \| "expired", "created_by", "created_at", "expires_at", "used_by", "used_at"}]}`, newest first. |
| `DELETE /api/admin/invites/{id}` | Revoke (delete) an invite: `204`. |
| `GET /api/admin/users` | `{"users": [{"id", "display_name", "is_admin", "created_at", "last_login_at", "providers"}]}`. |
| `DELETE /api/admin/users/{id}` | Delete an account with its sessions, linked sign-ins and library (and everything in it): `204`. `409` for your own account (use `DELETE /api/auth/me` for that). |

## App access (OAuth)

Apps (a model client such as Claude, or the `gamestack` command line) reach the library at `<GAMESTACK_PUBLIC_ORIGIN>/mcp` with an OAuth 2.1 access token that the person approves in the browser. These tokens work only on `/mcp`, never on `/api`, and a session never works on `/mcp`. With `GAMESTACK_AUTH=none` none of the OAuth routes exist (`404`).

Scopes are `gamestack:read` and `gamestack:write` (write includes read). Asking for no scope asks for both; unknown scopes are ignored. All apps are public clients with PKCE `S256`. `resource` is optional and must be the `/mcp` address (`invalid_target`). Redirect URIs are `https`, or `http` on `localhost`, `127.0.0.1` or `[::1]`, without user info or fragment; they match exactly, except that the port of a loopback address is ignored. Browser-only clients on other sites are not supported.

| Method and path | Purpose |
| --- | --- |
| `GET /.well-known/oauth-authorization-server` | Server metadata (RFC 8414). The issuer is the public origin. |
| `GET /.well-known/oauth-protected-resource/mcp`, `GET /.well-known/oauth-protected-resource` | Resource metadata (RFC 9728). |
| `POST /oauth/register` | Dynamic client registration (RFC 7591): 1 to 5 redirect URIs of at most 500 characters; unsupported ones are dropped, and `400` when none remain. Invisible characters are removed from the name, which is cut at 100. The answer is always a public client. 10 a minute per IP. Only the newest 1000 apps that never signed in are kept. |
| `GET /oauth/authorize` | Checks the request and redirects to the approval page `/connect/<id>`. `code_challenge` is exactly 43 URL-safe characters and `state` at most 2048. Before approval, errors return to the app with `error`, `state` and `iss` only when its redirect address is loopback; otherwise a browser goes to `/connect/invalid` (`/connect/unknown-app` when the app is not registered) and other clients get `400`. 30 a minute per IP. |
| `POST /oauth/token` | `authorization_code` (the code works once, for 60 seconds) and `refresh_token`. Access tokens last 1 hour, refresh tokens 90 days. Each refresh gives a new refresh token; an old one still works for 60 seconds, and using it later ends the app's access. 60 a minute per IP. |
| `POST /oauth/revoke` | `token` and `client_id` (RFC 7009): ends the app's access. 60 a minute per IP. |

`gamestack-cli` is the built-in client. Its redirect URI is `http://127.0.0.1:<any port>/callback`.

The approval page and the Connected apps page use the signed-in session:

| Method and path | Purpose |
| --- | --- |
| `GET /api/v1/connect/{id}` | `{"client_name", "verified", "redirect_host", "loopback", "scopes"}`. `404` when unknown or older than 15 minutes. |
| `POST /api/v1/connect/{id}` | `{"approve", "access": "read" \| "write"}` (`access` defaults to `read` and never adds to what the app asked for): `{"redirect_to"}`. Works once. A cookie session must send an `Origin` header of this site (`403`). |
| `GET /api/v1/connected-apps` | `{"mcp_url", "apps": [{"id", "name", "verified", "redirect_host", "access", "created_at", "last_used_at"}], "changes": [{"id", "app", "summary", "created_at"}]}` with the newest 50 changes made by apps. `redirect_host` is where the app returns to, `null` for the command line. |
| `DELETE /api/v1/connected-apps/{id}` | Ends the app's access at once: `204`. |

## MCP (`/mcp`)

`/mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server over Streamable HTTP, for protocol 2026-07-28 and the older `initialize` versions. It is stateless and answers in JSON. Only `POST` works (`GET` and `DELETE`: `405`), bodies are at most 256 KiB (`413`), and an `Origin` header is checked like under `/api`. Send `Authorization: Bearer <access token>`; a missing or bad token gets `401` with `WWW-Authenticate: Bearer resource_metadata="...", scope="..."`. With `GAMESTACK_AUTH=none` no token is needed. Each app may send 120 requests a minute (`429` with `Retry-After`), and the tools that call IGDB have a limit of 60 a minute.

Games are named by `igdb_id`, statuses by name (any case). Playtime is in hours and ratings are 1 to 5. A read-only app does not see the write tools. Every change is listed under Connected apps (the newest 200 are kept). The prompt `what_to_play_next` (optional `mood`, `hours_per_week`) asks the model for a short ranked list.

| Read tool | Returns |
| --- | --- |
| `library_overview` | The signed-in person, status names with their meaning and counts, Up Next, goals, totals, rating average, connected stores. |
| `list_games` | Filtered and sorted games (50 by default, at most 100) and the total. A name search ignores case, accents and punctuation (`half life` finds Half-Life). Notes are cut to 200 characters. Rows of Wishlist games carry `steam_price`; `on_sale: true` lists only those on sale. |
| `get_game` | One game with full notes, description, genres, themes, modes, hours to beat, store playtime, achievements and DLC. |
| `play_next` | Games to play next, each with a reason (see "What to play next"). Optional `today`, `max_hours`, `store`, `round`. |
| `get_up_next`, `out_now` | The Up Next list; wishlisted games that just came out. |
| `upcoming_games`, `search_igdb` | Coming releases; an IGDB name search. |
| `list_people`, `play_together`, `year_in_review` | As on the web pages of the same name. |

| Write tool | Does |
| --- | --- |
| `move_games` | Moves games to a status; a finished status sets the finish date, as in the app. |
| `update_game` | Sets or clears rating, notes, finish date and target. |
| `set_up_next` | Replaces Up Next, in order (at most 5). |
| `add_game`, `fix_match` | Adds a game by `igdb_id`; changes a wrong IGDB match. |
| `set_hidden` | Hides or shows games. There is no delete tool. |

## Endpoints

All paths below are under `/api/v1` and need a session (except `/health` and `/ready`). Sections below the table give the shapes that are not obvious.

| Method and path | Purpose |
| --- | --- |
| `GET /health`, `GET /ready` | `/health` answers `{"ok": true, "version": "0.2.0"}` (the server version); `/ready` answers `{"ok": true}` and also checks the database (`503` when it is down). No session needed. |
| `GET /board` | `{"columns": [{"id", "name", "position", "cards": [Card]}], "hidden": [Card], "syncing": ["steam", ...]}`. `hidden` holds the cards the owner hid (see "Hiding games"), each with the `column_id` of the status it keeps; the `cards` of the columns never include them. A card has `id`, `igdb_id`, `position`, `notes`, `user_rating`, `finish_date`, `target` (`"beat"`, `"complete"`, `"endless"` or `null`, see "Targets"), `hidden` (boolean), `game`, `stores` (one entry per Steam, PlayStation, GOG, Nintendo or Xbox item with playtime and trophy or achievement progress), `platinum` (boolean: any of the game's achievement lists is platinum or mastered, see "Completion"), `achievement_percent` (integer 0 to 100: the best achievement list of the game, `null` without any), `no_achievements` (boolean: the game has none and counts as platinumed, see "Games without achievements") and `dlc`. May queue a time-to-beat lookup (see below). |
| `POST /columns` | `{"name"}` (1 to 100 characters) adds a status at the end: `201 {"id", "name", "position"}`. |
| `PATCH /columns/{id}` | `{"name"}` renames: `{"id", "name", "position"}`. |
| `PUT /columns/order` | `{"column_ids": [...]}` must list every status of the library exactly once (`400` otherwise): `{"ok": true}`. |
| `DELETE /columns/{id}` | `204`; `409` when it is the last status or still has cards. |
| `PATCH /cards/{id}` | `{"notes"?, "user_rating"? (1 to 5 or null), "finish_date"? (`YYYY-MM-DD` or null), "target"? (`"beat"`, `"complete"`, `"endless"` or null), "target_price_cents"? (1 to 100000000 or null, see "Wishlist prices"), "hidden"? (boolean, never null)}`; only the fields sent change, and any other `target` value is `422`. Returns `{"id", "notes", "user_rating", "finish_date", "target", "target_price_cents", "price", "hidden", "up_next_position"}`. Hiding a card also unpins it from Up Next. |
| `PATCH /cards/{id}/move` | `{"target_column_id", "before_card_id"?, "today"? (`YYYY-MM-DD`, the client's local day; clamped to within one day of UTC today), "stamp_finish"? (default `true`; send `false` for an Undo or put-back so it never sets a finish date)}`. Moving a card into a status named Finished or Completed (any case) sets its `finish_date` to `today` (UTC today when omitted) unless it already has one; moving out never clears it. Returns `{"ok", "card_id", "column_id", "position", "card", "finish_date_set"}` (`finish_date_set` is `[card_id]` when the move set the finish date, else `[]`), where `card` is the moved card in the same shape as the cards in `GET /board` (its `position` is the new one), so clients need not reload the board; positions of the other cards in both columns change too. `400` when `before_card_id` is not in the target status. |
| `POST /cards/move` | Move several cards to one status at once (see "Moving several cards"). Takes `today` and `stamp_finish` and sets finish dates like the single move. |
| `POST /cards/clear-finish-date` | `{"card_ids"}` (1 to 500, no repeats). Clears the `finish_date` of your cards in the list in one call and skips ids that are unknown or not yours (no `404`): the Undo of a move that set dates (`finish_date_set`). Returns `{"ok", "card_ids"}` with the ids it cleared. |
| `GET /up-next`, `PUT /up-next` | The Up Next queue (see "Up Next"). |
| `GET /people`, `GET /together?people=1,2&multiplayer=1` | Everyone on the server and what a group could play together (see "Play together"). |
| `GET /out-now?today=YYYY-MM-DD` | Wishlist games that came out in the last 14 days (see "Out now"). |
| `GET /on-sale` | Wishlist games that are on sale on Steam (see "Wishlist prices"). |
| `GET /play-next`, `PUT /play-next/{card_id}/snooze`, `DELETE /play-next/{card_id}/snooze` | Games to play next and "Not now" (see "What to play next"). |
| `POST /cards/hidden` | Hide or unhide several cards at once (see "Hiding games"). |
| `DELETE /cards/{id}`, `POST /cards/delete` | Remove one or several games from the library (see "Removing games"). |
| `GET /igdb/search?q=` | `q` is 1 to 200 characters. `{"results": [{"igdb_id", "name", "slug", "cover_url", "aggregated_rating"}]}`; `502` when IGDB fails, `503` with the not-configured message (see "Integrations") when the server has no IGDB credentials. |
| `POST /games` | `{"igdb_id", "column_id"?, "restore"?}` (`restore: true` is for the undo of a removal: the card gets back whether a sync added it; without it the game counts as added by hand) fetches the game from IGDB if needed and adds a card (to `column_id`, else the status named Wishlist; a game that already has a card keeps it where it is): `201 {"game", "card_id", "column", "is_dlc"}`, where `column` is the card's status `{"id", "name"}`. DLC gets no card of its own (`card_id` and `column` are `null`). `404` for an unknown IGDB id, `502` when IGDB fails. |
| `GET /games/{igdb_id}` | One game: `game`, `igdb_data` (IGDB's raw record), `card` (`{"id", "notes", "user_rating", "finish_date", "target", "target_price_cents", "price", "hidden", "up_next_position", "column_id"}` or `null`), `stores` and `dlc`. `404` when the game is not in the local catalog yet. |
| `GET /games/{igdb_id}/achievements`, `GET /achievements/recent` | Achievements and trophies (see "Achievements"). |
| `GET /completion` | Trophy case, almost there, quick wins, maybe finished, targets, gone cold, pace and burndown (see "Completion"). |
| `GET /goals`, `PUT /goals` | Yearly goals and progress (see "Goals"). |
| `GET /badges` | Badges and milestones (see "Badges"). |
| `GET /activity`, `GET /games/{igdb_id}/activity` | Playtime history (see "Playtime history"). |
| `GET /review/{year}` | Year in review (see "Year in review"). |
| `GET /upcoming` | Anticipated games from IGDB by release group, for your platforms (see "Upcoming releases"). |
| `POST /internal/refresh-upcoming` | Scheduler only: asks IGDB again for the Upcoming queries (see "Upcoming releases"). |
| `GET /stats` | Library statistics (see "Stats"). |
| `GET /integrations` | Which stores are connected (never secrets; see "Integrations"). |
| `PUT /integrations/steam`, `PUT /integrations/steam/settings`, `PUT /integrations/psn`, `PUT /integrations/gog`, `GET /integrations/nintendo/login`, `PUT /integrations/nintendo`, `DELETE /integrations/psn`, `DELETE /integrations/gog`, `DELETE /integrations/nintendo`, `POST /integrations/{steam,psn,gog}/test` | Save, remove and test connections (see "Integrations"). |
| `POST /sync/steam`, `/sync/psn`, `/sync/gog`, `/sync/nintendo`, `/sync/xbox` (needs a linked Xbox account) | Queue a sync: `202 {"id", "status"}`; `409` when one is already queued or running for the store, or the store is not connected. The run does not start by itself: `POST /sync/step` drives it. |
| `POST /sync/step` | Runs the next queued or running sync of the library for about 20 seconds, then answers `{"runs": [Run], "advanced": run id or null, "pending": bool}` (`runs` as in `GET /sync/runs`). Call it again while `pending` is true (the web page does: after 300 ms when a run advanced, else every 2 seconds). When nothing is queued it runs cheap housekeeping. A run that no client drives stays queued; one that loses its driver is picked up again after its lease (330 seconds) ends and fails after 3 interruptions. |
| `GET /sync/runs?limit=20`, `GET /sync/runs/{id}` | `{"runs": [Run]}` (`limit` 1 to 100, newest first) and one `Run`: `{"id", "platform", "status": "queued/running/completed/failed", "started_at", "finished_at", "summary", "error_message", "progress"}`; `progress` is `{"stage", "done", "total"}` (all `null` until the sync reports): `stage` is a label such as "Reading trophy lists", `done` and `total` count the items of that stage and are `null` when the work cannot be counted. Written at most about once a second while the run is `running`, and all three are `null` again once the run has completed or failed; `summary.skipped_sources` lists parts that were skipped (`{"source", "error"}`). Title matching stops after 3 IGDB errors in a row, adds `matching`, and the next sync retries. A title that IGDB rejects with `400` counts as a lookup error only and does not add to the 3. |
| `GET /sync/{steam,psn,gog,nintendo,xbox}/items`, `GET /sync/{steam,psn,gog,nintendo,xbox}/unmatched`, `PATCH .../items/{key}/classification`, `POST .../items/{key}/match`, `GET /sync/psn/items/{title_id}/candidates` | Store items and manual matching (see "Store items"). |
| `GET /export.json`, `GET /export.csv` | Download the library (see "Export"). |

An id that belongs to another account's library answers `404`.

## Integrations

`GET /integrations` returns presence and masked ids only:

```json
{"steam": {"configured": true, "linked": true, "steam_id_hint": "••••1234", "import_wishlist": true},
 "psn": {"configured": true, "online_id": "name", "expires_at": null, "needs_reconnect": false},
 "gog": {"configured": true, "username": "name", "needs_reconnect": false, "login_url": "https://auth.gog.com/auth?..."},
 "nintendo": {"configured": true, "nickname": "name", "needs_reconnect": false},
 "xbox": {"configured": true, "gamertag": "name", "needs_reconnect": false},
 "service": {"igdb": {"configured": false, "message": "Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env"},
             "steam": {"configured": true, "message": null},
             "xbox": {"configured": true, "message": null}}}
```

The stores are the account's own. `steam.linked` says the account has a linked Steam account (the one that is synced); `steam.configured` also needs the server key. `service` is the server-wide setup, the same for every account except the wording: `igdb` (`IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET`) and `steam` (`STEAM_API_KEY`) and `xbox` (`XBOX_CLIENT_ID` and `XBOX_CLIENT_SECRET`; "Set XBOX_CLIENT_ID and XBOX_CLIENT_SECRET in .env" for an admin, "Xbox is not set up on this server yet" for others) each have `configured` and, when it is false, a `message`: "Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env" / "Set STEAM_API_KEY in .env" for an admin (and with `GAMESTACK_AUTH=none`), "Game search is not set up on this server yet" / "Steam sync is not set up on this server yet" for everyone else. `GET /igdb/search` answers `503` with that message while IGDB is not set up. `import_wishlist` is the account's Steam wishlist setting (default `true`).

| Call | Body and answer |
| --- | --- |
| `PUT /integrations/steam` | Only with `GAMESTACK_AUTH=none`: `{"steam_id"}` (a different SteamID64 is checked with Steam first; `502` when Steam does not know it, and nothing changes) (a 17-digit SteamID64; `400` when missing, `422` for any other field such as `api_key`): `{"configured", "steam_id_hint"}`. With accounts it answers `409` "Link Steam on the Account page": the synced account is the linked one. |
| `PUT /integrations/steam/settings` | `{"import_wishlist": bool}` (fields left out are unchanged; credentials are kept): `{"import_wishlist"}`. |
| `PUT /integrations/psn` | `{"npsso"}` (the value or the whole JSON of the ssocookie page; stored encrypted, used only to renew the sign-in, removed on disconnect and never returned): `{"configured": true, "online_id"}`. `expires_at` is `null` while the NPSSO is stored, because Sony does not say when it ends; a connection without it has the refresh token's date. `400` for an unreadable value, `502` when Sony refuses. With accounts, it also links the PSN account (Sony's accountId, from the same profile call that gives the online id and avatar) to the signed-in user in the same transaction as the tokens: `409` "This PlayStation account is already connected to another Gamestack account" when another user has it (nothing is stored), `502` when the profile cannot be read. Connecting a different PSN account replaces your own link and deletes the old account's data (see "Deleting a store's data"). With `GAMESTACK_AUTH=none` nothing is linked. |
| `PUT /integrations/gog` | `{"code"}` (the login code or the redirect address; used once, not stored): `{"configured": true, "username"}`. `400`, `502` as above. With accounts, it also links the GOG account (GOG's user id from the token response) to the signed-in user in the same transaction as the tokens: `409` "This GOG account is already connected to another Gamestack account" when another user has it (nothing is stored), `502` when GOG gives no user id. Connecting a different GOG account replaces your own link. A connection made before links existed is linked by the next token refresh (skipped without error if another user holds the account). With `GAMESTACK_AUTH=none` nothing is linked. |
| `GET /integrations/nintendo/login` | `{"login_url"}`: Nintendo's sign-in page. The PKCE verifier of that link stays on the server (in memory, per library, 15 minutes, used once); a second call replaces it. |
| `PUT /integrations/nintendo` | `{"link"}` (the "Select this account" link, `npf54789befb391a838://auth#session_token_code=...`; used once, not stored): `{"configured": true, "nickname"}`. `400` when the link has no code, `502` when there is no pending login ("The login link expired") or Nintendo refuses. The session token (valid about two years) is stored encrypted and never returned. With accounts, it also links the Nintendo account (the id token's `sub`) in the same transaction: `409` "This Nintendo account is already connected to another Gamestack account" when another user has it (nothing is stored). With `GAMESTACK_AUTH=none` nothing is linked. When Nintendo rejects the session token (HTTP 400 or 401), the connection shows `needs_reconnect` and automatic syncs skip it. |
| `DELETE /integrations/psn`, `DELETE /integrations/gog`, `DELETE /integrations/nintendo` | `204`; removes the saved tokens and the account link, so the account can be connected elsewhere. |
| `POST /integrations/steam/test` | `{"connected": true, "persona_name"}`; `502` on failure. |
| `POST /integrations/psn/test`, `POST /integrations/gog/test` | `{"connected": true, "online_id"}` or `{"connected": true, "username"}`; `409` when not connected, `502` on failure. |

### Deleting a store's data

`DELETE /integrations/{psn,gog,nintendo}` and `DELETE /api/auth/{steam,xbox}` delete, for the caller's library and that store only: the store's library items, achievements, playtime history, sync runs and saved sign-in, and for Steam the imported wishlist. Connecting a different account of the same store does the same for the old account (with `GAMESTACK_AUTH=none`: `PUT /integrations/steam` with another SteamID64, or a PlayStation, GOG or Nintendo connect of another account). Connecting the same account again, an expired or refused sign-in, a failed connect and a failed sync delete nothing. A `DELETE` when nothing is connected deletes nothing. A sync of that store that is running stops without writing.

A card of a game that the deleted data referred to is also deleted when all of these are true: no item of any store and no wishlist entry still refers to the game; a sync added the card; it has no notes, rating, finish date or target; it is not in Up Next and not hidden; it was never moved by hand to Finished or Completed; and its status is named Wishlist, Owned or Completed. Removed-game records stay.

A missing or wrong `APP_ENCRYPTION_KEY` makes anything that reads or saves credentials answer `503`.

The sign-in routes, sync start, the credential tests and `PUT` calls above, IGDB search, and add-game of a game that is not stored yet are rate limited per client IP; beyond the limit they answer `429` with a `Retry-After` header (seconds).

## Store items

Each store has `items` (every item of the library), `unmatched` (items that match no IGDB game and are not hidden), a `classification` call and a `match` call. `{key}` is the Steam app id, the PlayStation `title_id` (like `concept:123`, it may contain `/` or `:`; clients may percent-encode it) the GOG `product_id` the Nintendo `title_id` (16 hex digits) or the Xbox `title_id` (decimal).

- `GET /sync/steam/items` returns `{"items": [{"app_id", "title", "app_type", "igdb_id", "playtime_forever", "last_played_at", "achievements_earned", "achievements_total"}]}`; `unmatched` has `app_id`, `title`, `app_type` and `playtime_forever`.
- `GET /sync/psn/items` returns `{"items": [{"title_id", "title", "app_type", "igdb_id", "platforms", "playtime_forever", "last_played_at", "sources", "owned", "ps_plus", "image_url", "trophy_progress", "platinum"}]}`; `unmatched` has the same keys minus `igdb_id`, `last_played_at` and `owned`. `GET /sync/psn/items/{title_id}/candidates` returns `{"candidates": [...]}`, suggested IGDB matches (`502` when IGDB fails).
- `GET /sync/gog/items` and `unmatched` return `{"items": [{"product_id", "title", "app_type", "igdb_id", "image_url"}]}`.
- `GET /sync/nintendo/items` and `unmatched` return `{"items": [{"title_id", "title", "app_type", "igdb_id", "playtime_forever", "first_played_at", "last_played_at", "image_url"}]}`. `title` is the title id until Nintendo reports a name. Nintendo has no owned-library list: an item exists once it has playtime.
- `GET /sync/xbox/items` and `unmatched` return `{"items": [{"title_id", "title", "app_type", "igdb_id", "playtime_forever", "last_played_at", "image_url", "achievements_earned", "achievements_total"}]}`. Xbox has no owned-library list: an item exists once the title was played. `perfect` on a card's Xbox store entry means every achievement is earned (completion `mastered`).
- `PATCH /sync/{store}/items/{key}/classification` takes `{"app_type": "game" | "dlc" | "other"}` and returns the key and `app_type`. `other` hides the item from Unmatched titles, and later syncs keep the choice.
- `POST /sync/{store}/items/{key}/match` takes `{"igdb_id"}` or `{"igdb_ref"}` (send one). `igdb_ref` is text: an IGDB ID (`"1942"`) or an IGDB game link (`"https://www.igdb.com/games/hades"`). It links the item to that IGDB game (fetching it if needed), adds a card in the status named Owned when there is none, nests DLC under its base game and clears a dismissal of the game. It returns `{"matched": true, "game"}`. Errors: `404` for an unknown item, IGDB ID or link name; `422` for text that is not an ID or an IGDB game link; `502` when IGDB is not configured or does not answer. The link is stored as a manual match, so later syncs keep it.
- `POST /games/{igdb_id}/match` takes `{"igdb_id"}` or `{"igdb_ref"}` like the call above and changes which IGDB game the library entry is (`{igdb_id}` is the current game). Every store item of the library linked to the current game moves to the chosen one as a manual match, and the card moves with its status, position, rating, notes, finish date and target. When the library already has a card for the chosen game, that card stays and takes the old card's rating, notes, finish date and target where it has none; the old card is deleted. The status and position of the old card are kept unless the kept card is already outside the status named Wishlist; notes are joined (old first, blank line between); the earlier added date is kept; the card is hidden only if both were. A removed-game record for the chosen game fills the card's empty fields and is cleared, or, when there is no card, creates the card from it (or moves to the chosen game when the old game was removed too). The old game is recorded as removed, so a sync cannot match an item back to it; adding it again clears that. An IGDB link may have more path parts after the game name. It returns `{"game", "card_id"}`. Errors: `404` when the library has neither a card nor a store item for the current game, or IGDB does not know the game; `400` when the chosen game is DLC; `422` and `502` as above.

## Stats

`GET /stats` is computed from the local database for the library's cards:

```json
{"game_count": 120,
 "column_counts": [{"id": 1, "name": "Owned", "count": 40}],
 "playtime": {"total_minutes": 52000, "steam_minutes": 40000, "playstation_minutes": 12000, "played_games": 80},
 "store_counts": {"steam": 90, "playstation": 30, "gog": 10, "nintendo": 4, "xbox": 12},
 "finished_count": 25,
 "backlog": {"hours": 142.4, "games": 9, "unknown": 3},
 "perfect_count": 6,
 "ratings": {"average": 4.1, "rated": 30, "unrated": 90, "distribution": [{"stars": 1, "count": 0}, "... 5 entries"]},
 "finished_by_year": [{"year": 2025, "count": 12}],
 "achievements": {"total": 120, "unlocked": 61, "by_month": ["..."], "rarest": ["..."]},
 "top_played": [{"igdb_id": 113112, "name": "Hades", "cover_url": "//...", "minutes": 840}]}
```

Playtime is summed across stores per game (GOG has none; `nintendo_minutes` and `xbox_minutes` are those stores' shares). `store_counts` counts a game owned on two stores for both. A game counts as `finished_count` when it has a finish date or sits in a status named Finished or Completed (case-insensitive); `finished_by_year` uses finish dates only. `perfect_count` is games with every Steam achievement or a PlayStation platinum or 100%, plus games without achievements (see "Games without achievements"). `achievements` is described under "Achievements" and `backlog` under "Time to beat". `top_played` has at most ten games.

## Export

`GET /export.json` and `GET /export.csv` answer with `Content-Disposition: attachment; filename="gamestack-<display name>-<date>.<ext>"` (just `gamestack-<date>.<ext>` without sign-in or a usable name) and `Cache-Control: no-store`. The JSON is `{"format": "gamestack-export", "version": 1, "exported_at", "statuses": [{"name", "position"}], "games": [...]}`; each game has the IGDB fields (title, release date, cover, ...), `status`, `position`, `rating`, `finish_date`, `target` (`"beat"`, `"complete"`, `"endless"` or `null`), `hidden` (boolean; hidden games are exported, it is your data), `notes`, `added`, `steam`, `playstation`, `gog`, `nintendo`, `xbox` (arrays of store items) and `dlc`. It also has `"goals": {"finished_per_year", "platinums_per_year"}` (integers or `null`). The CSV has one row per game (it does not carry `target`) with the columns `igdb_id, title, status, position, rating, finish_date, hidden (`true` or empty), notes, added, release_date, steam_app_id, steam_playtime_minutes, steam_achievements_earned, steam_achievements_total, psn_platforms, psn_playtime_minutes, psn_trophy_progress, psn_platinum, psn_plus, gog_product_id`; text starting with `=`, `+`, `-` or `@` is prefixed with `'` so spreadsheets do not run it. `just import-csv` reads it back (a `hidden` of `true` hides the added game). No tokens, keys or account ids are included, and removed games are left out.

## Time to beat

Every game summary (`game` in board cards, `GET /games/{igdb_id}`, DLC entries and the `POST /games` response) has `time_to_beat`: `null` when IGDB has no figure (or it has not been fetched yet), else

```json
{"hastily": 8.5, "normally": 12.0, "completely": 20.3, "count": 14}
```

Values are **hours** (one decimal); each of `hastily` (rushed), `normally` (main story) and `completely` can be `null`, and `count` is IGDB's number of submissions (or `null`). Clients that need one number use `normally`, else `hastily`, else `completely`. The figures are read from the local database; they are fetched from IGDB (`game_time_to_beats`) when a game is added or a Steam sync matches it, and filled in for existing games at the end of every successful store sync (up to 500 of the library's due games, in batches of 200; an IGDB error is counted as `time_to_beat_errors` in the run summary and does not fail the sync). `GET /board` never calls IGDB. Seconds are stored; the API rounds to 0.1 h.

`GET /stats` has `"backlog": {"hours": 142.4, "games": 9, "unknown": 3}`: the estimated hours to beat (main-story estimate as above) of every game without a finish date and without an `"endless"` target, in a status other than Wishlist, Finished, Completed, Gave up and Not gonna bother (matched case-insensitively), `games` being how many of those have an estimate and `unknown` how many do not.

## Playtime history

Steam and PlayStation report cumulative playtime only, so each Steam or PlayStation sync stores a snapshot per store item whose playtime changed since the item's last snapshot. Activity is each **increase over the item's highest total seen so far** (its high-water mark), attributed to the **UTC date of the snapshot** that reached it. This is an approximation: with the daily automatic sync the granularity is about a day, and playtime from several days between two syncs lands on the day of the second one. Decreases (resets) are ignored, and playtime counts again only once it passes the earlier high, so a dip and recovery is never counted twice. Playtime of a game owned on several stores is added up. A game already in a store's first sync is a baseline, not activity (first seen with 5 h counts nothing; 2 h more at the next sync counts 2 h). A game that first appears in a later sync of a store that already had history (a new purchase) counts from zero: its first sync records a 0-minute snapshot just before the real one, so the playtime it had then is activity. Snapshots are kept when a store drops an item, and attribution is **retroactive**: each snapshot belongs to the game its item is matched to now, or, when the item no longer exists, to the game recorded when the snapshot was taken. Activity of an item matched later therefore moves to the game for the whole window, not only from the match on.

### `GET /activity?days=90`

`days` is 1 to 366 (default 90); the window is the last `days` UTC days including today. Only snapshots up to now count.

```json
{
  "days": 90, "from": "2026-08-27", "to": "2026-11-24", "total_minutes": 1260,
  "by_day": [{"date": "2026-08-27", "minutes": 0}, "... one entry per day, oldest first, zeros included"],
  "games": [
    {"igdb_id": 113112, "title": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
     "minutes": 840, "last_active": "2026-11-23T12:00:00+00:00"}
  ]
}
```

`games` has the games matched to the library with activity in the window, most minutes first; `last_active` is the time of the latest snapshot that gained playtime. `total_minutes` and `by_day` also count store items that are not matched to a game yet, so they can exceed the sum of `games`.

### `GET /games/{igdb_id}/activity`

`404` for an unknown IGDB game. `playtime_history` has one point per capture time (sync) at which one of the game's store items changed, oldest first: `date` is the ISO 8601 UTC time and `minutes` the game's cumulative playtime then, all its store items added up with each carried forward at its latest value. The series starts at the first capture where every one of the game's items has a snapshot, so a store whose history began later does not make the line climb; it is empty or has one point until a game's playtime has changed once, and clients draw a chart from two points.

```json
{"igdb_id": 113112, "playtime_history": [
  {"date": "2026-11-01T10:00:00+00:00", "minutes": 60},
  {"date": "2026-11-10T10:00:00+00:00", "minutes": 180}
]}
```

## Year in review

### `GET /review/{year}`

`year` is 1970 to 2100 (else `422`). Everything is your library's, in UTC, and read from the local database. A year without data returns the same shape with zeros and `"empty": true`.

```json
{
  "year": 2026,
  "years": [2024, 2025, 2026],
  "empty": false,
  "finished": {"count": 2, "games": [
    {"igdb_id": 113112, "title": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
     "finish_date": "2026-03-05", "user_rating": 5}]},
  "perfect": {"count": 2, "platinums": 1, "games": [
    {"igdb_id": 113112, "title": "Hades", "cover_url": "//...", "store": "steam", "kind": "complete",
     "earned_at": "2026-01-09T12:00:00+00:00"}]},
  "achievements": {"unlocked": 41, "rarest": "an unlock as in /achievements/recent, or null"},
  "playtime": {"available": true, "partial": true, "total_minutes": 5400,
    "top_games": [{"igdb_id": 113112, "title": "Hades", "cover_url": "//...", "minutes": 840}]},
  "added": {"count": 12, "games": [{"igdb_id": 113112, "title": "Hades", "cover_url": "//..."}]},
  "genres": [{"name": "Role-playing (RPG)", "count": 2}],
  "by_month": [{"month": "2026-01", "finished": 0, "unlocks": 3, "minutes": 120}, "... 12 entries"]
}
```

- `years` lists the years (ascending) with a finish date, an unlock, an added game or at least one playtime snapshot (a sync that saw playtime change); it need not contain the requested year.
- `finished` is the cards whose **finish date** falls in the year (a status alone does not count), oldest first. `genres` are the most common IGDB genres of those games (at most 6), when IGDB data is stored.
- `perfect` is one entry per achievement or trophy list finished in the year: `kind` `"platinum"` (the platinum trophy was earned) or `"complete"` (every achievement earned; the date is the last unlock). Only games matched to the library are listed. `platinums` is how many are platinums.
- `achievements.unlocked` counts unlocks dated in the year; `rarest` is the one with the lowest global rarity, `null` if none has a rarity.
- `playtime` comes from the snapshot history above, which only exists since that feature shipped. `available: false` (with `total_minutes` and each month's `minutes` `null`) means no history existed by the end of the year; `partial: true` means history began during the year, so the total misses what came before. `top_games` has the ten most played games of the year.
- `added` counts the cards created in the year (`games` lists the first 48). A library imported in one go therefore shows its import date.

## Achievements

Steam achievements and PlayStation trophies share one shape. `store` is `"steam"` or `"psn"`. `rarity` is the percent of players who earned it (Steam: global percentage, PlayStation: `trophyEarnedRate`) or `null`.

### `GET /games/{igdb_id}/achievements`

Query: `reveal=1` shows the real name and description of hidden achievements that are still locked (otherwise `"name": "Hidden achievement"`, `"description": null`, and `icon_url` and `icon_locked_url` are `null` too, so the icon cannot give it away). `404` for an unknown IGDB game; a game without achievements returns `"stores": []`. The response also has `no_achievements`, true when the game counts as platinumed without achievements (see "Games without achievements" under Completion); the web app then shows a message instead of an empty section.

```json
{
  "igdb_id": 113112,
  "stores": [
    {
      "store": "steam",
      "item_key": "1145360",
      "game_key": "1145360",
      "title": "Hades",
      "summary": {"total": 49, "earned": 20, "locked": 29, "percent": 40},
      "completion": null,
      "groups": [],
      "achievements": [
        {
          "id": "ACH_FIRST_ESCAPE",
          "name": "Escaped!",
          "description": "Escape from the Underworld.",
          "icon_url": "https://shared.fastly.steamstatic.com/community_assets/images/apps/1145360/abc.jpg",
          "icon_locked_url": "https://shared.fastly.steamstatic.com/community_assets/images/apps/1145360/def.jpg",
          "hidden": false,
          "earned": true,
          "earned_at": "2026-03-01T12:00:00+00:00",
          "rarity": 42.5,
          "trophy_type": null,
          "group": null
        }
      ]
    }
  ]
}
```

- One entry per list of achievements: a Steam app, or a PlayStation trophy list (`game_key` is the `NPWR…` id, so a game with PS4 and PS5 versions has two entries). `item_key` is the Steam app id or PlayStation title key of the library item.
- `completion` is `"complete"`, `"platinum"`, `"mastered"` or `null` (see "Completion"); `complete` wins over `platinum`.
- `achievements` are sorted earned first (newest unlock first), then locked by `rarity` descending (most common first, unknown last).
- PlayStation entries have `trophy_type` (`bronze`, `silver`, `gold`, `platinum`), `group` (`default` or a DLC group id) and `summary.by_type`: `{"platinum": {"earned", "total"}, "gold": ..., "silver": ..., "bronze": ...}`. Steam entries have `icon_locked_url` (a grey icon); PlayStation uses `icon_url` for both states. Steam icon URLs are always served on `https://shared.fastly.steamstatic.com/community_assets/images/apps/<appid>/<file>`: Steam's API still returns the legacy `.../steamcommunity/public/images/apps/...` path, which no longer loads, so the server rewrites it when storing and again when serving (the web app falls back to the legacy URL once if an icon fails).

- `groups` is `[]` for Steam. A PlayStation entry has one object per trophy group, `"default"` (the base game) first, then the DLC packs in id order: `{"id": "001", "name": "Extra Pack", "icon_url": "https://..." | null, "earned": 3, "total": 12, "complete": false}`. `name` is Sony's group name, read whenever the list's trophies are (re)synced; when it is unavailable it is `"Base game"` for `default` and `"DLC 1"`, `"DLC 2"`, ... for the packs. `icon_url` goes through the same host check as other icons. Each achievement's `group` matches a group `id`.

### `GET /achievements/recent?limit=50`

`limit` is 1 to 200 (default 50). Latest unlocks across the library (only items matched to a game), newest first. `game_key` is the list the achievement belongs to (see above); `store`, `game_key` and `id` together identify an unlock, since the same `id` can occur in several lists:

```json
{"unlocks": [
  {"igdb_id": 113112, "game_name": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
   "store": "steam", "game_key": "1145360", "id": "ACH_FIRST_ESCAPE", "name": "Escaped!", "description": "...",
   "icon_url": "https://...", "trophy_type": null, "earned_at": "2026-03-01T12:00:00+00:00", "rarity": 42.5}
]}
```

### `achievements` in `GET /stats`

```json
{"total": 120, "unlocked": 61,
 "by_month": [{"month": "2025-12", "count": 3}, "... 12 entries, oldest first, the current month last"],
 "rarest": ["up to 5 unlocks with the shape above, lowest rarity first (unlocks without a rarity are left out)"]}
```

`total` counts every achievement of matched library games, `unlocked` the earned ones.

### In the export

`GET /export.json` lists each game's Steam items with `achievements` and PlayStation items with `trophies`: the objects above (hidden ones unmasked) plus `list` (the trophy list id). No tokens or account ids are included.

### How the data is collected

- **Steam**: for a game whose playtime changed since the last check (the same gating as the progress figures, at most 750 games per sync), `GetPlayerAchievements` supplies the unlock state and time. Names, descriptions, icons, hidden flags and global percentages (`GetSchemaForGame/v2`, `GetGlobalAchievementPercentagesForApp/v2`) are cached per app, shared by all accounts and refetched after 30 days; at most 300 apps per sync are fetched (two requests each). Stale definitions are refetched when one of the profile's games is next checked (a playtime change), not on their own. An app whose definitions cannot be fetched (or come back empty) is stored as an empty list and asked again after a day, so it cannot hold up other games. A failed player request skips that game until its playtime changes; a "private" answer, or three failures in a row, ends the pass and those games are retried by the next sync.
- **PlayStation**: a trophy list is read (two requests: its definitions and the account's earned state) only when Sony reports different progress than at the last read, at most 150 lists per sync, most recently updated first. A list that fails is skipped for a day; three failures in a row end the pass.
- A failure never fails a sync: it is listed in `summary.skipped_sources` and retried by a later sync (after a day for definitions and trophy lists).

## Completion

Completion is worked out from the stored achievements, per list: one Steam app or one PlayStation trophy list (`game_key`). A list has a status:

- `platinum`: PlayStation, the platinum trophy is earned. Its date is that trophy's `earned_at`.
- `complete`: PlayStation, every trophy is earned, DLC groups included, on top of the platinum. `complete` wins over `platinum`.
- `mastered`: every achievement of the list is earned and the list has at least one. This is a Steam app at 100% (Steam has no platinums) or a PlayStation list without a platinum trophy at 100%. Its date is the latest `earned_at`; `null` when no unlock has a date.

A game counts as platinumed when any of its lists is `platinum`, `complete` or `mastered`. Only games on the board count (removed games do not). `completion` on an entry of `GET /games/{igdb_id}/achievements` is `"complete"`, `"platinum"`, `"mastered"` or `null`. In the cards of `GET /board`, `platinum` is that per-game boolean and `achievement_percent` the best list's percent.

**Games without achievements.** A game with no achievements counts as platinumed (the owner's rule), but only when a store said so for sure; missing data (a private profile, a failed or unclear answer, a game not synced yet) never counts. The one place that decides it is `no_achievement_games` in `backend/app/completion.py`:

- Steam: the app is a game (not DLC) and the last achievements check got Steam's definitive answer, `GetPlayerAchievements` saying "Requested app has no stats" or succeeding without any achievement. The sync stores it as `steam_library_items.no_achievements` (migration `0029`), clears it as soon as the game has achievements, and leaves it alone on a failed, private or unclear (bare HTTP 400) answer. Only played games are checked, so an unplayed game is not counted until it has been.
- PlayStation: not included. A title without a stored trophy list could just as well be unsynced, so there is no definitive answer to go on.
- GOG: not included. GOG has no achievement data at all. Manual games without a store do not count either.
- A game counts when a Steam item says so and no store has an achievement list for it. If any store has a list, the normal rules above apply.

Such a game has `platinum: true`, `achievement_percent: 100` and `no_achievements: true` on its card, a `no_achievements` entry in the trophy case, and counts in `totals.platinum`, the Platinum badge and its milestones, `perfect_count` of `GET /stats`, a met `"complete"` target (`progress` 100) and the web app's Platinum / 100% filter. It has no date, so it is in no `by_year` count, no year's platinum goal and not in the year in review, which is by date. Hidden games stay excluded as before.

### `GET /completion`

```json
{
  "trophy_case": [
    {"igdb_id": 113112, "game_name": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
     "store": "steam", "game_key": "1145360", "kind": "mastered",
     "earned_at": "2026-02-01T12:00:00+00:00", "total": 49, "rarest_rarity": 0.5}
  ],
  "totals": {"platinum": 3, "mastered": 1, "by_year": [{"year": 2025, "count": 1}, {"year": 2026, "count": 3}]},
  "almost_there": [
    {"igdb_id": 7346, "game_name": "Celeste", "cover_url": "//...", "store": "steam", "game_key": "504230",
     "earned": 30, "total": 32, "percent": 93, "remaining": 2,
     "next": [{"id": "ACH_X", "name": "Hidden achievement", "rarity": 3.1, "hidden": true}]}
  ],
  "quick_wins": [
    {"igdb_id": 1942, "game_name": "Short Game", "cover_url": "//...", "main_hours": 6.0, "played_hours": 4.5, "remaining_hours": 1.5}
  ],
  "maybe_finished": [
    {"card_id": 12, "igdb_id": 620, "game_name": "Portal 2", "cover_url": "//...", "main_hours": 8.5, "played_hours": 11.0}
  ],
  "targets": [
    {"igdb_id": 1942, "game_name": "Short Game", "cover_url": "//...", "target": "beat", "met": false, "progress": 75},
    {"igdb_id": 113112, "game_name": "Hades", "cover_url": "//...", "target": "complete", "met": true, "progress": 100}
  ],
  "gone_cold": [
    {"igdb_id": 1030, "game_name": "Limbo", "cover_url": "//...", "played_hours": 3.5,
     "last_played": "2026-09-01T10:00:00+00:00", "days_ago": 85}
  ],
  "pace": {"finished_last_12_months": 6, "per_month": 0.5, "backlog": 40, "months_to_clear": 80},
  "burndown": [
    {"month": "2025-12", "added": 3, "finished": 1, "backlog": 41},
    {"month": "2026-01", "added": 0, "finished": 2, "backlog": 39}
  ]
}
```

- `trophy_case` has one entry per platinum or mastered list (a game with two lists can appear twice), newest `earned_at` first, undated last. `kind` is `"platinum"` (platinum or complete) or `"mastered"`. A game that counts as platinumed without achievements is `"platinum"` with `"no_achievements": true`, `"earned_at": null` and `total` 0; undated entries are sorted by title after the dated ones, and every entry has the `no_achievements` boolean. `total` is the list's size and `rarest_rarity` its lowest rarity in percent (`null` when unknown); for PlayStation platinums it is the platinum trophy's own rarity. `totals` counts those entries by `kind` and by the year of `earned_at` (undated entries are not in `by_year`, ascending).
- `almost_there` (endless games included, achievements still count) lists board games that are not platinumed or mastered and have a list at 50% or more: one entry per game, for its best list, fewest `remaining` first, then highest `percent` (`earned * 100 / total`, rounded down). At most 20. `next` is up to 3 locked achievements, most common (highest `rarity`) first; a hidden one has `"name": "Hidden achievement"` as in `GET /games/{igdb_id}/achievements` without `reveal`.
- `quick_wins` lists backlog games (as `pace.backlog` defines them: no `finish_date`, not in Wishlist, Finished, Completed, Gave up or Not gonna bother, not `"endless"`) with a known main-story time to beat (`time_to_beat.normally`). `played_hours` is the playtime summed across stores, as on the cards; `remaining_hours` is `main_hours - played_hours`, so it can round to 0.0 for a game with minutes left. Games with `played_hours` at least `main_hours` are left out (see `maybe_finished`). Smallest `remaining_hours` first, at most 20. Hours have one decimal.
- `maybe_finished` lists backlog games (as above) with a known main-story time whose `played_hours` is at least `main_hours` (played equal to main counts), most played first, at most 10. Every backlog game with a known main-story time is in exactly one of `quick_wins` and `maybe_finished`, compared before rounding. Each row has the `card_id` to mark it finished by setting `finish_date` with `PATCH /cards/{card_id}`.
- `targets` lists every board game with a `target` of `"beat"` or `"complete"` (see "Targets"); `"endless"` games are left out, since they have no progress to track, unmet first, then by `progress` highest first (`null` last), then by name. `target` is `"beat"` or `"complete"` (endless games are not listed); `met` is a boolean; `progress` is an integer 0 to 100 or `null`. For `"beat"`, `met` is true when the card has a `finish_date`, and `progress` is the playtime (summed across stores) as a percent of the main-story time to beat (`time_to_beat.normally`), rounded down: at most `99` until met and at most `100` once met, `null` without a known time. For `"complete"`, `met` is true when the game is platinumed or mastered (see above) and `progress` is the best achievement list's percent (as `achievement_percent` on a card), `null` without any list. A met `"complete"` target can therefore show less than 100 (a PlayStation platinum with trophies left); clients treat `met` as full.
- `gone_cold` lists backlog games (as above) with at least 60 minutes played (summed across stores) whose last activity was 30 to 365 days ago, most played first, at most 10. Last activity is the newest sync that saw the game's playtime go up (the same data as `GET /activity`), or a store item's `last_played_at`, whichever is newer; a game with neither is not listed. `played_hours` has one decimal, `last_played` is a timestamp and `days_ago` is the whole number of days since it (30 to 365). Nothing is stored for it: it is worked out on each request.
- `pace`: `finished_last_12_months` counts finish dates in the last 365 days up to today (UTC); `per_month` is that count divided by 12, to one decimal; `backlog` is the number of games in the same backlog as `GET /stats`: no `finish_date`, not in a status named Wishlist, Finished, Completed, Gave up or Not gonna bother (matched case-insensitively), and not `"endless"`; `months_to_clear` is `backlog / per_month` rounded up, or `null` when `per_month` is `0`.
- `burndown` is always 12 entries, the last 12 calendar months (UTC) oldest first, the current month last, with zeros for quiet months. `month` is `"YYYY-MM"`. `added` counts board cards by their `created_at` month and `finished` counts them by their `finish_date` month. `backlog` is the number of board cards that existed at the end of that month and had no finish date by then (created in or before the month, and `finish_date` null or in a later month), counting only cards in the backlog as `pace.backlog` defines it, by the card's current status and `target`, except that a card in Finished or Completed with a `finish_date` counts in the months before that date. There is no status history: a card switched back from endless, or moved out of Wishlist, is counted again in every month it qualifies for, and a finished card without a date, or one in Gave up or Not gonna bother, counts in no month. `added` and `finished` still count endless cards. Comparing the first and last `backlog` says whether the backlog shrank. A card's `created_at` is when it was added to the board, so the first import (or sync) puts every game in one big `added` month; the `backlog` line still starts from the right place because older cards count in every month.

## Targets

A card can say what the player wants from the game: `"beat"` (finish its story), `"complete"` (platinum or 100% it) or `"endless"` (the game has no ending, like Dota 2, or Factorio played as a sandbox); `null` means no target. It is set with `PATCH /cards/{id}` (`{"target": "beat"}`; `null` clears it), is returned as `target` on cards (`GET /board`, `GET /games/{igdb_id}` `card`, `PATCH /cards/{id}`, `PATCH /cards/{id}/move`) and in the export, and `"beat"` and `"complete"` are tracked in `targets` of `GET /completion`. Removing a game keeps its target with its rating and notes, and adding the game again restores it.

**Endless games** are kept out of everything that means "unfinished backlog", judged by the card's current `target` only (nothing is remembered, so switching a game back from `"endless"` puts it back everywhere at once). Left out: `quick_wins`, `maybe_finished`, `gone_cold`, `targets`, `pace.backlog` and `months_to_clear`, the `backlog` line of `burndown`, and `backlog` of `GET /stats`. Still counted: `almost_there`, `trophy_case` and `totals`, goals, badges and milestones (achievements still count), `finished_last_12_months`, the `added` and `finished` of `burndown`, the library and every sort. "What to play next" leaves them out too. The web app shows a small infinity mark on the tile instead of the target icon.

## Goals

### `GET /goals`, `PUT /goals`

`PUT` takes `{"goal_finished_per_year": 12, "goal_platinums_per_year": null}`: each is `null` or an integer from 1 to 1000 (anything else is `422`). Both goals are replaced, so a missing field clears that goal. Both methods return:

```json
{
  "year": 2026,
  "finished": {"goal": 12, "done": 7, "expected_by_now": 11.0, "on_track": false},
  "platinums": {"goal": null, "done": 2, "expected_by_now": null, "on_track": null}
}
```

- Both methods take an optional `today=YYYY-MM-DD`, the client's local date, checked like in `GET /out-now`: it is clamped to within one day of the UTC date and a malformed value is a `422`. `year` is the year of that date, or of the UTC date without it. `done` is the count in that year: `finished` counts cards by `finish_date`; `platinums` counts platinumed games (see "Completion") whose first platinum or mastered date is in this year, once per game.
- `expected_by_now = round(goal * day_of_year / days_in_year, 1)` and `on_track` is `done >= floor(expected_by_now)`. Without a goal both are `null`.

## Badges

### `GET /badges`

Badges are computed on every request from the data; nothing is stored.

```json
{
  "badges": [
    {"id": "finisher", "name": "Finisher", "description": "Games finished", "tiers": [1, 10, 25, 50, 100],
     "value": 12, "tier": 2, "next": 25,
     "earned": [{"tier": 1, "threshold": 1, "earned_at": "2026-01-03T00:00:00+00:00"},
                {"tier": 2, "threshold": 10, "earned_at": "2026-03-20T00:00:00+00:00"}]}
  ],
  "milestones": [
    {"badge_id": "finisher", "name": "Finisher", "tier": 2, "threshold": 10, "earned_at": "2026-03-20T00:00:00+00:00"}
  ]
}
```

`tier` is the number of tiers reached (0 = none), `next` the next threshold or `null`, `earned` one entry per reached tier. `earned_at` is when the threshold was crossed: the date of the N-th event in date order, or `null` when that event has no date. Dates that are only days (finish dates) are given as midnight UTC. Badges, in this order:

| `id` | Counts | `tiers` |
| --- | --- | --- |
| `finisher` | games with a finish date | 1, 10, 25, 50, 100 |
| `platinum` | platinumed or mastered games (event date: the game's first such date) | 1, 5, 10, 25, 50 |
| `hunter` | achievements unlocked | 100, 500, 1000, 2500, 5000 |
| `rare` | unlocks with `rarity` under 5 | 1, 10, 25, 50, 100 |
| `ultra_rare` | unlocks with `rarity` under 1 | 1, 5, 10, 25 |
| `streak` | longest run of consecutive calendar months with a finished game; the tier date is the first day of the month the run reached the threshold | 3, 6, 12 |
| `two_stores` | stores (Steam, PlayStation) with a platinum or mastered game, so `value` is 0 to 2; the date is when the second store got its first | 2 |
| `collector` | games on the board (event date: the card's `created_at`) | 50, 100, 250, 500, 1000 |

`milestones` lists every earned tier across all badges, newest first, at most 30, undated ones last; each entry is `{badge_id, name, tier, threshold, earned_at}`.

## Steam wishlist

A Steam sync (after the owned games, unless the account switched `import_wishlist` off) reads `IWishlistService/GetWishlist/v1` for the account's SteamID, matches the apps to IGDB by Steam app id, and adds matched games that have no card yet to the status named "Wishlist" (case-insensitive). Existing cards are never moved or removed by this import. Its figures are in the run's `summary`, present only when the whole wishlist step finished (a failure part-way leaves them out, with the skip below):

```json
{"wishlist_items": 12, "wishlist_matched": 10, "wishlist_unmatched": 2, "wishlist_in_library": 3, "wishlist_added": 7}
```

`wishlist_items` is the wishlist size (apps the account already owns on Steam are left out), `wishlist_in_library` the matched games that already had a card, `wishlist_added` the cards created. A failure, or a missing Wishlist status, adds `{"source": "wishlist", "error": "..."}` to `skipped_sources`; the sync still completes.

## Wishlist prices

Every card has `target_price_cents` (the person's own, or `null`) and `price`, which is `null` unless the card is in the Wishlist status and a Steam price for the server's `STORE_COUNTRY` is known:

```json
{"final": "$6.24", "original": "$24.99", "discount_pct": 75, "ends_at": "2027-01-04T18:00:00+00:00",
 "on_sale": true, "lowest_seen": false, "url": "https://store.steampowered.com/app/1145360/"}
```

`original` and `ends_at` are `null` without a discount (`discount_pct` is then 0); a discount whose end has passed, or that Steam says not to show, is not shown. `price` is `null` when Steam has not confirmed it for 2 days. `on_sale` is true for a discount, or for a price at or below the target price; a price above the target is never on sale. `lowest_seen` is true when the price is discounted now and is the lowest seen since tracking began at least 30 days ago. `GET /on-sale` answers `{"cards": [...]}` in the shape of a card in `GET /board`: visible Wishlist games that are on sale, at most 10: games at or below their target price first, then the biggest discount.

Prices are read by `POST /internal/refresh-upcoming`, after Upcoming, from `IStoreBrowseService/GetItems` (no key), 50 games per request, until 240 seconds after the job began. Games with a known Steam app ID are priced first. Then IGDB is asked for the app IDs of all Wishlist games, until its first error; an ID from a Steam wishlist is used only when IGDB has none. IGDB answers are cached for up to 7 days (`IGDB_CACHE_TTL_HOURS`) while the Wishlist does not change, so a corrected Steam app ID can take that long. An ID that IGDB (or the wishlist) no longer lists loses its price. Of several IDs, the first that answers with a price for a game (not DLC, a demo or a soundtrack) is kept. A failed or unusable answer keeps the stored price, which is shown for at most 2 days. A failure of one part does not stop the other; the answer has `prices` (`{"games", "updated", "failed_batches"}`, or `null` when the price part failed).

## Upcoming releases

### `GET /upcoming?today=YYYY-MM-DD&platforms=pc,ps5`

Anticipated main games from IGDB that came out in the last 14 days or are still to come (up to the end of the year after next), plus highly anticipated games without a date, plus games in your library (not hidden) with a date in that time, whatever IGDB thinks of them. Games you hid or removed are left out. Needs IGDB (`503` with the setup message when it is not set up, `502` when IGDB cannot be reached). Rate limited like the IGDB search.

```json
{
  "today": "2026-12-15", "from": "2026-12-01", "count": 3,
  "groups": [
    {"key": "out-now", "label": "Out now", "games": [
      {"igdb_id": 113112, "title": "Hades II", "cover_url": "https://images.igdb.com/.../t_thumb/x.jpg",
       "release_date": "2026-12-10", "date_precision": "day", "date_label": "Dec 10, 2026", "released": true,
       "platforms": ["PC", "Switch"],
       "library": {"card_id": 12, "column_id": 3, "status": "Wishlist"}}]},
    {"key": "next-3-months", "label": "Next 3 months", "games": ["..."]},
    {"key": "tba", "label": "TBA", "games": [
      {"igdb_id": 9, "title": "Someday", "cover_url": null, "release_date": null, "date_precision": "tba",
       "date_label": "TBA", "released": false, "platforms": ["PS5"], "library": null}]}
  ],
  "platforms": {
    "available": [{"key": "pc", "label": "PC"}, {"key": "ps5", "label": "PS5"}, "..."],
    "selected": ["pc", "ps5", "ps4"], "from_stores": true
  }
}
```

- Groups are fixed and only listed when they have games, in this order: `out-now` ("Out now": released in the last 14 days), `this-month`, `next-3-months`, `later-this-year`, `next-year-and-later`, `tba`. Games sort by `release_date`, then by IGDB hype (most anticipated first), then title; `tba` sorts by hype.
- `today` (optional) is the client's local date, so the groups follow the user's calendar instead of UTC. It is clamped to within one day of the UTC date, and a malformed value is a 422; without it the UTC date is used. `today` and `from` in the response are the dates used.
- `platforms` (optional) is a comma-separated list of keys: `pc`, `ps5`, `ps4`, `xbox-series`, `xbox-one`, `switch`, `switch-2` (anything else is a 422). Without it the platforms come from the connected stores that have items in the library (Steam and GOG: PC; PlayStation: PS5, PS4; Xbox: Xbox Series X|S, Xbox One; Nintendo: Switch, Switch 2), or all of them when there is none. `platforms.selected` is what was used, `from_stores` is true when it came from the stores, and `available` lists the keys to offer in a filter.
- `release_date` is the earliest date on the selected platforms; a game with no date there (or only IGDB's "to be determined") is `tba` with `release_date: null`. `date_precision` is `"day"`, `"month"`, `"quarter"`, `"year"` or `"tba"`; for month, quarter and year `release_date` is the date IGDB stores (the end of the period), so show `date_label` ("Dec 10, 2026", "Apr 2027", "Q2 2027", "2027", "TBA"). `released` is true only for a day precision date that is `<= today`. `platforms` are short labels of the selected platforms the game is on.
- A month, quarter or year is grouped by its period: a year is `later-this-year` in that year and `next-year-and-later` before it; a month or quarter by the first day it can still fall on (today or later), so a quarter that has started is `this-month`. It never counts as `out-now`. Once the period is over and no exact date exists, the game is `tba` with `release_date: null` (IGDB still has no real date); another entry on the chosen platforms with an exact date wins over an ended period.
- `library` is null, or the game's card: `card_id`, `column_id` and the status name. Add a game with `POST /games {"igdb_id"}` (it lands on the Wishlist; the answer's `column` names the status); `GET /games/{igdb_id}` works for every listed game, because games that were not stored yet, or stored more than a day ago, are saved from the answer.
- IGDB is asked three things for all seven platforms together, so every user and every platform choice shares the answers, which are cached for 6 hours in `igdb_query_cache`: (1) `POST /release_dates` pages (500 rows, up to 4 pages, `sort date asc`) with `where date >= <week start, 15 days back> & date < <end of the year after next> & platform = (6,48,49,130,167,169,508) & date_format != 7 & game.hypes >= 10 & game.game_type = (0,8,9)` asking only for `game,date,date_format,platform` (the game ids; the games are then read in batches of 200 through the same cached by-id path as other game lookups, and a warning is logged when the 4 pages are all full and later games are cut off); (2) the same with `date` in the year before that and `date_format = (1,2,3,4,5,6)`, so a month, quarter or year that ended can show as TBA; (3) `POST /games` for games with 25 hypes or more, a cover and no `first_release_date`. The start date is rounded down to the week, so the query text (and the cache row) is the same for days. The server also drops games without a cover, cancelled and rumored games (`game_status` 6 and 7; a game without a status stays), and applies the hype and type bars again. Library games come from the local catalog and are not subject to these bars; one is listed when its earliest release on the chosen platforms is not past, so a new port of an older game shows when the chosen platforms have no earlier release.
- `GET /upcoming` serves a cached IGDB answer even when it is older than 6 hours (stale while revalidate), so a request waits on IGDB only when nothing is cached for the current window. The answers are kept fresh by the scheduled refresh below. Expired cache rows are still deleted after `IGDB_CACHE_TTL_HOURS` (7 days).

### `POST /internal/refresh-upcoming`

Called every 6 hours by Vercel Schedules (`vercel.json`, `17 */6 * * *`, UTC, up to 15 minutes late on Hobby). It is not a user route: no session is needed, it needs `Authorization: Bearer <CRON_SECRET>` instead (constant-time compare). `503` when `CRON_SECRET` is not set or IGDB is not set up, `401` for a missing or wrong secret, `502` when IGDB fails (the old cache stays; prices are still checked, see "Wishlist prices"). It asks IGDB again for the three Upcoming queries of today's window, and of tomorrow's window when that differs (the window moves on a Tuesday and on 31 December), reads the games in the same batches, and saves the games in the catalog. The queries are the same for every user, so there is nothing per user to track. It then asks IGDB again for games that are on anyone's board, are in alpha, beta or Early Access (`game_status` 2, 3 or 4), have no release date, one from 15 days ago onward, or a month, quarter or year date from the last 365 days, and were last read more than a day ago (oldest first, at most 600, in batches of 200), so a new or changed date reaches the library. Work is bounded by the query caps above (at most 8 release-date pages, one undated query, the game batches and 3 library batches). It answers `{"windows": 1, "games": 120, "library_games": 40, "seconds": 14.2}` and logs the same.

## Moving several cards

### `POST /cards/move`

```json
{"card_ids": [12, 7, 31], "target_column_id": 3}
```

Appends the cards to the end of the target status in the order given (so `[12, 7, 31]` ends as 12, 7, 31), whatever statuses they came from; a card already in the target moves behind the others like the rest. The positions in the target and in every status the cards left are renumbered. It is all or nothing: if any card or the target is missing or belongs to another account the answer is `404` and nothing moves. `card_ids` has 1 to 500 distinct ids (`422` when empty or too long, `400` when an id repeats).

```json
{"ok": true, "column_id": 3,
 "previous": [{"card_id": 12, "column_id": 1, "position": 2048}, "... in the order given"],
 "finish_date_set": [12],
 "cards": ["... the moved cards in the order given, in the same shape as the cards in GET /board, with their new positions"]}
```

`previous` is each card's status, position and `before_card_id` before the move (the id of the card that followed it in that status, whether or not that card moved too, or `null` if it was last), for an Undo. `finish_date_set` lists the ids of the cards whose empty `finish_date` this move set (a move into Finished or Completed); an Undo clears those dates with one `POST /cards/clear-finish-date` per 500 ids. A request holds at most 500 cards; a client with more sends several requests and undoes the last one first. There is no bulk undo call: put the cards back with `PATCH /cards/{id}/move` (`target_column_id` the old `column_id`, `before_card_id` the old one, `stamp_finish: false`). Do it for each original status, from the highest old `position` to the lowest, not in request order: a card that followed another is then already back when the other is put before it. If a `before_card_id` card is no longer in that status (it was deleted or moved by someone else in the meantime), send `null` instead, which puts the card at the end. The web app does this.

## Removing games

### `DELETE /cards/{id}`

Removes the card from the library and renumbers the positions of its status. `204` with no body; `404` for an unknown card or another account's card.

### `POST /cards/delete`

```json
{"card_ids": [12, 7, 31]}
```

Removes several cards at once. `204`, all or nothing: if any card is missing or belongs to another account the answer is `404` and nothing is removed. `card_ids` has 1 to 500 distinct ids (`422` when empty or too long, `400` when an id repeats).

What removal means:

- The game is recorded as **dismissed** for the library, with the card's rating, notes, finish date and the date it was first added. Store syncs (Steam, PlayStation, GOG), the Steam wishlist import and re-matching never create a card for a dismissed game. Their store items stay, so playtime, trophies and achievements are kept and re-adding the game restores them, but a removed game is **hidden everywhere games are listed or counted**: the board, stats (including the `achievements` block), export, year in review (top played, perfect games, rarest unlock, unlock counts, playtime totals, the list of years), upcoming releases, `GET /achievements/recent` and `GET /activity` (its `games` list and its `total_minutes` / `by_day`; playtime of store items that match no game still counts). `GET /games/{igdb_id}`, `GET /games/{igdb_id}/achievements` and `GET /games/{igdb_id}/activity` still work for it (`"card": null`).
- Adding the game again on purpose clears the dismissal: `POST /games`, a CSV import, or matching a store item to it by hand (`.../match`). The new card gets the rating, notes, finish date and added date it had when it was removed.
- There is no undo call. To undo, `POST /games` with the old `igdb_id`, the old `column_id` and `"restore": true`, then `PATCH /cards/{id}/move` with the new card id and `before_card_id` as for a bulk move. The web app does this.

## Hiding games

A card can be hidden: it keeps its status and position (unhiding puts it back exactly where it was) but leaves every list, count and statistic. Hiding is not removing: nothing is forgotten, and store syncs keep updating the game's store items.

### Play together

Everyone on the server counts as a friend. `GET /people` returns `{"people": [{"id", "name", "avatar_url", "me"}]}`: every library on the server (the id is the profile id), the caller first with `me: true`, then by name.

`GET /together?people=1,2,3&multiplayer=1` returns `{"people": [ids used], "games": [...], "total"}`. `people` is a comma-separated list of ids from `/people` (unknown ids are ignored; none left means the caller alone, at most 20). `multiplayer=1` keeps only games known to be multiplayer. `games` has at most 100 entries; `total` counts them before the cap. Each game:

```json
{"igdb_id": 1, "title": "...", "cover_url": "...", "platforms": ["Steam"], "modes": ["Single player", "Co-op"],
 "multiplayer": true, "score": 135, "all_finished": false, "reason": "All 2 own it · Co-op",
 "people": [{"id": 7, "status": "owned", "playtime_minutes": 90, "finished": false}]}
```

Only visible cards count (hidden and removed games are left out, and so are cards in Gave up or Not gonna bother). A person **owns** a game when a store holds it or its card is not in the status named Wishlist; otherwise they **wishlisted** it. `finished` is a finish date, or the status Finished or Completed. `platforms` are the stores that hold the game for the selected people. `playtime_minutes` is the most any store of that person reports. `modes` and `multiplayer` come from the `game_modes` of the stored IGDB record (single player, multiplayer, co-op, split screen, MMO, battle royale); both are `null` when IGDB sent none. The request makes no IGDB calls.

Ranking, highest score first: 100 when everyone selected owns it, plus 10 per owner, plus 3 per person who only wishlisted it, plus 15 when it is multiplayer (two or more people selected). Games that every selected person has and finished come last. Ties sort by title. `reason` explains it, for example `All 3 own it · Co-op` or `2 of 3 own · Sam wishlisted`. With one person the list is that library (owned first, unfinished first).

### Up Next

`GET /up-next` returns `{"cards": [...]}`: the pinned games in order, each in the same shape as a card in `GET /board` (with `up_next_position`, 1-based). Hidden cards are never listed.

`PUT /up-next` replaces the queue:

```json
{"card_ids": [31, 12]}
```

The order sent is the new order; cards left out are unpinned. Answers like `GET /up-next`. At most 5 ids (`400` otherwise, also when an id repeats); an unknown, hidden or other account's card is `404` and nothing changes. Removing a game from the library drops it from the queue.

### Out now

`GET /out-now` returns `{"cards": [...]}`: the visible cards in the Wishlist status whose game came out on an exact day from 14 days ago up to `today` (the client's local date, kept within a day of UTC like `GET /upcoming`), newest first, in the shape of a card in `GET /board`. The date is the earliest exact-day release in the game's stored IGDB record (any platform); a game dated only by month, quarter or year never appears. It reads the stored catalog and makes no IGDB call. Add a game to the Wishlist from Upcoming (`POST /games`) and it shows here once it is out.

### What to play next

`GET /play-next?today=YYYY-MM-DD&max_hours=10&store=steam&round=0` returns up to 6 games from your library, each picked by a different method. All parameters are optional. `today` is the client's local date (kept within a day of UTC). `max_hours` (1 to 100) keeps games with at most that many hours left; games with an unknown time to beat drop out. `store` is `steam`, `psn`, `gog`, `nintendo` or `xbox` (`422` otherwise). `round` (0 to 50) gives another set.

```json
{"round": 0, "has_more": true,
 "stores": [{"key": "steam", "name": "Steam"}],
 "playing_status": {"id": 3, "name": "Playing"},
 "skip_status": {"id": 8, "name": "Not gonna bother"},
 "options": [
   {"method": "resume", "label": "Pick it back up",
    "reason": "You played 12 h of about 26 h. Last played 3 months ago.",
    "details": "Owned · Steam, GOG · About 14 h left",
    "card_id": 412, "igdb_id": 14593, "name": "Hollow Knight", "cover_url": "https://images.igdb.com/...",
    "status": "Owned", "stores": ["Steam", "GOG"], "hours_played": 12.0, "hours_to_beat": 26.0,
    "early_access": false}
 ]}
```

| `method` | `label` | Reason to play |
| --- | --- | --- |
| `resume` | Pick it back up | You started it and stopped. |
| `taste` | Your kind of game | It is like games you finished, rated high or played a lot. |
| `series` | Next in the series | You played the part before it. |
| `almost_done` | Almost done | At most 10 hours (played in the last 90 days) or 10 achievements are left. |
| `short` | Short one | You can beat it in 8 h or less. |
| `change` | Change of pace | It is not the genre you played in the last 30 days. |
| `gem` | Highly rated | IGDB rates it 80 or more, and you did not start it. |
| `wild` | Wild card | Chance. |

- `stores` lists the stores that hold a game of yours outside the Wishlist; the filters do not change it. `playing_status` is the first status that means "playing", `skip_status` the status named Not gonna bother; each is `null` when you have none.
- `hours_played` and `hours_to_beat` are `null` when unknown. `reason` and `details` are ready to show; `details` leaves out the time when the reason says it.
- Left out: the Wishlist, Playing, Up Next, games played in the last 14 days (Home shows these), Gave up, Not gonna bother, endless games, platinumed or mastered games, games rated 1 or 2, games set aside, games not out yet, offline or cancelled games, and multiplayer-only games. Finished games can only be "Almost done".
- A game you finished, rated or played 60% of is never offered as new. An unrated game at 60% or more that you last played over 90 days ago (or at an unknown time) counts as done: it is not "Pick it back up" and not "Almost done" by time.
- "You have not started it" is said only when every store of the game reports playtime. "Change of pace" counts only games you played in the last 30 days.
- A series is offered in release order. Bundles, remasters and ports are not parts of that order, and a part that can never be suggested (multiplayer only, endless, poorly rated) does not hold back the next one. A port, remaster or bundle of a game you already started or know is not offered as new; a remake is. A game that takes under 1 hour is not offered as new.
- The same library gives the same answer all day. Games that score about the same take turns from day to day. Home shows the first three games of round 0. Their order prefers a game that was not among the three the day before, and a game that was there on 3 of the last 6 days goes back. Else the wild card is last. The earlier days are worked out again from today's library, so a small library, or a change to the library, can still repeat a game. Nothing is stored. No game appears twice in the rounds of one day. `has_more` says whether the next round has something new.
- `PUT /play-next/{card_id}/snooze?today=` leaves a game out for 30 days and answers `{"card_id", "snoozed_until"}`. `DELETE` on the same path undoes it (`204`). Another account's card is `404`.
- Early Access comes from the stored IGDB record. The scheduled refresh (see `POST /internal/refresh-upcoming`) reads such games again; without that schedule, as on a self-hosted server, the stored value does not change by itself.

### `PATCH /cards/{id}`

`{"hidden": true}` hides the game and `{"hidden": false}` brings it back; the answer has `"hidden"` like the other card fields. `null` is `422`.

### `POST /cards/hidden`

```json
{"card_ids": [12, 7, 31], "hidden": true}
```

Hides (or, with `false`, unhides) several cards. `200` with `{"ok": true, "hidden": true, "card_ids": [12, 7, 31]}`, all or nothing: a missing card or another account's card is `404` and nothing changes. `card_ids` has 1 to 500 distinct ids (`422` when empty or too long, `400` when an id repeats).

What hidden means:

- `GET /board` returns hidden cards only in its top-level `hidden` array (each with `column_id`), never in a column's `cards`, so everything built from the columns leaves them out.
- Left out everywhere else games are listed or counted: `GET /stats` (counts, playtime, store counts, ratings, backlog, top played and the `achievements` block), `GET /completion` (trophy case, almost there, quick wins, maybe finished, targets, gone cold, pace, burndown), `GET /goals`, `GET /badges` and its milestones, `GET /achievements/recent`, `GET /upcoming`, `GET /activity` (its `games`, `total_minutes` and `by_day`), `GET /review/{year}` and its list of years.
- Still available for a hidden game: `GET /games/{igdb_id}` (its `card` has `"hidden": true`), `GET /games/{igdb_id}/achievements` and `GET /games/{igdb_id}/activity`, and the export (`hidden` field and CSV column).
- Store syncs (Steam, PlayStation, GOG) and the Steam wishlist never unhide a card, never move it (a hidden card in Wishlist is not promoted to Owned when a store reports the game as owned) and never create a second card for the game, since a library has one card per game. Moving a hidden card yourself, or editing its rating, notes and target, works as usual.
- Removing a hidden game from the library forgets the hidden flag like its status; adding it again makes a normal visible card.
