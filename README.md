# Gamestack

A self-hosted game library. Every game is an [IGDB](https://www.igdb.com) record, shown once in a cover grid organised by status (Wishlist, Owned, Playlist, Finished, Completed, ...). Steam, PlayStation and GOG libraries sync in (with playtime, trophies and achievements where the store has them) and are matched to IGDB automatically. There is a web app, a JSON API ([docs/API.md](docs/API.md)) and a native iOS/iPadOS/Mac app ([ios/](ios/README.md)).

Several people can share one install. There is no login: the first screen asks "Who's playing?", the browser remembers your profile, and each profile has its own library and store connections. Keep it on a private network (see [Security](#security)).

## Run with Docker Compose

```sh
git clone <this repository's URL> gamestack && cd gamestack
cp .env.example .env     # then set APP_ENCRYPTION_KEY (below); optionally IGDB/Steam credentials
docker compose run --rm --no-deps --entrypoint python gamestack -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste the printed key into .env as APP_ENCRYPTION_KEY=...
docker compose up --build -d
```

The key command needs only Docker (the first run builds the image). The container refuses to start, with a clear message, if the key is missing or invalid.

Open <http://127.0.0.1:8080>. The port is published on localhost only, and data lives in the `gamestack-data` volume. Back up the database **and** `.env` together: `.env` holds the key that decrypts saved credentials (`just backup-docker`, see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#backup-and-restore)).

**iPhone/iPad app or other devices:** set `GAMESTACK_BIND` in `.env` to the server's LAN address (for example `GAMESTACK_BIND=192.168.1.20`) and run `docker compose up -d`; the app then connects to `http://192.168.1.20:8080`. There is no login, so anyone who can reach that address can open every profile: use it only on a trusted home network or a VPN.

**Update:** `git pull && docker compose up --build -d`. Database migrations run on start, after an automatic copy of the database next to it as `gamestack.db.bak-<revision>` (named after the revision it was taken at, and never overwritten).

IGDB needs a Twitch Client ID and Client Secret, either in `.env` for the whole install or per profile on the Sync page. Configuration, Kubernetes manifests and backups are covered in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Features

### Library

- A cover grid with one tab per status plus All. Each tab shows its count, and search and filters update the counts so you can see where a match lives.
- Statuses start as Wishlist, Owned, Playlist, Finished, Completed, Gave up and Not gonna bother. The settings button beside the tabs renames, reorders, adds and deletes (empty) statuses.
- Search by title; filter by Short (< 10 h to beat), Unplayed, Steam, PlayStation, GOG, Platinum / 100%, Rated or Has DLC; sort by your order, title, most or recently played, newest release, your rating or shortest to beat; switch between large and compact covers. Long lists load 60 games at a time. Your tab, sort and cover size are remembered per browser. **Pick for me** suggests a game from the current view (with a **Short games only** option), and `/` focuses the search box.
- Move a game with the Move button on its cover, or drag it onto a status tab.
- Move several games at once: **Select** (or Cmd/Ctrl-click a cover) turns on select mode, where a click toggles a cover and Shift-click selects a range. The selection bar shows the count, **Move to...** picks a status (the games go to its end in library order, in one request), **Clear** empties the selection and **Done** (or Escape) leaves select mode. An Undo toast puts every game back in its old status and place.
- Remove games from the library: **Remove from library** in a game's dialog, or in the selection bar for several at once (after a confirmation). An Undo toast adds them back to their old status and place, with their rating, notes and finish date. A removed game is remembered, so Steam, PlayStation and GOG syncs and the Steam wishlist do not add it again (its store items, playtime and achievements are still kept); adding it yourself by search, IGDB ID, CSV import or by matching a store title to it brings it back. A removed game is hidden from the board, stats, export, year in review, upcoming and activity.
- Open a game for its store details (stores, platforms, playtime, ownership, PS Plus, trophy and achievement progress, time to beat), DLC, your 1-5 star rating, finish date and notes. IGDB's aggregate score stays on its own scale.
- Set a **target** per game (None, Beat it or 100% it) in its dialog; covers show a small target icon and the Progress page tracks your targets. The Progress page also lists **Gone cold** games: unfinished, at least an hour played, and not played for 30 days to a year.
- Add games by IGDB title search or IGDB ID; Add game puts the game in the status you are viewing. DLC is stored under its main game rather than as its own card.
- On a phone the navigation is a bottom tab bar.

### Stores

Steam, PlayStation and GOG sync from the **Sync** page. Each store item is matched to an IGDB game and added to **Owned** (or **Completed** when it is perfect, see below); titles that cannot be matched are listed under **Unmatched titles**, where you search IGDB and link them, or hide them with "Not a game / hide". Those choices are kept by later syncs. A complete store response removes games you no longer own from the stored list, while a game already in your library keeps its card; a failed or partial sync removes nothing. A failing part of a sync (achievements, trophy lists, wishlist) never fails the whole sync: the run's history says what was skipped, and the next sync retries it. Library views read the local database and never wait on a store or IGDB.

**Automatic sync.** When any request for a profile arrives, each connected store whose last sync started more than 24 hours ago syncs in the background (profiles without IGDB credentials are skipped, since matching needs them). The library shows "Updating from Steam..." while it runs and reloads when it finishes. `AUTO_SYNC_HOURS` changes the interval; `0` turns it off. Failed syncs count, so a broken connection is retried once an interval, not on every request.

**Bought a wishlisted game.** When any store sync first matches an owned game whose card is in the status named **Wishlist** (any capitalisation), the card moves to the end of **Owned**, or of **Completed** when the game is perfect (every Steam achievement, or the PlayStation platinum or 100% trophies) and a Completed status exists. A card in any other status stays where it is, and a game moved back to Wishlist later is not moved again.

#### Steam

Connect with a SteamID64 (your game details must be public) and a Steam Web API key, which can be set once for the whole install. A sync stores owned games with playtime and last played and matches them to IGDB by Steam app ID or exact title. Steam's API does not reliably report DLC ownership: DLC shown under a game comes from IGDB's catalog, not from Steam.

Achievement progress (earned of total) is fetched for each game you have played and shows on its cover, like PlayStation trophies; a game with every achievement gets a "100%" badge and is included in the Platinum / 100% filter. A game is only checked again when its playtime has changed, and at most 750 games are checked per sync (the rest follow on the next one). If Steam reports your achievement data as private, or keeps failing, the rest of the sync still completes and the sync history says achievements were skipped; set your game details to public and sync again. Per-achievement data is described under [Achievements](#achievements).

**Wishlist.** A Steam sync also reads your Steam wishlist (it must be public) and adds its games to your **Wishlist** status, matched to IGDB by Steam app ID like owned games. Games already in your library are never moved by the wishlist import, a game that leaves the wishlist keeps its card, and wishlist items IGDB does not know are only counted (they do not appear under Unmatched titles). The sync history shows "N wishlisted on Steam, M added". If the profile has no status named Wishlist (any capitalisation) nothing is added and the history says so. A failure (a private wishlist, for example) is listed as skipped. The **Import Steam wishlist** checkbox in the Steam panel switches this off per profile (on by default).

#### PlayStation

Connect with an NPSSO token: sign in at playstation.com, open <https://ca.account.sony.com/api/v1/ssocookie> and paste the `npsso` value (or the whole JSON). The NPSSO is exchanged once and never stored; only the resulting tokens are kept, encrypted. The sign-in lasts about two months, after which the library shows a banner with a Reconnect link.

A sync combines three lists into one entry per game:

- **Purchased games** (PS4/PS5). PS Plus monthly games are added with a "PS Plus" label once you have played them or earned a trophy; unplayed claims stay out of the library until you start them.
- **Played games** (PS4/PS5) with playtime. The PS4 and PS5 versions of a game are merged, with playtime summed.
- **Trophy lists** for every console, including PS3 and Vita. Trophy progress shows on each cover and a platinum earns a badge. A newly matched game with a platinum (or 100%) goes to Completed instead of Owned.

Matching tries PlayStation Store IDs known to IGDB, then an IGDB search limited to PlayStation platforms (including alternative names, with edition suffixes such as "Deluxe Edition" removed), then an exact title. Apps, demos, betas and themes are recognised and left out. Anything left is listed under **Unmatched titles** with suggested IGDB matches. If one of the three lists fails, the other two still sync and the sync history says which list was skipped.

This uses Sony's unofficial API, which can change without notice.

#### GOG

Connect with a code from GOG's own sign-in: open the **GOG sign-in page** link in the connect dialog (<https://auth.gog.com/auth?client_id=46899977096215655&redirect_uri=https%3A%2F%2Fembed.gog.com%2Fon_login_success%3Forigin%3Dclient&response_type=code&layout=client2>), log in, and paste the address of the blank page you land on (or just the value after `code=`). The code is exchanged once and never stored; only the resulting tokens are kept, encrypted, and refreshed automatically. If GOG ever rejects a refresh, the library shows a banner with a Reconnect link and automatic syncs stop until you connect again.

A sync lists the games the account owns, with their titles, and skips anything GOG does not flag as a game (movies, soundtracks and other extras). Matching tries GOG product IDs known to IGDB, then an exact title (with edition suffixes such as "Game of the Year Edition" removed). Only ownership and titles sync: GOG's playtime needs one request per game and there are no achievements, so GOG games show no hours or progress, and the Stats page counts them per store but not in playtime.

This uses GOG's unofficial Galaxy sign-in and endpoints, the same ones community tools such as lgogdownloader, Heroic and gogdl use. GOG does not document or support them and can change them without notice. The sign-in client ID and secret in the code are the public values those tools share, not a secret of this project.

### Achievements

Open a game to see its achievements and trophies per store: a progress bar, trophy counts by type, a filter (all, earned, locked), a sort (recent, rarest, name), greyed icons for locked ones, rarity (the percentage of players who earned it) and unlock dates. Hidden achievements show as "Hidden achievement" until you tick **Reveal hidden achievements** (the server withholds their names, descriptions and icons until then). The **Achievements** page lists your recent unlocks and your rarest ones, linking to the games, and the Stats page adds unlocks per month. GOG has no achievements.

- **Steam**: each achievement is stored with its name, description, icons, hidden flag, unlock date and global rarity. Names, icons and rarity are the same for everyone, so they are fetched once per game, shared by all profiles and refetched after 30 days, the next time one of your games is checked (at most 300 games fetched per sync). A game whose definitions cannot be fetched is tried again after a day, so it cannot hold up the others.
- **PlayStation**: each trophy is stored with its name, description, icon, type, group, hidden flag, earned date and rarity, once Sony reports new progress for its list, at most 150 lists per sync, most recently updated first (a list that fails is retried after the same growing delay). If Sony refuses, the sync history says trophy details were skipped.

### Stats, history and time to beat

The **Stats** page summarises the current profile's library: games, total playtime, finished and Platinum / 100% counts, backlog hours, average rating, games per status (using your own status names), playtime by store, achievements (unlocked, per month, rarest), your 1-5 star ratings, games finished per year, games per store (a game owned on two stores counts for both) and the ten most played games. It is computed from the local database. Playtime is summed across stores per game, as on the covers, so a game owned on both is counted once; a game counts as finished when it has a finish date or sits in a status named Finished or Completed, and the per-year chart uses finish dates only.

**Playtime history.** Steam and PlayStation only report cumulative playtime, so every Steam and PlayStation sync stores a snapshot for each game whose total changed. Activity is the increase over a game's highest total seen so far, attributed to the UTC day of the later snapshot. That is an approximation (about a day of granularity with the daily automatic sync; several days played between two syncs land on the day of the second), and history starts when you update, so the first week or so is sparse. The first snapshot of a game that was already there when history began is a baseline and not activity, while a game that first shows up later (a new purchase) counts from zero. The Stats page shows the last 7 and 30 days played, a weekly chart of the last 26 weeks and **Most played lately** (last 30 days); a game's details show a playtime sparkline once it has two points. Snapshots are kept when a store drops an item and removed only with the profile. The exact rules are in [docs/API.md](docs/API.md).

**Time to beat.** Games show IGDB's time to beat (rushed, main story, complete) on their detail page and library tile, when IGDB has a figure. The library sorts by **Shortest to beat** and filters **Short (< 10 h)**, using the main-story time, else the rushed, else the complete time. Stats adds **Backlog hours**: the summed estimate of every game with no finish date in a status other than Wishlist, Finished, Completed, Gave up and Not gonna bother (matched by name, ignoring case), plus how many such games have no estimate yet. The figure is fetched when a game is added or a Steam sync matches it. The rest is filled in at the end of every successful store sync, which looks up to 500 of the profile's games that were never asked about or are due again (in batches of 200); IGDB errors there are counted in the run summary (`time_to_beat_errors`) and never fail the sync. Games IGDB knows nothing about are asked again after 30 days, known ones refreshed after 90.

**Year in review.** **Year in review** on the Stats page opens a poster-style page for one year (this year by default, a selector lists the years with data): games finished (by finish date) as a cover mosaic, platinums and 100% completions, achievements unlocked and your rarest one, hours played, most played games, top genres of what you finished, games added and a month-by-month strip. Playtime comes from the playtime history, so it is missing for years before it began and partial for the year it started.

### Finishing your backlog

The Completion view shows your trophy case (every Steam game at 100% and every PlayStation platinum), games that are almost there (50% or more of the achievements, with the easiest ones left), quick wins (the unfinished games with the least time left to beat), games you probably finished (played past their main time, with a Mark finished button), your targets (Beat it or 100% it) and the games that have gone cold, and your pace (finished per month and the months to clear the backlog). Set yearly goals for games finished and platinums earned, and collect badges for finishing, platinums, achievements, rare unlocks and monthly streaks. Details are in [docs/API.md](docs/API.md#completion).

### Upcoming

The **Upcoming** page lists the games in your library, in any status (typically Wishlist), that release today or later or came out in the last 30 days, grouped by month with cover, date, platforms and status; a release that is out says "Out now". IGDB sometimes only knows a month, a quarter or a year, and those show as "Apr 2027", "Q2 2027" or "2027" in their own groups after the exact months they span. The date is the earliest one IGDB lists for any platform; games without a date (or with a "to be determined" one) are left out. The page reads the local database only.

### Profiles

Pick a profile once and the browser opens straight into it next time; click your profile at the bottom of the sidebar to switch. Profiles are added, renamed and deleted from the picker. IGDB metadata is shared by everyone; libraries, ratings, notes, store data, sync history and credentials belong to one profile.

### Export and import

**Export library** at the bottom of the Sync page downloads the current profile's library as `gamestack-<profile>-<date>.json` or `.csv`. The JSON is a versioned document (`"format": "gamestack-export"`, `"version": 1`) with your statuses in order and, for each game, its title, release date, cover, status, position, rating, finish date, notes, date added, Steam, PlayStation and GOG store data (Steam achievements and PlayStation trophies with their unlock dates and rarity) and DLC. The CSV has one row per game. Connections, API keys, tokens and account IDs are never included. It is a portable copy of your library, not a full backup: IGDB metadata, sync history and credentials are not in it (back up the volume for those).

**Importing a CSV.** `just import-csv games.csv --profile NAME --status Owned` adds every row of a CSV that has an `igdb_id` column to that profile's library under the given status (matched by name, ignoring case). Leave `--status` out to use each row's own `status` column, as in a Gamestack CSV export: the statuses must already exist in that profile, and an unknown one stops the import before anything is added. Metadata comes from IGDB as usual, so the profile needs IGDB credentials. Games already in the library stay where they are, rows without an IGDB id are skipped, and the command ends with a summary of what was added, skipped or failed, so it is safe to run twice. Only games, statuses and order come back from an export; ratings, notes, finish dates and store progress do not (store progress returns with the next sync). Add `--dry-run` to see the result without writing anything or contacting IGDB. If the database has not been migrated yet, the command says to run `just migrate` (the Docker image migrates on start).

With Docker Compose the importer lives in the `gamestack` container (working directory `/app/backend`). The container's root filesystem is read-only and `/tmp` is a tmpfs, which `docker compose cp` cannot copy into, so stream the file in on stdin instead (add `--dry-run` first to check it):

```sh
docker compose exec -T gamestack python -m app.import_csv /dev/stdin --profile NAME --status Owned < games.csv
```

## iOS, iPad and Mac app

`ios/` holds a native SwiftUI client (iPhone, iPad and Apple Silicon Macs as a "Designed for iPad" app). Open `ios/Gamestack.xcodeproj` in Xcode, set your team, and enter your server address on first launch. See [ios/README.md](ios/README.md); `just ios-build` and `just ios-test` build and test it, and `just ios-uitest-backend` with `just ios-uitest` run its UI tests against a seeded throwaway backend.

## Local development

Requires `just`, Python 3, `uv` and Node with Corepack. From the project root:

```sh
just setup  # first time, or after dependencies change
just dev
```

`just dev` applies migrations and runs the backend and frontend together in the foreground; `Ctrl-C` stops both, and if either fails the other is stopped too. Open <http://localhost:5173>; Vite proxies `/api` to `127.0.0.1:8000`. Both ports must be free. For separate terminals use `just backend` (applies migrations first) and `just frontend`; `just migrate` applies migrations alone, and `just --list` shows every command.

## Tests and checks

```sh
just check
```

Runs the launcher tests, backend tests (ruff and pytest), frontend tests (vitest) and a production build with TypeScript checking. It does not start servers or contact any provider: backend tests use temporary SQLite databases and mocked IGDB, Steam, PlayStation and GOG services. The iOS tests are separate (`just ios-test`, `just ios-uitest`).

## Checking the live APIs

Steam, PlayStation, GOG and IGDB are used through endpoints whose exact shapes were written from documentation and memory, and the unofficial ones change without notice. Each has a probe that calls the real service with your account and prints a PASS / WARN / FAIL checklist, every line naming the module and function that depends on it. Nothing is stored, and tokens, keys and account ids are never printed; `--save DIR` writes the responses with account ids removed (review them before sharing). The exit code is 1 when anything FAILs. [CHANGELOG.md](CHANGELOG.md) lists the assumptions still to be verified.

| Command | Checks |
| --- | --- |
| `just psn-probe --verbose` | Sign-in, played/purchased/trophy lists, and the trophy detail endpoints for a PS5, a PS4 and a cross-gen list (which `npServiceName` works, hidden trophy fields, where `trophyEarnedRate` is, paging). Asks for an NPSSO or reads `$PSN_NPSSO`. |
| `just steam-probe --profile NAME` | Owned games, achievements for a game with and without stats, the private-profile answer, the schema (hidden descriptions, icon hosts against the CSP), global percentages and the wishlist. Or `--steamid ID --key KEY` (or `$STEAM_ID` / `$STEAM_API_KEY`); `--app APPID` (repeatable) picks games to test. |
| `just gog-probe --profile NAME` | `userData.json`, the owned-games pages against `totalProducts`, `isGame` values and the cover image suffix, using the saved sign-in. `--code CODE` tests the code exchange with a fresh login code instead. An expired saved token is **not** refreshed unless `--allow-refresh` is given (GOG may rotate the refresh token, so the saved sign-in could stop working and you would reconnect GOG); run a GOG sync first instead. |
| `just igdb-probe --profile NAME` | That external game source 5 is GOG and its uid is the product id (`--gog-id` to try another), that `game_time_to_beats` is in seconds, and the `date_format` values of upcoming releases. |

Run them after connecting a store for the first time, after upgrading, and whenever a sync starts failing or shows odd data (missing achievements, wrong times, blocked images). The probes live in `backend/probes/` and are not part of the Docker image; run them from a source checkout (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).

## Security

- **No authentication, by design.** A profile separates one person's library from another's, but it is **not** a security boundary: anyone who can reach the app can open any profile. Run it on localhost, a home network, a VPN/tailnet or an internal cluster, never on the open internet.
- Every library, card, status, sync and credential query is scoped to the chosen profile; IDs from another profile return 404.
- API keys, account identifiers and PlayStation and GOG tokens are encrypted at rest (Fernet) with `APP_ENCRYPTION_KEY`, masked in the UI and never returned to the browser.
- IGDB credentials are a Twitch Client ID and Client Secret. IGDB, Steam, PlayStation and GOG data and images are subject to the providers' terms; review them before sharing an install with other people.
