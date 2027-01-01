# Deploying Gamestack

Gamestack has its own **accounts**. People sign in with **Discord**, **Steam** and/or **Xbox** (an account can link several and sign in with any). Every API call needs a session, and each account has one library of its own and sees nothing of anyone else's. Sign-up is open by default (anyone can create an account with Discord, Steam or Xbox); `GAMESTACK_SIGNUP=invite` closes it to people with an invite link. It is meant for a handful of people. It runs on Vercel (Hobby) with a Neon database, or in Docker Compose. Serve it over HTTPS if it is reachable beyond your own machine.

## Sign-in and accounts

* **Public origin (required).** Set `GAMESTACK_PUBLIC_ORIGIN` to the address people open Gamestack at (`https://games.example.com`, no path; for Compose on one machine `http://localhost:8080`). It is the Steam sign-in realm and return URL, the base of Discord's redirect and of invite links.
* **Steam (always available, nothing to set up).** Sign-in uses Steam's OpenID 2.0, so there is no registration, key or secret. Steam is sent the realm `<GAMESTACK_PUBLIC_ORIGIN>` and the return URL `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/steam/callback`, so the origin must be the address your browser really uses. Gamestack stores only the SteamID64, plus the persona name and avatar if a Steam Web API key is configured (`STEAM_API_KEY`, the same optional key that is used for syncing; without it the SteamID is shown as the name). The sign-in callback is checked (endpoint, return URL, claimed id) and then verified with Steam itself, and each assertion works once.
* **Discord (optional).** Create an application at <https://discord.com/developers/applications>. Under OAuth2, add the redirect `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/discord/callback` (for example `https://games.example.com/api/auth/discord/callback`; for Compose on one machine `http://localhost:8080/api/auth/discord/callback`). Copy the client id and secret into `DISCORD_CLIENT_ID` and `DISCORD_CLIENT_SECRET`; Discord sign-in is on when both are set (setting only one stops the server starting). Only the `identify` scope is requested; Gamestack stores your Discord id, name and avatar hash, never the Discord token.
* **Who can create an account.** `GAMESTACK_SIGNUP` is `open` (the default: any Discord, Steam or Xbox identity that is not linked yet creates an account when it signs in) or `invite` (only someone holding a valid unused invite does; **`GAMESTACK_SIGNUP=invite` closes registration**). Existing accounts always sign in with their linked identities in both modes. Open sign-up is bounded by the sign-in rate limits; each new account gets one empty library.
* **Xbox (optional).** One Microsoft app serves the whole server. In the Azure portal open Microsoft Entra ID > App registrations > New registration. Name it, choose **Personal Microsoft accounts only** as the account type, and add a **Web** redirect URI `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/xbox/callback` (production: `https://gamestack.biook.me/api/auth/xbox/callback`; development: `http://localhost:5173/api/auth/xbox/callback`; one app can hold both). Under Certificates & secrets create a client secret and copy its **value** (not its id). The app needs no extra API permissions: the sign-in asks for `Xboxlive.signin` and `Xboxlive.offline_access` when a user consents. Put the Application (client) ID in `XBOX_CLIENT_ID` and the secret in `XBOX_CLIENT_SECRET`; Xbox is on when both are set (only one stops the server starting). Xbox is both a sign-in method and a store: Gamestack keeps the Xbox identity (xuid, gamertag) and the Microsoft tokens, encrypted with `APP_ENCRYPTION_KEY`, to sync. If a refresh is refused, the Account and Sync pages ask the user to reconnect (sign in with Xbox again from Account). Microsoft ends a refresh token after about 90 days without use, which the automatic sync prevents. Accounts that Xbox Live refuses (no Xbox profile, unsupported country, missing age verification, child account) get a message that says why. Register only the two redirect URIs above: one for production and one for development.
* **Admins.** `GAMESTACK_ADMINS` is a comma-separated list of `discord:<user id>`, `steam:<17-digit SteamID64>` and `xbox:<xuid>` entries (Discord: Settings > Advanced > Developer Mode, then right-click a user > Copy User ID; Steam: your SteamID64 from the client's account details or any SteamID lookup site). An account is an admin when any identity linked to it is listed; this is checked on every request, so editing the variable and restarting is enough. Nobody is an admin by default, and neither the first account nor `claim` grants admin. A malformed entry stops the server starting.
* **Invites** (only useful with `GAMESTACK_SIGNUP=invite`). An admin opens Account (click your name in the header), then Invites, and creates a link such as `https://games.example.com/invite/<token>`. Whoever opens it sees the sign-in screen, and signing in with Discord, Steam or Xbox creates their account and uses up the invite (single use; it expires after 7 days by default, up to 30; the link is shown once and only its SHA-256 is stored). Admins can revoke an invite at any time.
* **Cutting someone off.** Sign-up mode only decides who may *create* an account; an account can always sign in with any provider linked to it. To cut someone off, an admin deletes the account: `DELETE /api/admin/users/<id>` (list ids with `GET /api/admin/users`; see [API.md](API.md)). That removes their sessions, linked sign-ins and library with everything in it.
* **Linking.** Signed in, open Account to link the other provider (or unlink one; the last sign-in method cannot be removed). An identity that already belongs to another account is refused, and accounts are never merged. Linking or signing in with Steam also sets the SteamID of your library's Steam connection (the Web API key is the server's `STEAM_API_KEY`, never yours), and unlinking Steam disconnects it. Linking Steam or Xbox, like signing in with any provider, starts a sync of the stores that are due; the store you just linked syncs at once, even if it ran recently (see `AUTO_SYNC_HOURS`).
* **One account, one library.** The library, ratings and notes, Steam, PlayStation, GOG, Nintendo and Xbox data, sync history and saved store connections belong to the account; IGDB metadata is shared. The IGDB credentials and the Steam Web API key are not per account: they are server settings. There is no profile picker. Account (click your name in the header) lets you change your display name (it also names your exports) and **delete your account**, which removes your library and everything in it, your sessions and linked sign-ins, after you type your display name to confirm. An admin can also delete an account, but not their own that way. Internally the library is still a `profiles` row with one per user (`profile_id` columns everywhere), and one without an owner can be claimed (below).
* **Sessions** last 30 days from the last use. The cookie `gamestack_session` is `HttpOnly`, `SameSite=Lax` and `Secure`; the database stores only a SHA-256 of its token. **Sign out** in the header deletes the session.
* **Plain http.** Browsers drop `Secure` cookies on plain-http addresses other than `localhost` (Safari even there). If you reach Gamestack over `http://` on a LAN, set `GAMESTACK_COOKIE_SECURE=false`; prefer HTTPS.
* **Hosts.** Requests whose `Host` is not in `GAMESTACK_ALLOWED_HOSTS` are refused (this stops DNS-rebinding attacks). The default is `localhost,127.0.0.1,::1`; the hosts of `GAMESTACK_PUBLIC_ORIGIN` and `DISCORD_REDIRECT_URI` are added automatically. **If you reach the app by a LAN name or IP, or through a reverse proxy, list that name.** A reverse proxy should pass the original `Host` header (or else set `GAMESTACK_PUBLIC_ORIGIN` so the cross-origin write check still recognises your address).

