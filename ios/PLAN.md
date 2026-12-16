# Gamestack iOS: plan to match the web app

> **Backend contract change (native link).** The link callback no longer links. `GET /api/auth/{provider}/login?link=1&native=1&ticket=T` now ends at `gamestack://auth?link_code=<code>` (not `?linked=`). The app must then call `POST /api/auth/link/finish` with body `{"code": "<link_code>"}` and its own bearer token. Answers: `200 {"linked": "<provider>"}`; `400 {"detail": "link_code_invalid"}`; `401` no session; `403 {"detail": "wrong_user"}`; `409 {"detail": "already_linked"}` or `"provider_linked"`. The code lives 60 seconds and works once. Native sign-in pages now always show a provider prompt (Discord consent, Microsoft account picker).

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

## Phase 2: sections and navigation like the web (done)

Acceptance: a web user finds Home, Library, Upcoming, Stats, Achievements, Progress, Sync and Account in that order, with the same names.

- `TabView` with `.sidebarAdaptable` (`MainView`): tab bar on iPhone (the rest under More), sidebar or top bar on iPad and Mac. Tabs: Home, Library, Upcoming, Stats, Achievements, Progress, Sync, Account, then Settings (app only). `AppTab` and `Destination` (`AppModel.swift`) hold the selection; `WindowState.tab` maps between them. Only the open tab is built, so a pushed game does not linger.
- Home ("Now playing", `HomeView`, rules in `HomeLogic` like `nowPlaying` and `splitEndless` in `cards.ts`): Playing status plus non-wishlist games played in the last 14 days, newest first, "Pinned" mark, "Played 2 days ago" line, an "Endless" section, empty state with "Browse your library", dismissible PlayStation notice (`ReconnectNotices`, the dismissal lasts until the next launch; Reconnect opens Account).
- Library: a `NavigationSplitView` inside the Library tab. The status list (`StatusListView`: All games, each status, Hidden) is the second level: beside the grid on iPad, behind the back button on iPhone. The Library opens on the grid. Drag onto a status still works on iPad.
- Hidden games: "Hidden" entry (with a count) while `Board.hidden` has cards; Hidden games grid; Hide and Unhide in the tile menu, the game detail (with the "Hidden: left out of your lists, stats and Home." note) and the selection bar. One card uses `PATCH /cards/{id}`, several use `POST /cards/hidden` (500 per request); a toast offers Undo. A hidden card keeps its status; moving it reloads the board instead of putting it in a column.
- Pick for me leaves out endless games and no-achievement games count as completed, as on the web.
- Xbox (sign-in provider and store): sign-in already lists what the server offers; Xbox is in the Sync rows (with the expired warning and the server setup message), the Library filters (Nintendo too), `storeLabel`, Stats (games and playtime per store, Nintendo and Xbox once non-zero), unmatched titles (`/sync/xbox/unmatched`), achievement lists ("Xbox achievements"), unlock rows, the syncing banner, and Account (sign-in method row shows "Expired" when the Xbox sign-in needs renewing).
- Settings keeps server address, statuses, cache. Account carries everything about the person.

## Phase 3: card and achievement visuals (done)

Acceptance: a cover looks like the web tile in light and dark mode, and VoiceOver reads each mark.

- `CardVisuals.swift`: wishlist fold (gold corner with a bookmark, clipped to the cover; hidden in select mode, where the checkmark takes the corner), progress ring (`CoverRing`, from bottom centre clockwise, for `achievementPercent`, silver when platinum), platinum and endless tint (saturation and a soft-light wash), icon-only platinum badge whose label is "Platinum or 100% complete" or "No achievements: counts as platinum", PS Plus badge, target badge (teal infinity for endless).
- Tile meta shows `achievementPercent` (else "Store + year"), as the web does. VoiceOver reads name, status, hours, achievements percent, the platinum label, wishlist, PS Plus, pinned, hidden, target and rating.
- Game detail: "This game has no achievements; it counts as platinumed." when the server says `no_achievements` and there is no list.
- PlayStation trophy groups: a list with more than one group shows each group (base game, DLC) with its name, a "Complete" badge, earned / total and a progress bar. The grade counts per trophy type (platinum, gold, silver, bronze) stay in the list header.

