# Changelog

## Unreleased

Everything on the `next-round` branch since `main`. Run `just migrate` (Docker does it on start) before using it: new migrations are included (see Migrations below).

- **Server-wide services and per-user stores.** IGDB and the Steam Web API key are server settings, not per account: `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` and `STEAM_API_KEY` in `.env` are now the only source. The per-account IGDB form, `PUT /integrations/igdb` and `POST /integrations/igdb/test` are gone, and so is the Steam API key field (`PUT /integrations/steam` takes a SteamID64 only, and only with `GAMESTACK_AUTH=none`). In accounts mode the Steam account that is synced is the one linked at sign-in or on the Account page, so unlinking Steam disconnects it. The Twitch app token is cached for the whole service, in process memory, behind `igdb._cached_token` and `igdb._remember_token`. The time-to-beat backfill that runs after a sync now covers every stored game, not one library's cards. `GET /integrations` has a `service` key with `igdb` and `steam` setup status and a message: admins (and `GAMESTACK_AUTH=none`) see "Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env" or "Set STEAM_API_KEY in .env", others "Game search is not set up on this server yet" or "Steam sync is not set up on this server yet"; `GET /igdb/search` answers `503` with the same message. The Sync page lists only the stores (Steam, PlayStation, GOG, Nintendo); its Steam card shows "Linked as <name>" with Sync, a link to the Account page, or the setup message. `just igdb-probe` no longer takes `--profile`. **Action needed:** set the three variables in `.env` (an account that had its own IGDB or Steam key no longer works without them). Migration `0032` deletes every stored per-account IGDB credential and removes `api_key` from stored Steam credentials; its downgrade restores nothing. Sync history rows are left as they are.

- **Stores sync after sign-in.** After a Discord or Steam sign-in succeeds (new or existing account), a background task runs the automatic-sync check for that account: each connected store whose last sync is older than `AUTO_SYNC_HOURS` is queued and run, one after the other, after the redirect is sent. Stores synced recently, connections that need reconnecting, and servers without IGDB credentials are skipped; `AUTO_SYNC_HOURS=0` turns it off. Nothing changes with `GAMESTACK_AUTH=none`.

- **Home (Now playing)** is the landing page (`/`, Library at `/library`): the games in the new **Playing** status plus everything played in the last 14 days (not Wishlist), without ever moving a card. Migration `0025` adds a Playing status after Owned to every library without one; its downgrade removes only empty Playing statuses.

- **PlayStation as a connected account.** Connecting PlayStation now records which PSN account it is (`psn_accounts`: Sony's accountId, online id, avatar, linked_at; migration `0026`). One PSN account belongs to one Gamestack account: connecting one that another user has gives `409`, and nothing is stored. Reconnecting with another PSN account replaces your own link, and `DELETE /api/v1/integrations/psn` removes the tokens and the link. `GET /api/auth/me` has `user.connections.psn`, kept apart from `user.providers`: PlayStation is not a sign-in method (Sony's OAuth is partner-only), cannot be in `GAMESTACK_ADMINS` or `claim`, and does not count as a sign-in method. Accounts connected before this get their link at the next reconnect. The avatar uses the already allowed `*.playstation.net` and `image.api.playstation.com` hosts. Automatic sync still skips a PlayStation connection that needs reconnecting or whose refresh token expired.

- **Fix: Steam achievement icons.** Steam's API still returns icon URLs on the legacy `/steamcommunity/public/images/apps/<appid>/<file>` path, which the CDNs now answer with 404. The API serves every Steam achievement icon (`icon_url`, `icon_locked_url`, also in recent unlocks, rarest unlocks and the export) on `https://shared.fastly.steamstatic.com/community_assets/images/apps/<appid>/<file>`, so rows already stored are fixed without a migration, and new syncs store the new URL. The page tries the legacy URL once if an icon still fails to load, then shows the placeholder.

