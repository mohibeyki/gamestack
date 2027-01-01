# Gamestack

A self-hosted game backlog that helps you actually finish games. Every game is an [IGDB](https://www.igdb.com) record in a cover grid organised by status. Steam, PlayStation, GOG, Nintendo and Xbox libraries sync in with playtime, achievements and platinums, and the Progress page turns your backlog into goals, per-game targets and badges. It comes as a web app and a native iOS/iPadOS/Mac app, with a JSON API underneath.

Several people can share one install: everyone signs in with Discord, Steam or Xbox (open sign-up, or by invite only), and each account has its own library (see [Security](docs/DEPLOYMENT.md#security)).

## Features

- Cover grid with custom statuses, search, filters, sorting, drag and drop, bulk move and undo
- Steam, PlayStation, GOG, Nintendo and Xbox sync with automatic IGDB matching, a Steam wishlist import and an unmatched-titles queue
- Achievements and trophies per game, with rarity, plus Platinum / 100% badges
- Progress: yearly goals, targets (Beat it or 100% it), quick wins, "gone cold" games, backlog hours and badges
- Stats, playtime history and a year in review; an Upcoming page for releases
- What to play next: a few games from your library, each with a reason
- Wishlist deals: Steam prices, an On sale list and your own target price
- IGDB time to beat, and JSON/CSV export and CSV import
- Accounts, each with its own library and store connections

See [docs/FEATURES.md](docs/FEATURES.md) for the details.

## Quick start (Docker Compose)

```sh
git clone https://github.com/mohibeyki/gamestack.git && cd gamestack
cp .env.example .env
docker compose run --rm --no-deps --entrypoint python gamestack -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste the printed key into .env as APP_ENCRYPTION_KEY=...
docker compose up -d
```

Open <http://127.0.0.1:8080>. IGDB needs a Twitch Client ID and Secret, and Steam sync a Steam Web API key: set `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` and `STEAM_API_KEY` in `.env` once for the whole server. Compose runs the app and its PostgreSQL database. Back up the database together with `.env` (`just backup`). Coming from an older SQLite install: [Moving from SQLite](docs/DEPLOYMENT.md#moving-from-sqlite). To update: `git pull && docker compose up --build -d`.

## Local development

Requires `just`, Docker (for the PostgreSQL container), Python 3, `uv` and Node with Corepack.

```sh
just setup   # first time, or after dependencies change
just dev     # PostgreSQL container, migrations, backend and frontend; open http://localhost:5173
just check   # backend, frontend and launcher tests, plus a production build
```

The iOS app lives in `ios/` (`just ios-build`, `just ios-test`).

## Connect a model or the command line

A model or the `gamestack` command can read your library and, when you allow it, change it. You approve each one in the browser, with "Read only" or "Read and change", and you can revoke it under Settings, Connected apps. The address is your server plus `/mcp`, for example `https://gamestack.biook.me/mcp`.

- **claude.ai and Claude Desktop:** in Settings, Connectors, add a custom connector with that address. The server must be reachable over HTTPS.
- **Claude Code:** `claude mcp add --transport http gamestack https://gamestack.biook.me/mcp`, then run `/mcp` to sign in.
- **Command line** (Python 3.11 or newer):

```sh
uv tool install "git+https://github.com/mohibeyki/gamestack#subdirectory=cli"
gamestack login                  # --server URL for another server, --read-only for read access
gamestack status
gamestack ls hades
gamestack ls --backlog       # --all for every game
gamestack show "Hades II"
gamestack move hades ii playing
gamestack rate celeste 5
gamestack note "hades ii" "so good"
gamestack suggest            # what to play next; also --hours 10, --store steam, --more 1
gamestack next
gamestack next add hades ii --first    # also: next remove GAME, next clear
gamestack --help
```

Each command changes one game. All words of the name (or its id) name that game, so quotes are not needed, except for `note`: there the name is the first word, or quoted. Case, accents and punctuation do not matter. An exact name wins, then an id, then the start of a name, then part of a name. When several games match, `gamestack` lists them and changes nothing. A status with spaces needs quotes (`"gave up"`).

`gamestack` uses `https://gamestack.biook.me` unless you give `--server` or set `GAMESTACK_SERVER`; it remembers the server you signed in to. The sign-in is kept in the system keychain. On a machine without one, set `GAMESTACK_TOKEN_FILE` to a file path; the file is readable only by you. To sign in on a machine without a browser, connect to it with `ssh -L 8765:127.0.0.1:8765 you@machine`, run `gamestack login --port 8765` there and open the printed address on your own computer.

## Documentation

- [docs/FEATURES.md](docs/FEATURES.md): what the app does, store by store
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): configuration, Vercel and Neon, Docker, PostgreSQL, backups, security
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): local setup, tests, live API probes
- [docs/API.md](docs/API.md): the HTTP API
- [ios/README.md](ios/README.md): the iOS, iPad and Mac app
- [CHANGELOG.md](CHANGELOG.md)

## Security

Every API call needs a sign-in (Discord, Steam or Xbox) from an account, and each library belongs to its account. Serve it over HTTPS if it is reachable beyond your own machine. Saved store credentials are encrypted at rest with `APP_ENCRYPTION_KEY`. Details: [Security](docs/DEPLOYMENT.md#security).

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).