## Phase 4: Sync page and connections (done)

Acceptance: from the phone a user can connect, sync and disconnect each store without the web app.

- One card per store (Steam, PlayStation, GOG, Nintendo; Xbox once the backend has it) with the provider icon, account name, last run, live progress (`progress.stage`, `done`, `total`), "Sync now", and reconnect warnings.
- Connect flows: PlayStation NPSSO, GOG code (`login_url` in `ASWebAuthenticationSession`), Nintendo link (`GET /integrations/nintendo/login`, then paste or capture the link), Steam ID when `linked` is false. Disconnect for PSN, GOG, Nintendo.
- Server setup messages (IGDB, Steam key) in their own section, as on the web.
- Account: link and unlink Discord and Steam, rename, delete account (needs the link ticket below).
- Unmatched titles: add Xbox and Nintendo candidates where the API has them.

Built:

- `StoreCardView` (one card per store, words from the web `StoreCard`): state line, "Linked as" or "Signed in as", expiry warning, "Synced 2 hours ago · N in your library", live stage ("Reading titles 12/40"), run notes (note, wishlist line, skipped sources), "N need a match" (scrolls to Unmatched titles), Steam wishlist switch, and the buttons Sync now, Link, Reconnect, Connect or Configure. State rules live in `StoreCardLogic` (`Models/StoreCards.swift`, unit tested). Sync now is off while the server lacks IGDB keys, as on the web.
- `SyncActivity` (polls `/sync/runs` every 2 s while a run is queued or running) feeds the cards and the status indicator: "Xbox sync +1" with a ring and "12/40". iOS 26.1+ uses `tabViewBottomAccessory(isEnabled:)`; older systems get a capsule above the tab bar (`SyncStatusInset`). Tapping opens Sync. A run that ends gives a "X sync completed." or "failed" notice.
- `ConnectionSheet` for PlayStation (NPSSO), GOG (open the login, paste the code), Nintendo (open the link, paste the "Select this account" link; "touch and hold" replaces "right-click") and the SteamID on a server without sign-in. Words in `ConnectionGuide`. Disconnect asks first (`DisconnectConfirmation`).
- Steam and Xbox link through `POST /api/auth/link/start`, then `ASWebAuthenticationSession` (`AppModel.link`). `AuthCallback` parses `code`, `linked` and `error`; link errors use the web wording.
- Account: display name (rename), sign-in methods with Link, Unlink and Reconnect (the last one cannot be unlinked), connected accounts (PlayStation, GOG, Nintendo) with Reconnect and Disconnect, sign out, delete account (type the name).
- Tests: unit tests in `StoreCardTests.swift`; UI tests in `SyncTests.swift` (cards, PlayStation and Nintendo sheets, Sync now off without IGDB, Account without sign-in).

Not done in phase 4:

- Unmatched titles have no Xbox or Nintendo candidates: the server only has candidates for PlayStation.
- The admin "Invites" panel is not in the app.
- Link, unlink, rename and delete are untested end to end: the UI test backend runs with `auth=none`. Phase 5 needs a test backend in `accounts` mode with `-debugSessionToken`.
- Export library (JSON, CSV) is still web only.
- The `playstation.logo` and `xbox.logo` symbols and the iOS 26 accessory were checked on the simulator only for the card; look at the running indicator on a real run.

## Phase 5: polish and tests (done)

An Opus review of the views against the HIG and the web UX gave 15 findings. Applied:

- Grids no longer exceed the screen at accessibility sizes or in Slide Over: tile and stat minimums are capped (170 pt), panel minimum 280 pt.
- The Target picker is a menu (the four segments truncated at large text).
- Section titles in the game detail and Stats panels are VoiceOver headings; tiles and the Year in review link are buttons, not "links".
- The Year in review number scales with Dynamic Type.
- The Library status column has a width range (200 to 300 pt) so the grid keeps the room beside the tab sidebar on iPad.

Skipped (worth doing later):

- Sign-in screen in a `ScrollView` (the spacers need a layout that keeps it centred).
- Reflow of button rows at accessibility sizes (Sync cards, game detail, Account, Pick, selection bar), and cover-plus-text layouts in Pick and store rows.
- Account load errors are swallowed (`try?`); Sync and Account notices are not announced to VoiceOver.
- Haptics (`sensoryFeedback`) for selection, sync end and drops.
- Contrast of small green or orange text in light mode; fixed chart row heights; distinct store icons (Steam and Nintendo differ only by fill; GOG shares the Owned icon).
- Web parity: "Showing X of Y" after a filter and a skeleton grid while loading.

Tests:

- `AccountTests` run against `uitest_backend.py --accounts` (user "Ada Tester" with Discord linked, library, session token written to `DIR/session-token`). Start the app with `TEST_RUNNER_GAMESTACK_UITEST_TOKEN=<token>`; the tests pass it as `-debugSessionToken` and skip without it. They cover the signed-in user and providers, the last sign-in method (Unlink disabled), rename, and the delete confirmation (the name must be typed; Cancel). The real OAuth sheet, link, and actual delete are not covered. The whole suite also passes against an accounts backend, except `testAccountWithoutSignIn`, which skips there.
- `ScreenshotTests` run with `just ios-shots <dir>`; see README.
- The context-menu tests are still slow.

- Link flow follows the new contract: the web sheet ends at `gamestack://auth?link_code=`, then `POST /api/auth/link/finish` with the bearer token and `/me` is refreshed (`AuthCallback.linkCode`, `APIClient.finishLink`, unit tested; not tried against a live OAuth provider).
- Results: full UI suite on iPhone 17 Pro passed (48 tests, 7 skipped: 4 AccountTests need the accounts backend, 3 iPad-only; AccountTests passed 4/4 against `--accounts`). The iPad run was not done. 75 screenshots were written by ScreenshotTests.

## Phase 6: accessibility and correctness polish (done)

From the phase 5 skipped list:

- Sign-in screen scrolls at large text (`ViewThatFits`, falling back to `ScrollView`; centred when it fits).
- Button rows reflow into a column at accessibility sizes (`ReflowStack` in `Components.swift`): Sync store cards, Account sign-in and connection rows, game detail actions and hidden note, Pick buttons and cover plus text, the Library selection bar.
- Account load errors show a message with "Try again" (they were swallowed by `try?`).
- Notices and errors in Sync, Account, connection sheets, Add game and sign-in use `StatusMessage`, which VoiceOver announces.
- Small green, orange and red text uses `Color.successText`, `.warningText` and `.errorText` (darker in light mode).
- Connection sheet: the error shows at the top of the form, so it is visible on iPad. The store state label is one VoiceOver element (the icon was read as "Selected" on iPad).
- First full iPad run (iPad Pro 11-inch M5): 48 tests, 8 skipped, 3 failures: `testTabsFollowTheWeb` (the iPad tab bar is not a `tabBars` element; the test now reads the window and uses `firstMatch`), `testEveryStoreHasACard` and `testPlayStationSheetChecksTheCodeAndCancels` (both fixed in the app as above). Those tests pass on iPad and iPhone 17 Pro after the fixes.

Still left (skipped on purpose): haptics, fixed chart row heights, distinct store icons, "Showing X of Y" after a filter, the skeleton grid while loading.

Left for the owner:

- Sign in for real on a device against an https server (Discord, Steam, Xbox), and check link, unlink and the Safari cookie rules (see "Backend changes needed" item 6).
- Look at the running sync indicator during a real sync.
- Decide on the open questions below (universal link, device token).
- Create `ios/Config/Local.xcconfig` (team id, bundle prefix), run `just ios-install <device>` and `just ios-mac`, and trust the developer profile on the device (see README, "Install on your devices").
- Look at the Mac window (resize, sidebar, Cmd-F, Cmd-R, context menus) once by eye: the Mac checks so far were code review, a launch and the simulator UI tests.

## Phase 7: catch up with resumable syncs, manual matching and production (done)

- Syncs: the server only runs a sync when a client calls `POST /sync/step`. `SyncActivity` drives it in the foreground (timing in `SyncSchedule`), reads the run list for progress during a step, stops in the background. `startSync` treats 409 "already in progress" as running. Requests take a per-call timeout (20 s default, 310 s for a step).
- Matching: `IGDBGamePicker` (search or "IGDB ID or link") serves Unmatched titles (`igdb_ref`) and the game's "Wrong game? Change match" (`POST /games/{id}/match`, then the new game opens).
- Drift: unknown fields never break decoding; a run has `status` (no `state`) and `progress`. The backend `GET /health` now also sends `version`.
- Server: default `https://gamestack.biook.me`; Settings changes it (https; Debug allows http to localhost and the LAN) and signs out. `MARKETING_VERSION` follows `backend/app/version.py` (`just release` bumps both).
- Left: Mac ("Designed for iPad") checks; the UI tests need the seeded backend; no TestFlight or App Store work (personal installs).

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

Decided in phases 2 and 3 (change them if the owner disagrees):

- Status list: inside the Library tab (a `NavigationSplitView`), not a second tab. iPad keeps drag-onto-status. The Library opens on the grid, and Back shows the status list.
- Settings is a ninth tab (under More on iPhone) because the web has no equivalent page; Account stays the person's page.
- On iPhone, Achievements, Progress, Sync, Account and Settings sit under More (the tab bar holds five). The More list does not change the `TabView` selection, so those tabs keep their own navigation stack; Home and Library share `WindowState.path`.
- The Library search field uses `.navigationBarDrawer(displayMode: .always)`: inside a tab the default placement hid it.
- Reconnect notices open the Account tab, like the web link. Connecting is phase 4.
- The platinum badge on a cover is icon-only (as on the web); the words "Platinum", "100%" and "No achievements: counts as platinum" stay in the badge label, the game detail and VoiceOver.
- `Backend.swift` (UI tests) now restores hidden cards; the seeded backend hides Untitled Goose Game (1031), makes Baldur's Gate 3 endless, adds an Xbox row to Dead Cells and a DLC trophy group to Bloodborne. It needs `DATABASE_URL` (PostgreSQL).

Decided in phase 4:

- "Link Steam" on the Sync card starts the link flow at once; the web sends the person to the Account page.
- The sync indicator is a tab bar accessory on iOS 26.1+ and a capsule above the tab bar before that; the deployment target stays iOS 18.
- Connection sheets use a secure field with a Paste button; GOG and Nintendo links open in Safari through a Markdown link, because their redirects do not end at the app's URL scheme.

Still open:

- Should the `gamestack://` scheme be replaced by a universal link (`https` callback, iOS 17.4+)? It needs an `apple-app-site-association` file served by the server and an Associated Domains entitlement, which a self-hosted server on a LAN cannot count on. The custom scheme is the default here.
- Token lifetime: the session slides for 30 days on use. Should the app keep a long-lived device token instead? Kept simple for now (same session).
- Home for a server with `auth=none`: the same, with no Account details (the Account screen says there is no sign-in).
- The old `-profileId` launch argument is gone; UI tests against an `accounts` server would need `-debugSessionToken` (Debug builds), which phase 5 can use with a token minted by the test backend.
