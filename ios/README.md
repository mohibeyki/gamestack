# Gamestack for iPhone, iPad and Mac

A native SwiftUI client for a Gamestack server. One app target runs on iPhone, iPad and Apple Silicon Macs (as the iOS app, "Designed for iPad"). No third-party dependencies; iOS 18+, Swift 6, Xcode 16 or later.

## Install on your devices

1. `cp ios/Config/Local.xcconfig.example ios/Config/Local.xcconfig` (git ignores it) and set `DEVELOPMENT_TEAM` (Xcode > Settings > Accounts shows your team id). With a free Apple account also set `GAMESTACK_BUNDLE_PREFIX` to a prefix only you use, for example `me.biook`: the app is then `me.biook.Gamestack`.
2. Connect the iPhone or iPad (developer mode on) and run `just ios-install` to list devices, then `just ios-install <name or UDID>`. The first time, trust your profile in Settings > General > VPN & Device Management.
3. A free account signs the app for 7 days. Run the command again to renew it (your data stays).
4. Mac: `just ios-mac` builds and opens the iPad app on this Apple silicon Mac. Xcode's "My Mac (Designed for iPad)" destination does the same.

## Run it

1. `open ios/Gamestack.xcodeproj`
2. Pick the **Gamestack** scheme and a simulator, or your device. For a device (or My Mac), set your team under Signing & Capabilities.
3. On the **Mac**, choose **My Mac (Designed for iPad)** as the destination.
4. The app opens on the default server, `https://gamestack.biook.me`. Settings > Server changes it: the address must be https (Debug builds also take http to localhost and the local network), is checked against `/api/v1/health`, and changing it signs you out. Settings shows the app version and the server version (`version` in `/api/v1/health`). When the server needs accounts the app shows the sign-in screen (Discord, Steam, whatever the server lists) in the system web sign-in sheet; the session is kept in the Keychain. The server is remembered; change it in Settings. See `ios/PLAN.md` for the plan and the backend change that native sign-in needs.

From the command line (from the repo root): `just ios-build` (device build), `just ios-test` (unit tests only), or

```sh
xcodebuild -project ios/Gamestack.xcodeproj -scheme Gamestack -destination 'platform=iOS Simulator,name=iPad Pro 13-inch (M5)' build
xcodebuild -project ios/Gamestack.xcodeproj -scheme Gamestack -destination 'platform=macOS,variant=Designed for iPad' CODE_SIGNING_ALLOWED=NO build
```

## UI tests

`GamestackUITests` drives the real app in the simulator against a throwaway backend, so nothing touches your library:

```sh
just ios-uitest-backend          # terminal 1: needs DATABASE_URL (a throwaway PostgreSQL database); new encryption key, ~30 seeded games, API and covers on 127.0.0.1:8765
just ios-uitest                  # terminal 2: iPhone 17 Pro; `just ios-uitest 'iPad Pro 13-inch (M5)'` for the iPad tests
just ios-shots /tmp/shots        # the screenshot tests (minutes; not part of ios-uitest): a PNG of every main screen (light, dark, large text, landscape)
```