- **Games without achievements count as platinumed** (the owner's rule, Dota 2 is the example), but only when a store says so for sure. The Steam sync records Steam's definitive "this app has no achievements" answer (`GetPlayerAchievements`: "Requested app has no stats", or a successful answer without achievements) in `steam_library_items.no_achievements`; a failed, private or unclear answer, a game not synced yet, PlayStation titles without a trophy list, GOG-only and manual games never count, and a game with any store achievement list follows the normal rules. Such a game has `platinum: true`, `achievement_percent: 100` and `no_achievements: true` on its card (platinum tile, full ring, a badge reading "No achievements: counts as platinum", the Platinum / 100% filter), counts in the Stats platinum / 100% figure, the trophy case (marked "No achievements", no date, after the dated entries), platinum totals, badges and `complete` targets, and its game page says "This game has no achievements; it counts as platinumed." One shared rule in `backend/app/completion.py` (`no_achievement_games`). Undated, so it is not in a year's goal or the year in review. Migration `0029` also queues Steam games already checked and found without achievements for one more check, so Steam's answer is recorded.

- **Nintendo Switch connection and playtime sync.** Connect from the Account or Sync page: `GET /api/v1/integrations/nintendo/login` returns the Nintendo login URL and keeps its PKCE verifier on the server (in memory, per library, 15 minutes, once); `PUT /api/v1/integrations/nintendo` takes the pasted "Select this account" link and stores the resulting session token encrypted, so you are not asked again. The account is linked like PlayStation and GOG (`nintendo_accounts`, `409` when another user has it, `user.connections.nintendo` in `/api/auth/me`); a rejected session token (HTTP 400 or 401) sets `needs_reconnect` and auto-sync skips it. The sync reads daily and monthly play summaries and the known titles of every console paired with Nintendo Switch Parental Controls and stores a title per game with playtime (`nintendo_library_items`; migration `0031`). Minutes are kept per day and merged with the larger value per day, so overlapping syncs never double count and playtime never shrinks when Nintendo's 12-month window moves on. Titles are matched to IGDB by name (Switch platforms first); no data yet (Nintendo records from the pairing day) finishes OK with a note. New `nintendo` store on cards and in stats (`store_counts.nintendo`, `playtime.nintendo_minutes`) and in the export. The Nintendo image host is not in the allowed image hosts yet (none was seen in a response), so only IGDB covers show.
- **Sign in with Xbox and sync the Xbox library.** `XBOX_CLIENT_ID` and `XBOX_CLIENT_SECRET` (an Azure app for personal Microsoft accounts) turn on `GET /api/auth/xbox/login` and `/callback`, a third sign-in method that can also be linked from Account (`xbox_accounts`, `xbox:<xuid>` in `GAMESTACK_ADMINS`). The sync (`POST /api/v1/sync/xbox`) reads the title history, playtime (`MinutesPlayed`) and achievements with icons, rarity and unlock dates (`xbox_library_items`; migration `0033`), matches titles to IGDB by name, and counts a title with every achievement as mastered. Tokens are stored encrypted; Microsoft rotates the refresh token on each refresh, and a refused refresh sets `needs_reconnect`. New `xbox` store on cards, stats (`store_counts.xbox`, `playtime.xbox_minutes`), activity and the export. `GET /integrations` has `xbox` and `service.xbox`. `just xbox-probe` checks the real services. Only played titles sync: Xbox has no owned-library endpoint.
- **Xbox assumptions to verify with `just xbox-probe`:** achievements contract versions (4 for Xbox One and Series, 3 for Xbox 360; the older OpenXbox library uses 2 and 1), `maxItems` and `continuationToken` paging on achievements, the single `maxItems=999` title history request, `rarity` in the answers, Xbox 360 achievement fields (no icon URL), the `type` values of non-game titles, IGDB platform ids (12, 49, 169, 6), rate limits, and https on the Xbox image hosts.

- **GOG as a connected account.** Connecting GOG now records which GOG account it is (`gog_accounts`: GOG's user id, username, linked_at; migration `0030`), the same way as PlayStation. One GOG account belongs to one Gamestack account: connecting one that another user has gives `409`, and nothing is stored. `DELETE /api/v1/integrations/gog` removes the tokens and the link, and `GET /api/auth/me` has `user.connections.gog`. A GOG connection made before this gets its link at the next token refresh or reconnect. The Account page lists GOG next to PlayStation under Connected accounts.

### Accounts: Discord and Steam sign-in, one library per account (action needed when upgrading)

The API had no authentication: anyone who could reach the port could use every library, including its saved PlayStation, Steam and GOG connections. It now requires a sign-in, with accounts of their own and Discord and Steam as linked sign-in methods. Each account has exactly one library; profiles as a user-facing concept (the picker, names, the `X-Gamestack-Profile` header and the `/profiles` routes) are gone.

- **Upgrade steps.** Set `GAMESTACK_PUBLIC_ORIGIN` (now required; the address people open) and `GAMESTACK_ADMINS` (comma-separated `discord:<id>` / `steam:<17-digit id>`; put your own identity in it), and optionally `DISCORD_CLIENT_ID` and `DISCORD_CLIENT_SECRET` to offer Discord (create an application, redirect `<origin>/api/auth/discord/callback`; Steam needs no registration). Start the new version (migrations `0022` and `0023` run, after a `.bak-<revision>` backup), then run **`just claim discord:<your_discord_id>`** or `steam:<your_steamid64>` (Compose: `docker compose exec gamestack python -m app.claim ...`; a bare number means a Discord id) so your existing library gets an owner. With several unowned profiles the command lists them (id, games, last activity) and wants `--profile ID`; if you signed in first, it replaces the empty library that sign-in created, and refuses if that one has games. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#sign-in-and-accounts).
- **Config.** `GAMESTACK_AUTH` is `accounts` (default) or `none`. Discord is optional; Steam is always available. The server and the Docker image refuse to start in `accounts` mode without `GAMESTACK_PUBLIC_ORIGIN`, with only one of the Discord client id and secret, or with a malformed `GAMESTACK_ADMINS` entry. `just dev` and `just backend` still default to `GAMESTACK_AUTH=none`, which is refused unless every allowed host is loopback; there the lowest-id profile is the library (created if there is none) and no picker is shown.
- **Accounts.** `users` (display name, avatar), one linked Discord and/or one Steam identity per user (`discord_accounts`, `steam_accounts`), `sessions` and `invites`; every profile has an owner (`profiles.user_id`, NULL until claimed) and, since `0023`, at most one per user: the account's display name replaces the profile name, and profile names are gone from the schema. `0023` refuses to run when a user owns several profiles and names their ids so you can delete or reassign them; nothing is deleted for you. Internally the library is still a `profiles` row and the data tables keep `profile_id`.
- **Self-service.** `PATCH /api/auth/me` changes the display name (1 to 100 characters); `DELETE /api/auth/me` with `{"confirm": "<display name>"}` deletes your account, library, sessions and linked sign-ins and clears the cookie. Admins can still delete other accounts (`DELETE /api/admin/users/<id>`), not themselves. Export files are named after the display name (`gamestack-<name>-<date>`), and the export JSON no longer carries a `profile` name.
- **Steam sign-in** uses OpenID 2.0 over plain httpx: the callback is checked against our endpoint, return URL, state cookie and claimed id, replayed nonces are refused, and Steam itself confirms the assertion. With a server `STEAM_API_KEY` it also gets your persona name and avatar.
- **Linking and Account page.** Signed-in users link or unlink Discord and Steam (never the last method; identities are never merged). The linked Steam account is the one the Steam sync reads (it needs the server's `STEAM_API_KEY`).
- **Who can sign up.** Sign-up is open by default: any Discord or Steam identity that is not linked yet creates an account (with its empty library, in one transaction). `GAMESTACK_SIGNUP=invite` closes registration to people holding an invite; existing accounts always sign in. In invite mode, admins create, list and revoke single-use invite links (`/invite/<token>`, 7 days by default).
- **Admins** come from `GAMESTACK_ADMINS`, checked on every request: an account is an admin when any linked identity is listed. The first account is not an admin and `claim` never grants admin.
- Every route works on the signed-in account's own library (another account's card or run id is `404`). Session cookie `gamestack_session` (HttpOnly, SameSite=Lax, Secure by default, 30 days sliding), only a SHA-256 of its token is stored. Cross-origin writes (`Origin` of another site) are refused, and a `Host` outside `GAMESTACK_ALLOWED_HOSTS` (default `localhost,127.0.0.1,::1` plus the public origin's host) gets `400`: add your LAN name or proxy hostname.
- Endpoints under `/api/auth` (`providers`, `discord/login`, `discord/callback`, `steam/login`, `steam/callback`, `me` with `GET`, `PATCH` and `DELETE`, `DELETE {provider}`, `logout`) and `/api/admin`; see [docs/API.md](docs/API.md#authentication).
- **If a database was left at revision 0020 or 0021** (builds of this branch before the accounts migration was squashed), it cannot be upgraded: restore the `.bak-<revision>` file that `just migrate` wrote next to the database before upgrading (`gamestack.db.bak-0019_card_target`), and start again. Databases at 0019 or already at the new head (`0022`) are fine.
- **The iOS app is not updated yet.** It still sends the removed `X-Gamestack-Profile` header, uses the removed `/profiles` routes and cannot sign in; it needs an update before it works against this server.
- Kubernetes: the probes now send `Host: localhost`, and the sign-in variables go in `gamestack-secrets`.

### Needs live verification

The new third-party integrations were written from documentation and memory and tested against mocks only; the unofficial ones can change without notice. Each assumption below has a probe that calls the real service and prints PASS / WARN / FAIL. Nothing is stored and no secrets are printed. Run them from the repository root after `just setup`; they live in `backend/probes/` and are not in the Docker image. Details of the probes are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#checking-the-live-apis).

| Assumption | Probe |
| --- | --- |
| **Steam achievements**: `ISteamUserStats/GetPlayerAchievements` returns `achievements` with `apiname`, `achieved` and `unlocktime`; a game without stats and a private profile answer in the way the sync treats as "no achievements" or "private". | `just steam-probe --profile ID` (add `--app APPID` for specific games) |
| **Steam schema and rarity**: `GetSchemaForGame/v2` (names, descriptions, icons, hidden flag; hidden achievements may come without a description) and `GetGlobalAchievementPercentagesForApp/v2`. | `just steam-probe --profile ID` |
| **Steam icon hosts** are allowed by the Content-Security-Policy `img-src`, so achievement icons are not blocked in the browser. | `just steam-probe --profile ID` |
| **Steam wishlist**: `IWishlistService/GetWishlist/v1` answers for a public wishlist with `response.items[].appid`, and with an empty object for an empty one. | `just steam-probe --profile ID` |
| **PSN trophy details**: the trophy definition and earned-state endpoints for a PS5 list (`npServiceName=trophy2`) and a PS3/PS4/Vita list (`trophy`), cross-gen lists, hidden trophy fields, where `trophyEarnedRate` appears (definition or earned state) and the paging size. | `just psn-probe --verbose` (asks for an NPSSO or reads `$PSN_NPSSO`) |
| **GOG endpoints**: the token endpoint (called with GET and a query string, POST only tried when GOG rejects the method), `embed.gog.com/userData.json`, the `account/getFilteredProducts` pages adding up to `totalProducts`, the values of `isGame`, and the cover image URL suffix. | `just gog-probe --profile ID` (or `--code CODE` with a fresh login code to test the exchange; `--allow-refresh` only if you accept having to reconnect GOG) |
| **GOG sign-in client**: the public client id and the redirect used by community tools still work. | `just gog-probe --code CODE` |
| **IGDB external game source 5 is GOG** and its `uid` is the GOG product id, which GOG matching relies on. | `just igdb-probe --profile ID` |
| **IGDB time to beat**: `game_time_to_beats` exists and its `hastily`, `normally`, `completely` values are in **seconds**. | `just igdb-probe --profile ID` |
| **IGDB release dates**: `release_dates.date_format` has only the values the Upcoming page knows (day, month, quarter, year and "to be determined"). | `just igdb-probe --profile ID` |

If a probe fails, the line names the module and function that depends on the assumption. Until the probes pass: Steam and PlayStation syncs still complete when achievement, trophy or wishlist details fail (the sync history lists what was skipped), and time to beat or release dates are simply missing when IGDB answers differently than assumed.

### Added

Web app
- Stats page: library statistics, playtime by store, ratings, finished per year, backlog hours, most played, achievements.
- Achievements: per-achievement and per-trophy lists in a game's dialog (progress, filter, sort, rarity, hidden ones behind a toggle), an Achievements page with recent and rarest unlocks.
- Activity on the Stats page (last 7 and 30 days, weekly chart, most played lately) and a playtime sparkline in a game's details.
- Year in review page, opened from the Stats page.
- Upcoming page: library games releasing soon, grouped by month, quarter and year.
- Time to beat on games, a "Shortest to beat" sort, a "Short" filter, "Short games only" in Pick for me and backlog hours on the Stats page.
- Endless target for games with no ending, like Dota 2: picked next to None, Beat it and 100% it, shown as an infinity mark on the tile, and kept out of the backlog figures (pace, burndown, quick wins, maybe finished, gone cold, your targets, Stats backlog hours and Pick for me). Achievements and the library still count them.
- Bulk select mode: select several covers (click, Shift-click ranges), move them to a status in one request, with Undo.
- Remove from library, one game or several, with Undo.
- **Hidden games.** Hide a game from its card menu, its page or the selection bar: it keeps its status and leaves every list, count and statistic (Library tabs, Home, Pick for me, Stats, Progress, Achievements, Upcoming, activity, year in review) except the new Hidden tab at the end of the Library tabs, where it can be unhidden. Syncs never unhide or move a hidden game. API: `hidden` on cards, `PATCH /cards/{id}` with `{"hidden"}`, `POST /cards/hidden` for several, a `hidden` array in `GET /board`, and a `hidden` field in the JSON and CSV export (the CSV import reads it back). Migration `0028`.
- Pick for me, keyboard shortcuts (`/` focuses search), undo toasts, a loading skeleton, a hero header and sticky save in the game dialog.
- Steam wishlist toggle and wishlist figures on the Sync page; GOG as a third store (connect, unmatched titles, sync history).
- Export of your library as JSON or CSV from the Sync page.
- Phone layout: bottom tab bar, safe areas, selection bar and dialog actions that fit, forced-colors support.
- Progress page: yearly goals for games finished and platinums, a trophy case, Almost there, Quick wins, Did you finish these? (played past the main story, with a one-click Mark finished), Gone cold, your targets and pace; Quick wins, Almost there, Gone cold and Did you finish these? show five rows with a "Show all" button.
- Backlog burndown on the Progress page: backlog over the last 12 months with added and finished bars, and a verdict line; `burndown` in `GET /completion`.
- Badges and milestones (a toast announces new ones), and a per-game target (Beat it or 100% it) in a game's dialog.
- An error boundary that shows a message and a reload button instead of a blank page, and a request timeout with a clear message.

Backend
- CSV import (`just import-csv`, with `--status` and `--dry-run`) and CSV/JSON export (`GET /export.json`, `GET /export.csv`).
- Steam: achievement progress, per-achievement data with names, icons, hidden flags and global rarity (cached 30 days, shared by accounts), wishlist import.
- PlayStation: per-trophy data (type, group, hidden flag, rarity).
- GOG library sync (unofficial Galaxy sign-in), with GOG cover images allowed by the CSP.
- IGDB time to beat, fetched on add and on Steam match and backfilled at the end of each store sync.
- Playtime snapshots and the activity API (`GET /activity`, `GET /games/{igdb_id}/activity`).
- Year in review (`GET /review/{year}`), upcoming releases (`GET /upcoming`), achievements (`GET /games/{igdb_id}/achievements`, `GET /achievements/recent`), stats expanded (`GET /stats`).
- Bulk move (`POST /cards/move`, with data for an exact undo) and removal (`DELETE /cards/{id}`, `POST /cards/delete`).
- Sync that keeps user choices (hidden items, manual matches).
- Live-API probes: `just psn-probe`, `steam-probe`, `gog-probe`, `igdb-probe`.
- Completion tracking (`GET /completion`): trophy case, almost there, quick wins, pace, per-game targets, gone cold and maybe finished (played past the main story, so left out of quick wins).
- Yearly goals (`GET`/`PUT /goals`), badges and milestones (`GET /badges`) and a `target` on cards.
- `just backup` (`just backup-docker` for Compose) copies the live database, and migrations make a backup of the database first when an upgrade changes the schema.
- Config validation at startup, logging with a configurable level, and gzip for API responses.
- [docs/API.md](docs/API.md), a reference for the JSON API.

iOS (`ios/`, see [ios/README.md](ios/README.md))
- A native SwiftUI app for iPhone, iPad and Apple Silicon Macs ("Designed for iPad"): library with drag to move and reorder, game details, statuses, notes and ratings, add to library, sync and unmatched titles.
- Achievements and trophies, stats with activity and backlog, year in review, upcoming, playtime history, Steam wishlist toggle, Pick for me, select mode with bulk move and undo, remove from library, offline copy of the library.
- Unit tests, UI tests against a seeded throwaway backend (`just ios-uitest-backend`, `just ios-uitest`), and `just ios-build`, `just ios-test`.

### Changed

- **Time to beat is backfilled after each sync**, not on board load: the `GET /board` background lookup and its throttle are gone; every successful store sync looks up up to 500 of the profile's due games, counting IGDB errors as `time_to_beat_errors` in the run summary.
- **Probes moved** from `backend/app/` to `backend/probes/` (`python -m probes.steam_probe`, ...); the `just *-probe` recipes are unchanged and the Docker image no longer carries them.
- **Simpler sync bookkeeping**: no heartbeat or stale-run timeout. Runs still queued or running when the server starts are marked failed (their process died), and the check for an active sync is a lock inside the one process.
- **Removed PostgreSQL support.** Gamestack is SQLite-only and single-process: the `postgres` Compose profile, the Kubernetes `overlays/postgres`, the `psycopg` dependency, `POSTGRES_PASSWORD` and `RUN_MIGRATIONS` (the image always migrates on start) are gone. `DATABASE_URL` still points at a SQLite file.
- **Timestamps are timezone-aware**: every timestamp the API returns is ISO 8601 in UTC with an explicit offset (`2026-11-25T02:51:07+00:00`); before, some had no offset. Date-only fields stay `YYYY-MM-DD`. Clients that parsed the old format must accept an offset.
- **Wishlist promotion**: when a store sync first matches an owned game whose card is in the Wishlist status, the card moves to Owned (or Completed when it is perfect and that status exists). Cards in other statuses never move.
- **Removed games are hidden**: a game removed from the library is remembered as dismissed; syncs and the wishlist import do not re-add it, and it is left out of the board, stats, export, year in review, upcoming and activity until you add it again.
- `PATCH /cards/{id}/move` returns the full moved `card`, not only its position.
- Newly matched games with a Steam 100% or PlayStation platinum go to Completed instead of Owned.
- Backlog hours exclude the Wishlist status.
- A sync no longer fails because a part of it did: achievements, trophy lists and the wishlist are skipped with a note in the sync history and retried later: Steam definitions and PlayStation trophy lists that fail are tried again after a day, and a "private" Steam answer or three failures in a row end that pass. Stale Steam definitions are refetched when the game is next checked.
- Automatic sync only runs for libraries with IGDB credentials, and failed syncs count toward the interval.
- A Steam sync no longer fails when IGDB cannot answer the Steam app id lookup: like PlayStation and GOG it counts `igdb_lookup_errors`, tries the titles and leaves the rest for the next sync.

### Migrations

- `0007_steam_achievements`: Steam achievement progress columns on library items.
- `0008_gog_library`: GOG library items.
- `0009_sync_heartbeat`: heartbeat column on sync runs.
- `0010_achievements`: per-achievement rows per profile and the shared Steam schema cache.
- `0011_achievement_backfill`: table for apps whose definitions keep failing; forces one achievement re-check on upgraded installs.
- `0012_time_to_beat`: IGDB time to beat (seconds) and its check time on the game catalog.
- `0013_playtime_snapshots`: playtime snapshots per store item.
- `0014_steam_wishlist`: the profile's Steam wishlist items.
- `0015_dismissed_games`: games a profile removed from its library.
- `0016_drop_sync_heartbeat`: removes the heartbeat column from sync runs.
- `0017_drop_steam_schema_failures`: removes the schema failure table (a failure is now an empty cached definition).
- `0022_admins_from_env` (accounts): users, sessions, linked Discord and Steam accounts, invites and `profiles.user_id`.
- `0023_one_profile_per_account`: one profile per user, profile names dropped.
- `0028_hidden_cards`: `board_cards.hidden` (off for every existing card).
- `0029_steam_no_achievements`: `steam_library_items.no_achievements` (off for every existing item) and one more achievements check for games found without any.
