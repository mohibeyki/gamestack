# Gamestack

A private game-library board. Games are canonical IGDB records (IGDB ID is the primary key), shown once in a searchable cover-grid library organised by status. Steam source data lives separately in `steam_library_items`; matching and DLC relationships link back to IGDB. Several people can share one install: there is no login, you pick a profile ("Who's playing?") the first time and the browser remembers it and each profile has its own library and connections.

## Run with Docker Compose

```sh
cp .env.example .env     # set APP_ENCRYPTION_KEY (command inside); optionally IGDB/Steam credentials
docker compose up --build -d
```

Open <http://127.0.0.1:8080>. The port is published on localhost only and data lives in the `gamestack-data` volume. Back up the volume **and** `.env` together: `.env` holds the key that decrypts stored credentials.

Gamestack is private by design and has **no login**: open it and pick (or create) a profile. Kubernetes manifests, a PostgreSQL option and how profiles work are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Keep it on a private network.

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

- The library is a cover grid with one tab per status, plus an All tab. Each tab shows its count; search and filters update those counts so you can see where a match lives.
- Seeded statuses are Wishlist, Owned, Playlist, Finished, Completed, Gave up, and Not gonna bother. Use the settings button beside the tabs to rename, reorder, add or delete (empty) statuses.
- Search by title, filter (Unplayed, Steam, Rated, Has DLC), sort (your order, title, most or recently played, release, your rating), and switch between large and compact covers. Long lists load 60 games at a time. Your tab, sort and cover size are remembered per browser.
- Move a game with the Move button on its cover, or drag it onto a status tab. Add game selects the status you are viewing.
- Add games by IGDB title search or IGDB ID. A unique board card is created only for an IGDB-verified game. Steam sync adds matched main games to Owned; DLC is nested beneath its parent game.
- Your personal rating is 1–5 stars; IGDB's separate aggregate score remains on its provider scale.
- The Sync tab has credential popups for IGDB and Steam. Secrets are encrypted in SQLite, masked in the UI, and never returned to the browser.
- Press **Sync Steam now** to fetch the library. Confident IGDB links are automatic; unmatched titles can be searched and manually linked. Use “Not a game / hide” to keep an irrelevant source record stored but out of the matching queue.
- **PlayStation sync** (Sync tab, Connect PlayStation): imports three lists from PSN and merges them into one item per game: games you own (PS Plus monthly games you have played, or earned trophies in, are added with a "PS Plus" label; unplayed claims stay out of the library until you start them), games you have played on PS4/PS5 with playtime, and your trophy list, which also covers PS3 and Vita. Trophy progress shows on each cover, and a platinum earns a badge; a newly matched game with a platinum (or 100%) lands in Completed instead of Owned. Matching tries, in order: PlayStation Store IDs linked in IGDB, an IGDB search limited to PlayStation platforms (including alternative names, with edition suffixes such as "Deluxe Edition" stripped), then an exact title. Apps, demos, betas and themes (Spotify, "FIFA 16 DEMO", …) are recognised and left out. Anything left is listed under Unmatched titles with suggested IGDB matches to pick from. If one list fails (Sony changes these APIs without notice) the others still sync, and the run notes which list was skipped.

  To connect, sign in at playstation.com in your browser, then open https://ca.account.sony.com/api/v1/ssocookie and paste the `npsso` value (or the whole JSON) into the connect dialog. The NPSSO is exchanged once and never stored; only the resulting access/refresh tokens are kept, encrypted. The sign-in expires after roughly two months; the library then shows a banner with a Reconnect link. To check that your account works with the unofficial API before syncing, run `just psn-probe --verbose` (add `--save DIR` to write scrubbed sample responses).
- Steam data is stored locally, including available playtime and last-played fields. Normal library views use SQLite rather than querying Steam/IGDB.
- Automatic sync: when you open the app, any connected store (Steam, PlayStation) last synced more than 24 hours ago is synced again in the background. The library shows "Updating from Steam…" while it runs and reloads when it finishes. Set `AUTO_SYNC_HOURS` to change the interval, or `0` to turn it off.
- A complete Steam response removes app rows no longer owned. Unmatched source rows disappear; verified IGDB games/cards remain without their Steam association. Failed or partial syncs do not remove old rows.
- Profiles: pick "Who's playing?" once and this browser opens straight into it next time; click your profile at the bottom of the sidebar to switch. Add, rename or delete profiles from the picker.
- No legacy `games.csv` migration is performed. A fresh install starts empty until the user adds games or runs a store sync; the current local database has already been populated from the live Steam sync. Legacy files remain untouched.

## Security / privacy

- No authentication, by design. A profile separates one person's library and connections from another's, but it is **not** a security boundary: anyone who can reach the app can open any profile. Run it on localhost, a home network, a VPN/tailnet or an internal cluster, never on the open internet. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
- Every library/card/status/sync/credential query is scoped to the chosen profile; ids from another profile return 404.
- API keys and account identifiers are stored encrypted at rest with Fernet using `APP_ENCRYPTION_KEY`. Keep `.env` private and backed up.
- Steam syncing requires a SteamID64, a Steam Web API key (can be provided once for the whole instance) and publicly visible Steam game details. IGDB credentials are a Twitch Client ID and Client Secret.
- Steam's owned-games API does not reliably enumerate DLC ownership. DLC nested under a game is an IGDB catalog relationship, not proof of Steam ownership.
- IGDB and store data/image retention must follow the providers' terms. Review them before sharing the app with other people.
