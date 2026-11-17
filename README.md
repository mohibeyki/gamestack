# Backlogg

A private game-library board for one person or a small trusted group (multi-user through your own proxy; the app has no login). Games are canonical IGDB records (IGDB ID is the primary key), shown once on a customizable kanban board. Steam source data lives separately in `steam_library_items`; matching and DLC relationships link back to IGDB.

## Run with Docker Compose

```sh
cp .env.example .env     # set APP_ENCRYPTION_KEY (command inside); optionally IGDB/Steam credentials
docker compose up --build -d
```

Open <http://127.0.0.1:8080>. The port is published on localhost only and data lives in the `backlogg-data` volume. Back up the volume **and** `.env` together: `.env` holds the key that decrypts stored credentials.

Backlogg is private by design and has **no login**. To share it with other people, put an authenticating proxy in front of it and run in multi-user mode, where each identity gets its own board, Steam library and credentials. Kubernetes manifests, a PostgreSQL option and the proxy setup are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Never publish the container port directly.

## Local development

Requires `just`, Python 3, `uv`, and Node/Corepack. From the project root:

```sh
just setup  # first time, or after dependencies change (installs backend/requirements-dev.txt)
just dev
```

No direnv activation is required by these commands. `just dev` applies migrations and runs both servers under a terminal-owned supervisor (not a daemon). Press `Ctrl-C` to stop both, including reload workers. If either server fails, the other is stopped too. Open <http://localhost:5173>; Vite proxies `/api` to `127.0.0.1:8000`. Ports must be free; Vite will not silently select a different port.

For separate terminals, use `just backend` and `just frontend`. Run `just --list` for available commands. The launcher uses Python rather than the unsupported `just --parallel` flag.

## Tests and checks

```sh
just check
```

Includes launcher lifecycle tests with mocked processes, backend tests, frontend tests, and a production build. It does not start dev servers.

Backend tests use temporary SQLite databases and mocked platform services; they do not need credentials. The frontend production build runs TypeScript checking.

## MVP behavior

- One Trello-style board; columns and their order are customizable, as is card order within each column.
- Preliminary columns are seeded as Wishlist, Owned, Playlist, Finished, Completed, Gave up, and Not gonna bother. Use each column’s ••• options to rename inline, move left/right, or delete an empty column. Add new columns inline at the end of the board.
- Equal-height columns scroll independently. Each has a fixed Add game action that selects that column, and search displays visible/total counts without hiding the actual column total.
- Add games by IGDB title search or IGDB ID. A unique board card is created only for an IGDB-verified game. Steam sync adds matched main games to Owned; DLC is nested beneath its parent game.
- Your personal rating is 1–5 stars; IGDB's separate aggregate score remains on its provider scale.
- The Sync tab has credential popups for IGDB and Steam. Secrets are encrypted in SQLite, masked in the UI, and never returned to the browser.
- Press **Sync Steam now** to fetch the library. Confident IGDB links are automatic; unmatched titles can be searched and manually linked. Use “Not a game / hide” to keep an irrelevant source record stored but out of the matching queue.
- Steam data is stored locally, including available playtime and last-played fields. Normal board views use SQLite rather than querying Steam/IGDB.
- A complete Steam response removes app rows no longer owned. Unmatched source rows disappear; verified IGDB games/cards remain without their Steam association. Failed or partial syncs do not remove old rows.
- Multi-user (optional): see Security below and docs/DEPLOYMENT.md.
- No legacy `games.csv` migration is performed. A fresh install starts empty until the user adds games or runs a store sync; the current local database has already been populated from the live Steam sync. Legacy files remain untouched.

## Security / privacy

- No authentication in the app. Single-user mode (default) has one owner; multi-user mode (`USER_HEADER`) trusts an identity header set by your proxy. Read "Protect the identity header" in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): use network isolation and/or `TRUSTED_PROXY_SECRET`, or anyone who can reach the app can impersonate anyone.
- Every board/card/column/sync/credential query is scoped to the requesting user; another user's ids return 404.
- API keys and account identifiers are stored encrypted at rest with Fernet using `APP_ENCRYPTION_KEY`. Keep `.env` private and backed up.
- Steam syncing requires a SteamID64, a Steam Web API key (can be provided once for the whole instance) and publicly visible Steam game details. IGDB credentials are a Twitch Client ID and Client Secret.
- Steam's owned-games API does not reliably enumerate DLC ownership. DLC nested under a game is an IGDB catalog relationship, not proof of Steam ownership.
- IGDB and store data/image retention must follow the providers' terms. Review them before sharing the app with other people.