### Upgrading an existing install (accounts arrive)

Libraries made before accounts existed have no owner, and **while sign-in is on nobody can open them**. After upgrading:

1. Set `GAMESTACK_PUBLIC_ORIGIN` and put your own identity in `GAMESTACK_ADMINS` (and the Discord variables if you use Discord, with the redirect `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/discord/callback`), then start the new version (migrations run on start; a backup `gamestack.db.bak-<revision>` is written first). If you used the unreleased sign-in builds and the database was left at revision 0020 or 0021, restore the matching `.bak-<revision>` backup instead of upgrading it. If one account owns several profiles the upgrade stops and names their ids; delete the ones you do not want, or set their `user_id` to NULL so they can be claimed, then start again.
2. Give your old library to your account (a bare number means a Discord id):

   ```sh
   just claim discord:<your_discord_id>                           # or steam:<your_steamid64>; source checkout
   docker compose exec gamestack python -m app.claim discord:<your_discord_id>   # Compose
   ```

   With exactly one unowned profile that is all; with several, the command lists them (id, number of games, last activity) and you pick one with `--profile ID`. It creates the account if needed. If you already signed in, your account has an empty library made at that first sign-in, and the claim replaces it; if that library has games the command refuses and changes nothing. It never grants admin; that is what `GAMESTACK_ADMINS` is for. Other unowned profiles stay as they are until someone claims them.
3. Sign in. Everyone else who signs up (or, with `GAMESTACK_SIGNUP=invite`, holds an invite) gets their own empty library at sign-up.

