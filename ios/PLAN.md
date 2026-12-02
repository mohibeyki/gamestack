# Gamestack iOS: plan to match the web app

The web app (`frontend/`) and the API (`backend/`) moved on. This file lists what the iOS app lacks or does wrong, in phases with acceptance points. Direction: native SwiftUI, Apple Human Interface Guidelines (native navigation, SF Symbols, system materials, Dynamic Type, dark mode, accessibility), and the same sections, words and card visuals as the web app, so a web user is not lost.

## Audit: what the web has and iOS lacked

| Area | Web today | iOS before phase 1 |
| --- | --- | --- |
| Auth | Accounts (Discord, Steam), session cookie, `auth=none` for loopback dev, `GET /api/auth/providers`, `/me` | Profile picker, `X-Gamestack-Profile` header, `/api/v1/profiles` (gone) |
| Account page | Name, linked sign-in methods, PSN / GOG / Nintendo connections, sign out, delete account | None |
| Navigation | Home, Library, Upcoming, Stats, Achievements, Progress, Sync, Account | Library (with statuses), Progress, Stats, Upcoming, Achievements, Sync, Settings. No Home. |
| Home | "Now playing": Playing status plus games played in the last 14 days; own "Endless" section | None |
| Library | Hidden tab, Hide and Unhide, status list | No hidden games (hidden cards are not in any column, so they are silently absent) |
| Card visuals | Wishlist fold, progress ring around the cover (achievement percent), platinum tint, endless tint, target badge (beat, 100%, infinity), PS Plus badge | Platinum badge, trophy percent text, target badge for beat and complete only |
| Endless target | `target = "endless"` | Not selectable, not shown |
| Achievements | Steam and PSN lists; PSN trophy groups (base game, DLC); no-achievement platinum rule ("No achievements: counts as platinum") | Lists without groups; no label for the rule (the server already sets `platinum` and `no_achievements`) |
| Sync page | One card per store (Steam, PSN, GOG, Nintendo; Xbox when its sync exists) with connect, reconnect, disconnect, status and progress; server setup messages (IGDB, Steam key) kept apart | Plain list rows, no connect flow, IGDB row from the old `igdb` key, no Nintendo |
| Sync status | Per-run `progress` (stage, done, total), `syncing` stores in the board | `syncing` only |
| API drift | `integrations` has `service`, `nintendo`, `steam.linked` and no `igdb`; board has `hidden`; cards have `no_achievements`; stats have Nintendo minutes and count; runs have `progress`; achievement lists have `groups` | Models did not know them |
| UI test backend | `auth=none`, one library, no profile names | `ios/Tools/uitest_backend.py` seeded two named profiles |

## Phase 1: build on the current API (done)

Acceptance: the app builds for the iOS simulator; unit tests pass; the app runs against a `GAMESTACK_AUTH=none` server with no profile step.

- Profile picker, `Profile` models, `profiles` calls and the `X-Gamestack-Profile` header removed. The board cache is keyed by server and user.
- Session: `SessionTokenStore` (Keychain) holds one bearer token per server. `AppModel.authState` is `checking`, `ready(user?)`, `signedOut(providers)` or `failed`. `GET /api/auth/providers` decides whether a sign-in is needed; `GET /api/auth/me` returns the user. A 401 clears the token and shows the sign-in screen. Cookies are off in the app's URLSession.
- Sign-in: `SignInView` offers every provider the server lists (Discord, Steam, and Xbox when the server adds it) and runs `ASWebAuthenticationSession` (SwiftUI `webAuthenticationSession`) on `GET /api/auth/{provider}/login?native=1`. The flow ends at `gamestack://auth?code=...` and the app trades the code for a token (`POST /api/auth/native/exchange`). This needs the backend changes below. Until they ship, only `auth=none` servers work end to end; the client side is covered by unit tests with a stubbed server.
- Account screen (sidebar "Account"): user, linked sign-in methods, PSN / GOG / Nintendo connections with a reconnect warning, sign out.
- Models fixed against live responses (fixtures `live_*.json`, captured from the throwaway backend): `IntegrationStatuses` (`service`, `nintendo`, `steam.linked`), `Board.hidden`, `Card.hidden` and `noAchievements`, `SyncRun.progress`, achievement `groups` and `noAchievements`, Nintendo in stats and in unmatched titles.
- Sync screen: IGDB row replaced by a "Server setup" section from `service`; Nintendo row added.
- Endless target: picker option, label, and an infinity mark on the cover.
- `uitest_backend.py` seeds one library for `GAMESTACK_AUTH=none`, with a fake Steam key and Steam's URL pointed at a dead port, so nothing leaves the machine.

## Phase 2: sections and navigation like the web

Acceptance: a web user finds Home, Library, Upcoming, Stats, Achievements, Progress, Sync and Account in that order, with the same names.

- Home ("Now playing"): Playing status plus non-wishlist games played in the last 14 days, newest first, "Pinned" mark for Playing; "Endless" section for `target = endless`; PlayStation reconnect notice (dismissible).
- iPhone: `TabView` with the `sidebarAdaptable` style (tab bar on iPhone, sidebar on iPad and Mac). Library keeps its status list as a second level.
- Hidden games: a "Hidden" entry in Library from `Board.hidden`; Hide and Unhide in the tile menu, game detail and selection bar (`POST /api/v1/cards/hidden` with `card_ids` and `hidden`).
- Settings keeps server address, statuses, cache. Account carries everything about the person.

## Phase 3: card and achievement visuals

Acceptance: a cover looks like the web tile in light and dark mode, and VoiceOver reads each mark.