`ios/Tools/uitest_backend.py` runs with `GAMESTACK_AUTH=none` and seeds the one library through the ORM; restart it for a pristine database. With `--accounts` it runs with accounts, owns the library by the user "Ada Tester" (Discord linked) and writes a session token to `DIR/session-token`; run `AccountTests` against it with `TEST_RUNNER_GAMESTACK_UITEST_TOKEN=<token>` (and `TEST_RUNNER_GAMESTACK_UITEST_SERVER` for the port). Without the token `AccountTests` skip. Set `TEST_RUNNER_GAMESTACK_UITEST_SERVER` to use another address than `http://127.0.0.1:8765`. Without the backend every UI test skips (`XCTSkip`), so running the whole scheme still passes. The seed has three unmatched Steam titles (each linking test uses one; restart the backend for more). Each test works in a library of its own: the base class asks the backend (`POST /uitest/libraries`) for a fresh seeded one, the app and the test helpers send its token as the session, and the library is deleted after the test. That is what lets `just ios-uitest` run on 3 simulator clones at once. A backend started with `--accounts` has no per-test libraries: only `AccountTests` are meant for it. The backend also seeds the data the newer screens need: playtime snapshots over five months (activity, history, year in review), finish dates in 2025 and 2026, an IGDB stub for Upcoming (the backend answers it with canned games, never IGDB), a connected Steam account and a sync run with wishlist figures. The app reads `-serverURL` and, in Debug builds, `-debugSessionToken`, `-debugAppearance` (`light` or `dark`, because launch arguments cannot set the simulator's appearance), `-debugDestination` (`library`, `stats`, `sync`, `account`, `settings`, `progress`, `achievements`, `upcoming`), `-debugGame <igdb id>`, `-debugNoAnimations YES` (the UI tests run without transitions) and `-debugOffline YES` (every API call fails as if the network were down) from the launch arguments.

## Features

Library with status sidebar and counts, adaptive cover grid, search (Cmd-F), filters (including "Short (< 10 h)"), sorts (including "Shortest to beat"), move via context menu or by dragging a cover onto a status (iPad/Mac), drag a cover onto another cover to reorder it under "My order", the "Updating from ..." sync indicator, game detail (rating, finish date, notes, stores, DLC, playtime history), IGDB add, stats (Swift Charts: backlog hours, recent activity, per-status and per-year charts) with a Year in review screen, a Progress screen (yearly goals for finished games and platinums with an on-track marker, your per-game targets (Beat it or 100% it, set in the game detail, with a mark on the cover), games that are almost 100%, quick wins by time left, "Did you finish these?" (played past the main story, with Mark finished), games that have gone cold (the lists show 5 rows, then "Show all"), the pace of the backlog with a 12-month burndown chart, a trophy case of platinum and 100% games, and badges with tiers; covers show a platinum mark and the game detail a Platinum, 100% or Complete badge), an Upcoming screen (notable IGDB releases from the last 14 days on: Out now, This month, Next 3 months, Later this year, Next year and later, TBA; a Platforms menu that starts with your stores' platforms; an In library badge; Add to Wishlist), "What to play next" (suggestions with a reason each, on Home and on its own page from the More menu or Cmd-P; filters by time and store; Start playing, Add to Up Next, Not now and Not interested, with Undo), and a Sync screen (Sync now, history with the Steam wishlist result, the "Import Steam wishlist" switch, link or hide unmatched titles).

**Select** (the toolbar's More menu, with What to play next and Refresh, or Cmd-Shift-S; on iPad and Mac also Cmd-click or Shift-click a cover) picks several covers: "Move to..." sends them to a status in one request (`POST /cards/move`, 500 per request) and a toast offers Undo, which reloads the board and puts each card back in front of the card that followed it (the documented recipe; a card that cannot be put back is counted and the rest still go back); "Remove" (and the context menu or game detail for one game) removes games from the library (`POST /cards/delete`, `DELETE /cards/{id}`), after a confirmation, and a toast offers Undo (the game is added again with `POST /games` and moved back in place). A server that answers 404 ("Not Found") or 405 for `POST /cards/move`, `POST /cards/delete` or `DELETE /cards/{id}` is reported as too old to do it; nothing changes on the board. Cmd-R refreshes, Cmd-N adds a game, Cmd-0 shows All games and Cmd-1 to Cmd-9 the statuses in sidebar order. Statuses can be created, renamed, reordered and deleted (when empty) in Settings. A game that is not in the library has an "Add to library" menu; notes autosave; IGDB time to beat (`time_to_beat`) is shown in the game detail.

The last board is kept per server and user in Caches, so the app opens at once; when the server cannot be reached it shows that copy under an "Offline · updated ..." banner and retries. Each window has its own status, search, filters and sort. The Sync screen has one card per store (Steam, PlayStation, GOG, Nintendo, Xbox) with status, last sync, live progress and Sync now; PlayStation (NPSSO), GOG (code) and Nintendo (link) connect in a sheet, Steam and Xbox link through the system web sheet. The server no longer runs syncs by itself: while the app is in front, `SyncActivity` drives them with `POST /sync/step` (again after 300 ms when a step did work, else every 2 s, backing off 2 to 30 s on errors; a step times out after 310 s and meanwhile `GET /sync/runs` gives the progress) and stops in the background; a run that nobody drives stays queued and resumes at the next launch. Starting a sync that is already running (409) is not an error. A running sync shows as a small status in the tab bar ("Xbox sync +1"). An unmatched title or a game's "Wrong game? Change match" takes a search result, an IGDB ID or an igdb.com link (one `IGDBGamePicker`); the server's message (404, 422, 502) is shown as it is. The Account screen links and unlinks Discord, Steam and Xbox, renames and deletes the account, and connects stores. Exporting the library stays in the web app for now.

Release reminders (Settings > Notifications) are local notifications, so they need no push capability and work with a free Apple account. `ReleaseReminderPlan` is the pure planner; `ReleaseReminders` takes the dates from `GET /api/v1/upcoming` (the default platforms first, then all of them for a Wishlist game that the default ones do not list) and reaches `UNUserNotificationCenter` through the `ReminderCenter` protocol. The app plans again only while it runs.

Per-achievement details appear on a game only when the server has `GET /api/v1/games/{igdb_id}/achievements`; on a 404 the section is hidden.

## Layout

- `Gamestack/Networking`: `APIClient` (async/await, snake_case Codable), server URL and cover URL normalization, and `ImageLoader`/`CachedImage` (covers downsampled to tile size, memory cache plus the app's 512 MB URLCache; IGDB `t_cover_big_2x` when the tile needs more than 227 px).
- `Gamestack/Models`: JSON models and pure library logic (filters, sorts, counts) mirroring the web UI.
- `Gamestack/Stores`: `@Observable` `AppModel` (server, session) and `LibraryStore` (the board shared by all windows: memoized queries, one poller, on-disk copy in `BoardCache`, edits). `WindowState` holds what is per window.
- `Gamestack/Views`: small SwiftUI views. `GamestackTests`: tests with fixtures captured from the real backend.
- `Config/Info.plist`: App Transport Security allows only local networking (`NSAllowsLocalNetworking`) for Debug builds that talk to a development server over http; every other connection is https.
- `GamestackWidget`: the Up Next Home Screen widget (small and medium). It makes no network calls: the app writes `snapshot.json` and downscaled covers (320 px JPEG) into an App Group container (`group.<GAMESTACK_BUNDLE_PREFIX>.Gamestack`, set in `Config/*.entitlements` and read from the `GamestackAppGroup` Info.plist key) whenever the board changes, then reloads the widget. A free Apple account can sign the App Group, so no paid program is needed. `Shared/` holds the code both targets use. Tapping a game opens `gamestack://game/<igdb id>`.
- `Tools/make-icon.swift` regenerates the app icon.

The Up Next widget is a second target (`GamestackWidget`, bundle id `<prefix>.Gamestack.Widget`) embedded in the app; it signs with the same team, so `just ios-install` installs both. On a Mac (Designed for iPad) the widget is not available.

The project uses synchronized folders, so new files are picked up without editing the `.xcodeproj`.