The iOS app still sends the removed `X-Gamestack-Profile` header and uses the removed `/profiles` routes (and has no sign-in), so it needs an update before it works again.

### Local development without sign-in

`GAMESTACK_AUTH=none` skips sign-in and uses one library, the lowest-id profile (created on first use). The server **refuses to start** unless every allowed host is loopback (`localhost`, `127.0.0.1`, `::1`), and the container requires `accounts`. `just dev` and `just backend` default to `none` (they listen on 127.0.0.1) unless `GAMESTACK_AUTH` is already set in your shell; run `GAMESTACK_AUTH=accounts just dev` with `GAMESTACK_PUBLIC_ORIGIN=http://localhost:5173`, `GAMESTACK_ADMINS` and `GAMESTACK_COOKIE_SECURE=false` (plus the Discord variables and a `http://localhost:5173/api/auth/discord/callback` redirect registered in Discord if you want Discord) to try the sign-in. The iOS app has no sign-in yet: it only works against a server in `none` mode on loopback (for example `GAMESTACK_AUTH=none just ios-uitest-backend`), so it cannot be used with a protected install until it is updated.

## Configuration

Settings come from environment variables (or `.env`); see `.env.example`.

| Variable | Purpose |
|---|---|
| `APP_ENCRYPTION_KEY` | **Required.** Encrypts saved connections in the database. Back it up with the database. The server (and the Docker image) **will not start** without a valid key. It may be a comma-separated list for rotation: the first key encrypts, every key decrypts (see [Rotating the encryption key](#rotating-the-encryption-key)). A key that differs from the one the data was saved with makes reading credentials fail with a clear `503`. |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` | The Twitch application behind IGDB, for the whole server (game search, adding games, matching, time to beat). Never entered or stored per account. Without them game search and syncing are off: admins see "Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env" on the Sync page, other users "Game search is not set up on this server yet". The Twitch token is cached in the server process (it is fetched again after a restart). |
| `STEAM_API_KEY` | The Steam Web API key, for the whole server. Steam sync needs it; the account that is synced is the one each user linked (Account page) or signed in with. It also gives Steam sign-in a persona name and avatar. Without it Steam sync is off, with the same admin and user messages. |
| `GAMESTACK_PUBLIC_ORIGIN` | **Required** with sign-in. The address people open the app at (`https://games.example.com`, no path): the Steam realm and return URL, the base of invite links and of Discord's redirect. Its host is allowed automatically and it is trusted by the cross-origin write check. |
| `GAMESTACK_ADMINS` | Comma-separated `discord:<id>` / `steam:<17-digit id>` entries; an account with a listed linked identity is an admin. Put your own here. Empty means no admins. |
| `GAMESTACK_SIGNUP` | `open` (default) or `invite`. `invite` closes registration to people without an invite link. |
| `XBOX_CLIENT_ID`, `XBOX_CLIENT_SECRET` | Optional: Xbox sign-in and sync are offered when both are set. From your Azure app registration (see Xbox above). Without them the Account and Sync pages say Xbox is not set up (admins see which variables to set). The secret is never logged or sent to the browser. |
| `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | Optional: Discord sign-in is offered when both are set. From your Discord application. The secret is never logged or sent to the browser. |
| `DISCORD_REDIRECT_URI` | Defaults to `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/discord/callback`; must be registered with Discord exactly. |
| `GAMESTACK_ALLOWED_HOSTS` | Host names accepted in the `Host` header; default `localhost,127.0.0.1,::1`. |
| `GAMESTACK_COOKIE_SECURE` | Default `true`. `false` only for plain-http use. |
| `GAMESTACK_AUTH` | `accounts` (default; `discord` is accepted as the old name) or `none` (loopback development only, see above). |
| `DATABASE_URL` | `postgresql+psycopg://user:password@host:5432/dbname` (`postgresql://` is accepted too); anything else is rejected at start. The default is the development database of `docker-compose.yml`, `postgresql+psycopg://gamestack:gamestack@127.0.0.1:5433/gamestack`. `docker-compose.yml` sets it for the app container itself; on Vercel it is the Neon pooled URL (see [Vercel and Neon](#vercel-and-neon)). The image has no default and refuses to start without it. |
| `POSTGRES_PASSWORD` | Compose only. The password of the `gamestack` user of the `db` service and in the app's `DATABASE_URL`; default `gamestack`. Set it (letters and digits) in `.env` before the first start of a real install: the database keeps the password it was created with. For development keep the default, which `DATABASE_URL` matches. |
| `CORS_ORIGINS` | Only needed if a different web origin calls the API (the bundled UI is same-origin). Exact origins only; `*` is refused at start. |
| `GAMESTACK_HSTS` | Default `false`. `Strict-Transport-Security` is always sent on requests that arrive as https (directly, or through a proxy uvicorn trusts via `--proxy-headers`, which the image enables for loopback proxies; see `FORWARDED_ALLOW_IPS`). Set `true` to send it always, e.g. when TLS ends at a proxy uvicorn does not trust. |
| `LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING`, `ERROR` or `CRITICAL`. Logs carry timestamps and never contain tokens or credentials. Each finished or paused sync phase logs its store, name, seconds and item count. |
| `ENABLE_DOCS` | `true` serves `/docs` and `/openapi.json` (off by default). |
| `AUTO_SYNC_HOURS` | Any request by an account, and every sign-in or linking of Discord, Steam or Xbox, queues a sync of each connected store (Steam, PlayStation, GOG, Nintendo, Xbox) whose last sync started longer ago than this, when the server has IGDB credentials; a connection that needs reconnecting is skipped. A store you just linked syncs at once. The open page runs queued syncs in steps (`POST /api/v1/sync/step`); with the page closed they wait. Default `24`, `0` turns it off. Failed syncs count, so a broken connection is retried once per interval, not on every request. |
| `STORE_COUNTRY` | Two-letter country of the Steam store that Wishlist prices are read from; default `US`. After a change, old prices are hidden until the next check, and the lowest price seen starts again. The check runs in `POST /api/v1/internal/refresh-upcoming`: Vercel calls it on a schedule; on your own server call it yourself (for example from cron, every 6 hours) with `CRON_SECRET`. |
| `IGDB_CACHE_TTL_HOURS` | How long IGDB search results are cached; default `168`. |
| `FRONTEND_DIST` | Folder of the built web app that the API serves; the image sets it up, a source checkout uses `frontend/dist`. |
| `IGDB_BASE_URL`, `TWITCH_TOKEN_URL`, `STEAM_API_URL`, `PSN_AUTH_URL`, `PSN_API_URL`, `PSN_GRAPHQL_URL`, `PSN_PROFILE_URL`, `GOG_AUTH_URL`, `GOG_EMBED_URL` | Provider endpoints. The defaults are the real services; override only for tests or a proxy. |
| `GAMESTACK_BIND`, `GAMESTACK_PORT` | Used by Compose, see below. |

A SteamID64 and PlayStation and GOG sign-ins are personal and never shared between accounts; credentials are stored per account.

**PlayStation.** There is nothing to configure on the server (the endpoint overrides above exist for tests). Each account connects its own in the Sync tab by pasting an NPSSO token (sign in at playstation.com, then open https://ca.account.sony.com/api/v1/ssocookie). The NPSSO and the access and refresh tokens are stored encrypted with `APP_ENCRYPTION_KEY`. The NPSSO is a full Sony session cookie; it is used only to renew the sign-in (the refresh token lasts 10 days), is never returned by the API and is removed on Disconnect or when Sony rejects it. Losing or changing that key means reconnecting. This relies on Sony's unofficial API, which can change or break without notice. The NPSSO lasts about two months; the library then shows a Reconnect banner, and you connect again with a fresh NPSSO. PlayStation cover and trophy images load from `image.api.playstation.com` and `*.playstation.net`, which the Content-Security-Policy allows.

**GOG.** There is nothing to configure on the server (the endpoint overrides above exist for tests). Each account connects its own in the Sync tab by signing in on GOG's page and pasting the code or redirect URL. The code is used once and discarded; only the access and refresh tokens (and GOG user id) are stored, encrypted with `APP_ENCRYPTION_KEY`, so losing or changing that key means reconnecting. GOG documents no refresh-token lifetime; if a refresh is rejected the library shows a Reconnect banner. This relies on GOG's unofficial Galaxy endpoints, which can change or break without notice. GOG cover images load from `*.gog.com` and `images.gog-statics.com`, which the Content-Security-Policy allows.

To diagnose PSN problems, run the probe from a source checkout (`just psn-probe --verbose`, the probes are not in the image; it asks for an NPSSO, or reads `$PSN_NPSSO`). It signs in, calls each endpoint and prints counts and a sample, never tokens. `--save DIR` writes the responses with account ids removed; review them before sharing.

The other integrations have probes too: `just steam-probe --profile ID`, `just gog-probe --profile ID` and `just igdb-probe` (the profile id is the library's row in the `profiles` table; the Steam and GOG probes read its saved connection from the database, so point `DATABASE_URL` at a copy of yours; the IGDB probe uses `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` from the environment). Use them when achievements are missing, GOG matches nothing, time-to-beat values look wrong or store images are blocked (see [DEVELOPMENT.md](DEVELOPMENT.md#checking-the-live-apis); CHANGELOG, "Needs live verification"). They store nothing and print no secrets.

## Vercel and Neon

Production runs as one Vercel Function (`server.py`, region `pdx1`) that serves the API and the web app, with a Neon database in `aws-us-west-2`. `vercel.json` sets the build, the region, the 300 second limit and the files left out of the function. The open page drives syncs, and housekeeping runs as part of normal requests. One scheduled job exists: a Vercel Schedule in `vercel.json` (`17 */6 * * *`) calls `POST /api/v1/internal/refresh-upcoming` so the Upcoming tab never waits on a cold IGDB poll. Vercel Hobby allows Schedules (beta) every 15 minutes at most, while the older Cron Jobs only run once a day. It needs the `CRON_SECRET` variable below, and no GitHub secret.

**One-time setup**

1. Create a Neon project in `aws-us-west-2` (Postgres 17). Note the pooled URL (host has `-pooler`) and the direct URL.
2. Import the repository in Vercel (Hobby). `vercel.json` sets the framework to FastAPI. Add Neon through the Vercel Marketplace, or paste the URLs yourself.
3. Set these variables for **Production only**. Preview builds then never reach the production database.

| Variable | Value |
|---|---|
| `DATABASE_URL` | The Neon **pooled** URL, as `postgresql+psycopg://user:password@HOST-pooler/neondb?sslmode=require` |
| `APP_ENCRYPTION_KEY` | The same key as in your local `.env` (the saved connections are encrypted with it) |
| `GAMESTACK_PUBLIC_ORIGIN` | `https://gamestack.biook.me` |
| `GAMESTACK_ALLOWED_HOSTS` | `gamestack.biook.me` (on Vercel, `VERCEL_PROJECT_PRODUCTION_URL` is allowed as well) |
| `GAMESTACK_AUTH` | `accounts` |
| `GAMESTACK_HSTS` | `true` |
| `CRON_SECRET` | A random string of at least 16 characters (`openssl rand -hex 24`). Vercel sends it as `Authorization: Bearer ...` with the scheduled call, and the endpoint refuses everything else. It is read when a deployment is built: after setting or changing it, deploy again. Without it the endpoint answers `503` and the job does nothing. |
| `GAMESTACK_ADMINS` | Your identity, e.g. `discord:<id>` |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, `STEAM_API_KEY` | As in `.env` |
| `XBOX_CLIENT_ID`, `XBOX_CLIENT_SECRET`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | As in `.env`, for the sign-ins you use |

4. In `.env` on your machine set `NEON_DIRECT_URL` to the Neon direct (unpooled) URL. The `just` commands below read it. The app does not.
5. `just neon-init` once. It makes UTC the default time zone of the database, because the pooled URL cannot set it per connection.
6. Copy your local data, if you have any: `just copy-to-neon`. It dumps the local compose database (without the IGDB query cache and the ephemeral state), restores it into Neon in one transaction, and refuses a Neon database that already has tables. Run it before the first deploy.
7. Add the GitHub secrets and the `production` environment (see "Deploys from GitHub Actions" below).
8. Add the domain `gamestack.biook.me` to the Vercel project and create the DNS record Vercel shows (a `CNAME` to the value Vercel gives). The Discord and Azure redirect URIs stay as they are: they use the same domain.
9. Push to `main`. GitHub Actions tests, migrates and deploys.

**Deploys from GitHub Actions**

Vercel never deploys by itself (`"git": {"deploymentEnabled": false}` in `vercel.json`). The `deploy` job in `.github/workflows/ci.yml` runs on every push to `main` and on manual runs (workflow_dispatch), after the backend, audit, frontend and image jobs pass. Pull requests only run the tests. There are no preview deploys, because they would have no database.

1. In GitHub, create the environment `production` (Settings > Environments).
2. Add these secrets to the repository (or the environment): `VERCEL_TOKEN` (a Vercel access token), `VERCEL_ORG_ID` and `VERCEL_PROJECT_ID` (both in `.vercel/project.json` after `vercel link`; do not commit that folder), and `NEON_DIRECT_URL` (the Neon direct, unpooled URL).
3. The job runs `just migrate-prod` against Neon, then `vercel deploy --prod`. Vercel builds remotely with the `buildCommand` of `vercel.json`. Deploys never overlap and are never cancelled.

Migrations run before the new code goes live, so each migration must work with the version that is still running. Add columns and tables first; remove or rename things in a later release. You can still run `just migrate-prod` by hand.

**Releasing**

1. On a clean `main`: `just release X.Y.Z`. It sets the version in `backend/app/version.py`, `backend/pyproject.toml` and `frontend/package.json`, moves the CHANGELOG "Unreleased" entries under `## X.Y.Z`, commits `chore: release X.Y.Z` and creates the annotated tag `vX.Y.Z`.
2. `git push --follow-tags`. The push to `main` starts the deploy.

**Things to know**

* Syncs run in steps of about 20 seconds that the open page requests (`POST /api/v1/sync/step`). A sync does not progress while nobody has the app open.
* The pooled Neon URL cannot hold session state, so the app uses no advisory locks or session settings. Migrations and `neon-init` use the direct URL.
* Responses over 4.5 MB fail on Vercel. A very large library can reach this with `GET /board` or the JSON export.
* `vercel.json` `maxDuration` and `VERCEL_MAX_DURATION_SECONDS` in `backend/app/runs.py` must match. A test checks it.
* `requirements.txt` in the repository root is the hashed lock (Vercel does not read nested `-r` includes). Run `just lock` to refresh it.

## Docker / Compose

```sh
git clone <this repository's URL> gamestack && cd gamestack
cp .env.example .env            # fill in APP_ENCRYPTION_KEY, GAMESTACK_PUBLIC_ORIGIN, GAMESTACK_ADMINS and POSTGRES_PASSWORD
chmod 600 .env                  # it holds the encryption key, the database password and the Discord secret (if any)
docker compose run --rm --no-deps --entrypoint python gamestack -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
docker compose up --build -d    # http://127.0.0.1:8080, data in the `gamestack-db` volume
```

* Compose runs two containers: `db` (PostgreSQL 17, data in the named volume `gamestack-db`) and `gamestack`, which starts when `db` is healthy and migrates on start. The database is also published on `127.0.0.1:5433` for `just dev` and for moving data in; only this machine can reach it. In `.env` remove or change the development `DATABASE_URL`: Compose sets the app's own `DATABASE_URL` and ignores the one in `.env`.
* `GAMESTACK_BIND` / `GAMESTACK_PORT` (set in `.env`) change the published address (default `127.0.0.1:8080`). Set `GAMESTACK_PUBLIC_ORIGIN` to the address you open (for Compose on one machine `http://localhost:8080`, plus `GAMESTACK_COOKIE_SECURE=false` if your browser will not keep the Secure cookie on plain http). The container **will not start** without `GAMESTACK_PUBLIC_ORIGIN`. Anyone who can reach the address still has to sign in with an account (or hold an invite), and any other host name you use must be in `GAMESTACK_ALLOWED_HOSTS`. **The iPhone/iPad app cannot sign in yet** and so cannot use a protected install.
* The app container runs as a non-root user (uid 10001) with a read-only root filesystem; only `/tmp` is writable. `docker compose ps` shows `healthy` once `/api/v1/ready` answers.
* **Update:** `git pull && docker compose up --build -d`. Migrations run on start. Back up first (below).

### Backup and restore

```sh
just backup               # production: dumps NEON_DIRECT_URL to backups/gamestack-neon-<time>.dump
just backup local         # the local compose database: backups/gamestack-local-<time>.dump
```

Both use `pg_dump -Fc` from the compose `postgres:17` image, so no local PostgreSQL tools are needed (the local dump needs `just db` first). Keep the `APP_ENCRYPTION_KEY` with the dump; saved connections cannot be decrypted without it. The dump is readable by its owner only. Nothing deletes old dumps. Use Postgres 17 or older in Neon: `pg_dump` 17 refuses a newer server.

**Restore** into an empty database (the local compose one here; for Neon use `NEON_DIRECT_URL`):

```sh
docker compose stop gamestack
docker compose exec -T db dropdb -U gamestack gamestack
docker compose exec -T db createdb -U gamestack gamestack
docker compose exec -T db pg_restore -U gamestack -d gamestack --no-owner < backups/gamestack-local-<time>.dump
docker compose up -d
```

* **Export library** (Sync page) downloads your library as JSON or CSV. It complements the database backup and does not replace it: it holds games, statuses, ratings, notes, store progress and achievement data, but not IGDB metadata, sync history, saved connections or `.env`. It never includes credentials, so it is safe to keep alongside other files, though it does contain your notes.

### Rotating the encryption key

`APP_ENCRYPTION_KEY` takes a comma-separated list: the first key encrypts, all of them decrypt. To rotate:

1. Generate a new key (the command in [Docker / Compose](#docker--compose)) and set `APP_ENCRYPTION_KEY=<new>,<old>` in `.env` (on Vercel: in the project variables, then redeploy).
2. Re-encrypt what is stored: `just rotate-key` (source checkout) or `docker compose exec gamestack python -m app.rotate_key`. It rewrites every saved connection with the new key, and changes nothing if any of them cannot be read. (Saving a connection again in the Sync tab also re-encrypts that one.)
3. Remove the old key: `APP_ENCRYPTION_KEY=<new>`, restart. Keep the old key until you have a database backup made after step 2, because older backups need it.

## PostgreSQL

Gamestack needs PostgreSQL (any recent version; 17 is what Compose and CI use). Compose and development bring their own container. Production uses Neon (see above). Any other server works too:

1. Create an empty database and a user that owns it: `CREATE ROLE gamestack LOGIN PASSWORD '...'; CREATE DATABASE gamestack OWNER gamestack;`
2. Set `DATABASE_URL=postgresql+psycopg://gamestack:PASSWORD@HOST:5432/gamestack` (`postgresql://` is accepted too). Percent-encode special characters in the password.
3. TLS: libpq options go in the URL, e.g. `?sslmode=require`.
4. If you have SQLite data, move it now (below), before the first start. The first start creates the schema (the image migrates on every start).

## Moving from SQLite

Earlier versions kept their data in a SQLite file (`data/gamestack.db` for `just dev`, `/app/data/gamestack.db` in the old Compose volume). Gamestack now uses PostgreSQL only. `just migrate-to-postgres FILE` is the one command that still reads SQLite. It copies the file once into an empty, migrated PostgreSQL database: ids are kept, sequences continue, row counts are compared and a database that already has rows is refused. The file is only read.

**Development (`data/gamestack.db`).** Stop the old dev servers first, then, from the project root:

```sh
just db                              # starts the compose PostgreSQL on 127.0.0.1:5433 and waits until it is ready
just migrate                         # creates the schema in the empty database
just migrate-to-postgres data/gamestack.db
just dev
```

Keep `data/gamestack.db` as a backup until you are sure the move worked. The commands use the default `DATABASE_URL`; if your `.env` sets another one, that one is the target. Do not start the app (`just dev`) before the move: the first request creates rows, and the move refuses a database that has rows. If that happened, remove the volume with `docker compose down -v` (this deletes the development database) and start again.

**Another target** (a Compose install on a server). Run the move from the workstation, on a source checkout, with the app that uses the SQLite file stopped, and before the first deploy:

```sh
DATABASE_URL='postgresql+psycopg://gamestack:PASSWORD@HOST:5432/gamestack' just migrate
DATABASE_URL='postgresql+psycopg://gamestack:PASSWORD@HOST:5432/gamestack' just migrate-to-postgres data/gamestack.db
```

For an old Compose install, copy the file out of the volume first: `docker compose cp gamestack:/app/data/gamestack.db ./gamestack-old.db` (before you update, while the old container still exists).

**What it checks.** If the SQLite file is behind the newest schema revision (for example `0033_xbox`), the command copies it to a temporary folder, runs the migrations on the copy, copies from the copy and deletes it; your file is never changed. It reads the file in one transaction, so all tables come from the same moment. Before it copies, it checks for rows that point to a missing parent row and for values longer than their PostgreSQL column. If it finds any, it lists them (table, id, column) and stops; nothing is copied and nothing is changed, so fix the data and run it again. Keep `APP_ENCRYPTION_KEY` the same: saved connections stay encrypted with it.

The file is opened read-only, but SQLite in WAL mode still needs a readable file in a writable folder (it makes a `-shm` file). If the command cannot open the file, copy the database to a temporary folder, run it on the copy, and delete the copy afterwards.

## What CI covers

CI runs the backend and frontend tests, audits the locked Python dependencies (`pip-audit`) and the production npm dependencies (`pnpm audit --prod`), and builds the Docker image (which installs Python packages from the hashed `backend/requirements.lock` only). Dependabot proposes updates weekly. The tests cover the application, the database migrations and profile isolation; the whole suite runs on a PostgreSQL service container. Vercel builds from the repository itself; CI does not run that build.

## Security

- **Sign-in on every API call.** Without a valid session `/api/v1/*` answers `401`, except `/health` and `/ready`. Session tokens are random, stored only as SHA-256, sent in an `HttpOnly`, `SameSite=Lax` (and `Secure`) cookie, expire after 30 days of non-use and die at sign-out or when an admin deletes the account. Sign-up is open unless `GAMESTACK_SIGNUP=invite`; it only gates *creating* an account, so an existing account keeps working either way: delete the account to cut someone off. Open sign-up is bounded by the auth rate limits and the auth rate limits. `/api/admin/*` needs an admin account.
- **Libraries are owned.** A request only ever reaches the signed-in account's own library, so stored PlayStation, Steam and GOG connections cannot be used or changed by anyone else (another account's card or run id answers `404`), and background syncs only start for the owner's requests. Unclaimed libraries (from before accounts) are inaccessible until `just claim`.
- **CSRF and DNS rebinding.** Cross-site writes are stopped by `SameSite=Lax` and by refusing state-changing requests whose `Origin` is another site; requests for a `Host` not in `GAMESTACK_ALLOWED_HOSTS` are refused.
- **Sign-in flow.** The OAuth state and PKCE verifier (Discord) or the OpenID state (Steam) are single use and expire after 10 minutes; the state is also bound to the browser by a cookie. A Steam assertion is accepted only if it names Steam's endpoint, our exact return URL and a SteamID, signs those fields, is fresh and unused (nonces are remembered for ten minutes, in memory), and Steam itself confirms it (`check_authentication`). Linking requires a session and refuses an identity that belongs to someone else; accounts are never merged. An invite token travels in an `HttpOnly` cookie across the round trip. Failures redirect to `/?auth_error=<code>` and never repeat what a provider said. Codes, tokens, invite tokens, Steam assertions and the client secret are not logged (the access log redacts them).
- `GAMESTACK_AUTH=none` removes all of this and is refused unless every allowed host is loopback. Never use it on a shared machine's open port.
- Every library, card, status, sync and credential query is scoped to the caller's library; IDs from another account's library return 404.
- Account identifiers and PlayStation, GOG, Nintendo and Xbox tokens are encrypted at rest (Fernet) with `APP_ENCRYPTION_KEY`, masked in the UI and never returned to the browser. The IGDB credentials and the Steam key live only in the server environment.
- IGDB credentials are a Twitch Client ID and Client Secret, set in the environment. IGDB, Steam, PlayStation and GOG data and images are subject to the providers' terms; review them before sharing an install with other people.
- **Rate limits.** A small limiter (per client IP, counted in the database so every Vercel instance shares the counts) answers `429` with `Retry-After` beyond about 10 requests a minute on sign-in (`/api/auth/<provider>/login` and `/callback`) and on sync start, connection tests and saving a connection, and about 60 a minute on IGDB search and add-game. On Vercel the IP is the `X-Real-IP` header that Vercel sets. In Docker it is the one uvicorn reports; behind a reverse proxy it is the visitor's address only if uvicorn's `--proxy-headers` trusts the proxy (the image passes it; set `FORWARDED_ALLOW_IPS` to the proxy's address if it is not on loopback), otherwise every visitor shares the proxy's bucket.
- **Headers.** Every answer carries a CSP (`default-src 'self'`, images only from the known cover CDNs, `object-src 'none'`, `base-uri` and `form-action` `'self'`, no framing), `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy: same-origin`, a restrictive `Permissions-Policy`, and HSTS over https. Stored cover URLs must be https on one of the image hosts in the CSP, otherwise none is stored.
- **Files.** The process runs with `umask 077`: files it creates are owner-only. Run `chmod 600 .env` on the host, since it holds the encryption key and the Discord secret. The container's user (uid 10001) owns its volume and is unaffected.
- **Logs.** `key=` query values (the Steam API key) are scrubbed from logged tracebacks and stored sync errors.
- Not covered: two-factor or per-device session lists, and a takeover of a linked Discord or Steam account (anyone who controls one is you).