- Wishlist fold (corner bookmark) for the Wishlist status.
- Progress ring: rounded-rectangle stroke around the cover for `achievementPercent`.
- Platinum tint on the tile (`platinum`), endless tint (`target = endless`), PS Plus badge.
- No-achievement platinum rule: when `noAchievements` is true show "No achievements: counts as platinum" in the badge label, the game detail and the Achievements screen.
- PlayStation trophy groups (base game, DLC) with grade pips in the game's trophy list.

## Phase 4: Sync page and connections

Acceptance: from the phone a user can connect, sync and disconnect each store without the web app.

- One card per store (Steam, PlayStation, GOG, Nintendo; Xbox once the backend has it) with the provider icon, account name, last run, live progress (`progress.stage`, `done`, `total`), "Sync now", and reconnect warnings.
- Connect flows: PlayStation NPSSO, GOG code (`login_url` in `ASWebAuthenticationSession`), Nintendo link (`GET /integrations/nintendo/login`, then paste or capture the link), Steam ID when `linked` is false. Disconnect for PSN, GOG, Nintendo.
- Server setup messages (IGDB, Steam key) in their own section, as on the web.
- Account: link and unlink Discord and Steam, rename, delete account (needs the link ticket below).
- Unmatched titles: add Xbox and Nintendo candidates where the API has them.

## Phase 5: polish and tests

- HIG pass: Dynamic Type at the largest sizes, dark mode, VoiceOver labels, iPad and Mac layouts, haptics where useful.
- UI tests: sign-in screen against a stub, Home, Hidden, Sync cards. Screenshot tests refreshed.
- README rewritten for accounts instead of profiles (partly done in phase 1).

## Backend changes needed

Another agent is changing the backend, so none of this was done here. Why it is needed: the session cookie (`gamestack_session`, HttpOnly) is set on the response that ends the browser sign-in and redirects to `/`. `ASWebAuthenticationSession` shares cookies with Safari, not with the app's `URLSession`, and the app cannot read an HttpOnly cookie. The flow also ends on a web page the session cannot detect. So the server must end a native sign-in on a custom-scheme URL with a one-time code, and accept the session as a bearer token.

1. **Native flag on login.** `GET /api/auth/{provider}/login` takes `native: bool = False`. Store it on `Pending` (new field `native`) and also set a short-lived `gamestack_native=1` cookie on `/api/auth` next to the OAuth cookie, so a failure that has no `Pending` (state mismatch) can still tell it is native.
2. **Redirect to the app.** In `_complete` (sign-in branch) and `_failure`, when native:
   - success: do not set the session cookie. Create the session with `create_session(db, user)` is replaced by a one-time code: `code = secrets.token_urlsafe(32)`, kept in an in-memory dict like `_pending` (`code -> (user_id, expires)`, 60 s, single use). Redirect `302` to `gamestack://auth?code=<code>`.
   - failure: redirect `302` to `gamestack://auth?error=<code>` with the same error codes as today (`denied`, `state_mismatch`, `invite_required`, `invite_invalid`, `discord_error`, `steam_error`, ...). The app already maps them to messages.
   - Clear the flow cookies as today.
3. **Exchange endpoint.** `POST /api/auth/native/exchange` with `{"code": "..."}`: pop the code, `create_session(db, user)`, answer `{"token": "<raw token>"}`; 400 or 401 for an unknown or expired code. Use `ratelimit.AUTH`. No CSRF concern (no cookie, no `Origin`).
4. **Bearer sessions.** In `authenticate()` and `logout()` read the token from the cookie, else from `Authorization: Bearer <token>`. One helper, `_request_token(request)`. The token is the same value `create_session` returns, so hashing, sliding expiry and the 401 `X-Gamestack-Auth: required` header stay as they are. The `Set-Cookie` refresh on touch must be skipped for bearer requests.
5. **Link flow (phase 4).** `link=true` needs the cookie, which the web sign-in sheet does not have. Add `POST /api/auth/link/start` (bearer) that returns a one-time `ticket` (same in-memory table, binds `link_user_id`), and let `login?link=true&native=1&ticket=...` use it instead of `authenticate()`.
6. **Operations.** Safari must keep the flow cookie: with an `http://` LAN origin the `Secure` flow cookie is dropped, so either use an `https` `GAMESTACK_PUBLIC_ORIGIN` or set `GAMESTACK_COOKIE_SECURE=false` for LAN use. `GAMESTACK_PUBLIC_ORIGIN` and the allowed hosts must name the address the phone uses.
7. **Xbox.** The web `sync.tsx` says Xbox joins the stores when its sync exists. When the backend adds an `xbox` provider or store, the app needs no change for sign-in (it renders `providers` from the server) but needs its label and icon in `ProviderStyle` and the store list.

## Open questions

- Should the `gamestack://` scheme be replaced by a universal link (`https` callback, iOS 17.4+)? It needs an `apple-app-site-association` file served by the server and an Associated Domains entitlement, which a self-hosted server on a LAN cannot count on. The custom scheme is the default here.
- Token lifetime: the session slides for 30 days on use. Should the app keep a long-lived device token instead? Kept simple for now (same session).
- Where does the status list live on iPhone once Home exists (a second tab, or inside Library)? Phase 2 proposes inside Library.
- Home for a server with `auth=none`: the same, with no Account details (the Account screen says there is no sign-in).
- Xbox: sign-in and store do not exist in the backend yet; nothing was built for it beyond reading the provider list.
- The old `-profileId` launch argument is gone; UI tests against an `accounts` server would need `-debugSessionToken` (Debug builds), which phase 5 can use with a token minted by the test backend.
