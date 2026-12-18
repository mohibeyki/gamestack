# Development

From a source checkout. For the iOS app see [../ios/README.md](../ios/README.md).

## Local development

Requires `just`, Docker (it runs PostgreSQL), Python 3, `uv` and Node with Corepack. From the project root:

```sh
just setup  # first time, or after dependencies change
just dev
```

`just dev` starts the PostgreSQL container (`docker compose up -d --wait db`, on `127.0.0.1:5433`; it stops with a clear message when Docker is not running), applies migrations and runs the backend and frontend together in the foreground; `Ctrl-C` stops both, and if either fails the other is stopped too. Open <http://localhost:5173>; Vite proxies `/api` to `127.0.0.1:8000`. Both dev commands run the API with `GAMESTACK_AUTH=none` (no sign-in, one library: the lowest-id profile, created on first use; the API only listens on loopback) unless `GAMESTACK_AUTH` is set in your shell or `.env`, and with `GAMESTACK_COOKIE_SECURE=false` unless that is set. To use the real sign-in, set `GAMESTACK_AUTH=accounts` with `GAMESTACK_PUBLIC_ORIGIN=http://localhost:5173` and `GAMESTACK_ADMINS=steam:<your SteamID64>` (sign-up is open by default; `GAMESTACK_SIGNUP=invite` closes it) (and, for Discord or Xbox, their client id and secret and the redirect `http://localhost:5173/api/auth/<discord|xbox>/callback` registered in your Discord application or Azure app; see [DEPLOYMENT.md](DEPLOYMENT.md#sign-in-and-accounts)) in the shell or `.env`; Steam sign-in needs no registration. The Vite proxy passes the `localhost:5173` host through, which the host check allows. `just claim discord:<id>` (or `steam:<id>`; a bare number is a Discord id; `--profile ID` picks one when several are unowned) gives a library that predates accounts to an account. Both ports must be free. The development `DATABASE_URL` is the default (`postgresql+psycopg://gamestack:gamestack@127.0.0.1:5433/gamestack`, also in `.env.example`). Coming from the old SQLite file `data/gamestack.db`: see [Moving from SQLite](DEPLOYMENT.md#moving-from-sqlite). For separate terminals use `just backend` (starts the database and applies migrations first); `just db` starts the database alone and `just frontend`; `just migrate` applies migrations alone, and `just --list` shows every command.

## Tests and checks

```sh
just check
```

Starts the database if needed (`just db`), then runs the launcher tests, backend tests (ruff and pytest), frontend tests (vitest) and a production build with TypeScript checking. It does not start servers or contact any provider: backend tests use PostgreSQL and mocked Discord, Steam (Web API and OpenID), Xbox, IGDB, PlayStation, GOG and Nintendo services (`httpx.MockTransport`); the suite runs in `GAMESTACK_AUTH=none` and `tests/test_auth.py` and `tests/test_accounts.py` switch accounts mode on. The iOS tests are separate (`just ios-test`, `just ios-uitest`).

The backend tests run on PostgreSQL only: the compose server by default, in its own `gamestack_test` database (created when missing, never your development database), or the server in `TEST_DATABASE_URL` (CI uses a service container). Each run creates its own schema in that server and drops it at the end, so it never touches your development tables. Each test starts with empty tables (`TRUNCATE ... RESTART IDENTITY`).

```sh
TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/gamestack_test just test
```

`tests/test_migrations.py` runs the migrations from 0001 to head on PostgreSQL. `tests/test_postgres.py` tests the one-time SQLite copy (`just migrate-to-postgres FILE`, see [DEPLOYMENT.md](DEPLOYMENT.md#moving-from-sqlite)), the only code that still reads SQLite.

## Python dependencies

`backend/requirements.txt` lists the direct dependencies with version ranges. the root `requirements.txt` is the hashed, fully pinned set generated from it; the Docker image and Vercel install only from it (`pip install --require-hashes`), and CI runs `pip-audit` against it. Refresh it after changing `requirements.txt`, or to pick up newer releases:

```sh
just lock                     # re-resolve within the ranges, keeping current pins where possible
just lock --upgrade           # move every pin to the newest allowed release
```

Commit the changed lock, then run `just check`. The lock is resolved for Python 3.14 (the image's version) and all platforms.

## Checking the live APIs

Steam, PlayStation, GOG, Xbox and IGDB are used through endpoints whose exact shapes were written from documentation and memory, and the unofficial ones change without notice. Each has a probe that calls the real service with your account and prints a PASS / WARN / FAIL checklist, every line naming the module and function that depends on it. Nothing is stored, and tokens, keys and account ids are never printed; `--save DIR` writes the responses with account ids removed (review them before sharing). The exit code is 1 when anything FAILs. [CHANGELOG.md](../CHANGELOG.md) lists the assumptions still to be verified.

| Command | Checks |
| --- | --- |
| `just psn-probe --verbose` | Sign-in, played/purchased/trophy lists, and the trophy detail endpoints for a PS5, a PS4 and a cross-gen list (which `npServiceName` works, hidden trophy fields, where `trophyEarnedRate` is, paging). Asks for an NPSSO or reads `$PSN_NPSSO`. |
| `just steam-probe --profile ID` | Owned games, achievements for a game with and without stats, the private-profile answer, the schema (hidden descriptions, icon hosts against the CSP), global percentages and the wishlist. Or `--steamid ID --key KEY` (the key defaults to `$STEAM_API_KEY`); `--app APPID` (repeatable) picks games to test. |
| `just gog-probe --profile ID` | `userData.json`, the owned-games pages against `totalProducts`, `isGame` values and the cover image suffix, using the saved sign-in. `--code CODE` tests the code exchange with a fresh login code instead. An expired saved token is **not** refreshed unless `--allow-refresh` is given (GOG may rotate the refresh token, so the saved sign-in could stop working and you would reconnect GOG); run a GOG sync first instead. |
| `just xbox-probe` | Sign-in with your Azure app (`XBOX_CLIENT_ID` and `XBOX_CLIENT_SECRET` from `.env`): prints a login URL, you sign in and paste the address the browser lands on (read hidden, never printed). Then it checks the code exchange, the refresh, the Xbox and XSTS tokens, the title history, one title's achievements (`--title ID`), a playtime sample and the image hosts against the CSP. `--redirect-uri URI` must match one registered in Azure (default `http://localhost:5173/api/auth/xbox/callback`). Tokens, xuid, user hash and gamertag are never printed. |
| `just igdb-probe` | That external game source 5 is GOG and its uid is the product id (`--gog-id` to try another), that `game_time_to_beats` is in seconds, and the `date_format` values of upcoming releases. |

The probes and `just import-csv` take the library's profile id (`--profile ID`: the `id` in the `profiles` table, `1` for a single-user install; a wrong id lists the existing ones). Run them after connecting a store for the first time, after upgrading, and whenever a sync starts failing or shows odd data (missing achievements, wrong times, blocked images). The probes live in `backend/probes/` and are not part of the Docker image; run them from a source checkout (see [DEPLOYMENT.md](DEPLOYMENT.md)).
