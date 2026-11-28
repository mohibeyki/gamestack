# Gamestack

A self-hosted game backlog that helps you actually finish games. Every game is an [IGDB](https://www.igdb.com) record in a cover grid organised by status. Steam, PlayStation and GOG libraries sync in with playtime, achievements and platinums, and the Progress page turns your backlog into goals, per-game targets and badges. It comes as a web app and a native iOS/iPadOS/Mac app, with a JSON API underneath.

Several people can share one install: everyone signs in with Discord or Steam (only accounts you allow, or invite), and each account has its own profiles (see [Security](docs/DEPLOYMENT.md#security)).

## Features

- Cover grid with custom statuses, search, filters, sorting, drag and drop, bulk move and undo
- Steam, PlayStation and GOG sync with automatic IGDB matching, a Steam wishlist import and an unmatched-titles queue
- Achievements and trophies per game, with rarity, plus Platinum / 100% badges
- Progress: yearly goals, targets (Beat it or 100% it), quick wins, "gone cold" games, backlog hours and badges
- Stats, playtime history and a year in review; an Upcoming page for releases
- IGDB time to beat, "Pick for me", and JSON/CSV export and CSV import
- Multiple profiles, each with its own library and store connections

See [docs/FEATURES.md](docs/FEATURES.md) for the details.

## Quick start (Docker Compose)

```sh
git clone https://github.com/mohibeyki/gamestack.git && cd gamestack
cp .env.example .env
docker compose run --rm --no-deps --entrypoint python gamestack -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste the printed key into .env as APP_ENCRYPTION_KEY=...
docker compose up -d
```

Open <http://127.0.0.1:8080>. IGDB needs a Twitch Client ID and Secret (set `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` in `.env`, or per profile on the Sync page). Back up the database together with `.env` (`just backup-docker`). To update: `git pull && docker compose up --build -d`.

## Local development

Requires `just`, Python 3, `uv` and Node with Corepack.

```sh
just setup   # first time, or after dependencies change
just dev     # migrations, backend and frontend; open http://localhost:5173
just check   # backend, frontend and launcher tests, plus a production build
```

The iOS app lives in `ios/` (`just ios-build`, `just ios-test`).

## Documentation

- [docs/FEATURES.md](docs/FEATURES.md): what the app does, store by store
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): configuration, Docker, Kubernetes, backups, security
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): local setup, tests, live API probes
- [docs/API.md](docs/API.md): the HTTP API
- [ios/README.md](ios/README.md): the iOS, iPad and Mac app
- [CHANGELOG.md](CHANGELOG.md)

## Security

Every API call needs a sign-in (Discord or Steam) from an account you allowed or invited, and profiles belong to the account that made them. Serve it over HTTPS if it is reachable beyond your own machine. Saved store credentials are encrypted at rest with `APP_ENCRYPTION_KEY`. Details: [Security](docs/DEPLOYMENT.md#security).

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).
