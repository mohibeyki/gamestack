# Deploying Gamestack

Gamestack signs people in with **Discord**. Every API call needs a session, only Discord accounts you list can get one, and each account sees only its own profiles. It is still meant for a handful of people (one process, SQLite); serve it over HTTPS if it is reachable beyond your own machine.

## Sign-in and profiles

* **Discord application.** Create one at <https://discord.com/developers/applications>. Under OAuth2, add the redirect `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/callback` (for example `https://games.example.com/api/auth/callback`; for Compose on one machine `http://localhost:8080/api/auth/callback`). Copy the client id and secret into `DISCORD_CLIENT_ID` and `DISCORD_CLIENT_SECRET`. Only the `identify` scope is requested; Gamestack stores your Discord id, name and avatar hash, never the Discord token.
* **Allowlist.** `GAMESTACK_DISCORD_ALLOWED_IDS` is a comma-separated list of Discord user ids (Discord: Settings > Advanced > Developer Mode, then right-click a user > Copy User ID). Anyone else is refused at sign-in, and removing an id ends that account's sessions at once. **An empty list admits nobody.**
* **Profiles** are named workspaces owned by one account: library, ratings and notes, Steam, PlayStation and GOG data, sync history and saved connection credentials. IGDB metadata is shared. A profile cannot be opened, listed, renamed or deleted by another account. A first sign-in creates a profile named after the Discord name; more can be added from the picker ("Manage profiles"). Deleting a profile deletes everything it owns. The browser remembers the profile it picked (localStorage) and "Switch profile" in the header returns to the picker.
* **Sessions** last 30 days from the last use. The cookie `gamestack_session` is `HttpOnly`, `SameSite=Lax` and `Secure`; the database stores only a SHA-256 of its token. **Sign out** in the header deletes the session.
* **Plain http.** Browsers drop `Secure` cookies on plain-http addresses other than `localhost` (Safari even there). If you reach Gamestack over `http://` on a LAN, set `GAMESTACK_COOKIE_SECURE=false`; prefer HTTPS.
* **Hosts.** Requests whose `Host` is not in `GAMESTACK_ALLOWED_HOSTS` are refused (this stops DNS-rebinding attacks). The default is `localhost,127.0.0.1,::1`; the hosts of `GAMESTACK_PUBLIC_ORIGIN` and `DISCORD_REDIRECT_URI` are added automatically. **If you reach the app by a LAN name or IP, or through a reverse proxy, list that name.** A reverse proxy should pass the original `Host` header (or else set `GAMESTACK_PUBLIC_ORIGIN` so the cross-origin write check still recognises your address).

### Upgrading an existing install (accounts arrive)

Profiles made before accounts existed have no owner, and **while sign-in is on nobody can open them**. After upgrading and setting the Discord variables:

1. Start the new version (migrations run on start; a backup `gamestack.db.bak-<revision>` is written first).
2. Give the old profiles to your Discord account (your id is in the allowlist):

   ```sh
   just claim-profiles <your_discord_id>                                   # source checkout
   docker compose exec gamestack python -m app.claim_profiles <your_discord_id>   # Compose
   kubectl -n gamestack exec deploy/gamestack -- python -m app.claim_profiles <your_discord_id>
   ```

   It creates the account if needed and assigns every unowned profile to it (a name that clashes with a profile the account already has becomes `Name (2)`). Running it again does nothing. Do this before, or soon after, your first sign-in; if you sign in first you simply get an extra profile named after your Discord name.
3. Sign in. Others on the allowlist get their own empty profile at first sign-in.

### Local development without sign-in

`GAMESTACK_AUTH=none` skips sign-in and opens every profile, as before. The server **refuses to start** unless every allowed host is loopback (`localhost`, `127.0.0.1`, `::1`), and the container requires `discord`. `just dev` and `just backend` default to `none` (they listen on 127.0.0.1) unless `GAMESTACK_AUTH` is already set in your shell; run `GAMESTACK_AUTH=discord just dev` with the Discord variables and `DISCORD_REDIRECT_URI=http://localhost:5173/api/auth/callback` to try the sign-in. The iOS app has no sign-in yet: it only works against a server in `none` mode on loopback (for example `GAMESTACK_AUTH=none just ios-uitest-backend`), so it cannot be used with a Discord-protected install until it is updated.

## Configuration

Settings come from environment variables (or `.env`); see `.env.example`.

| Variable | Purpose |
|---|---|
| `APP_ENCRYPTION_KEY` | **Required.** Encrypts saved connections in the database. Back it up with the database. The server (and the Docker image) **will not start** without a valid key. It may be a comma-separated list for rotation: the first key encrypts, every key decrypts (see [Rotating the encryption key](#rotating-the-encryption-key)). A key that differs from the one the data was saved with makes reading credentials fail with a clear `503`. |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, `STEAM_API_KEY` | Optional, set once for the whole instance so profiles only need their own SteamID64. A profile may override them in the Sync tab. |
| `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | **Required** (unless `GAMESTACK_AUTH=none`). From your Discord application. The secret is never logged or sent to the browser. |
| `GAMESTACK_PUBLIC_ORIGIN` | **Required** unless `DISCORD_REDIRECT_URI` is set. The address people open the app at (`https://games.example.com`, no path). Its host is allowed automatically and it is trusted by the cross-origin write check. |
| `DISCORD_REDIRECT_URI` | Defaults to `<GAMESTACK_PUBLIC_ORIGIN>/api/auth/callback`; must be registered with Discord exactly. |
| `GAMESTACK_DISCORD_ALLOWED_IDS` | Comma-separated Discord user ids allowed to sign in; empty admits nobody. |
| `GAMESTACK_ALLOWED_HOSTS` | Host names accepted in the `Host` header; default `localhost,127.0.0.1,::1`. |
| `GAMESTACK_COOKIE_SECURE` | Default `true`. `false` only for plain-http use. |
| `GAMESTACK_AUTH` | `discord` (default) or `none` (loopback development only, see above). |
| `DATABASE_URL` | A SQLite URL (`sqlite:////path/to/gamestack.db`); anything else is rejected at start. Defaults to `data/gamestack.db` (the image uses `/app/data/gamestack.db`). |
| `CORS_ORIGINS` | Only needed if a different web origin calls the API (the bundled UI is same-origin). Exact origins only; `*` is refused at start. |
| `GAMESTACK_HSTS` | Default `false`. `Strict-Transport-Security` is always sent on requests that arrive as https (directly, or through a proxy uvicorn trusts via `--proxy-headers`, which the image enables for loopback proxies; see `FORWARDED_ALLOW_IPS`). Set `true` to send it always, e.g. when TLS ends at a proxy uvicorn does not trust. |
| `BACKUP_KEEP` | How many snapshots `python -m app.backup` keeps in the `backups/` folder; default `14`. Older ones are deleted after a new one is written. |
| `LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING`, `ERROR` or `CRITICAL`. Logs carry timestamps and never contain tokens or credentials. |
| `ENABLE_DOCS` | `true` serves `/docs` and `/openapi.json` (off by default). |
| `AUTO_SYNC_HOURS` | Any request by a profile's owner starts a background sync of each connected store (Steam, PlayStation, GOG) whose last sync started longer ago than this, for profiles with IGDB credentials; default `24`, `0` turns it off. Failed syncs count, so a broken connection is retried once per interval, not on every request. |
| `IGDB_CACHE_TTL_HOURS` | How long IGDB search results are cached; default `168`. |
| `FRONTEND_DIST` | Folder of the built web app that the API serves; the image sets it up, a source checkout uses `frontend/dist`. |
| `IGDB_BASE_URL`, `TWITCH_TOKEN_URL`, `STEAM_API_URL`, `PSN_AUTH_URL`, `PSN_API_URL`, `PSN_GRAPHQL_URL`, `PSN_PROFILE_URL`, `GOG_AUTH_URL`, `GOG_EMBED_URL` | Provider endpoints. The defaults are the real services; override only for tests or a proxy. |
| `GAMESTACK_BIND`, `GAMESTACK_PORT` | Used by Compose, see below. |

A SteamID64 and PlayStation and GOG sign-ins are personal and never shared between profiles; credentials are stored per profile.

**PlayStation.** There is nothing to configure on the server (the endpoint overrides above exist for tests). Each profile connects its own account in the Sync tab by pasting an NPSSO token (sign in at playstation.com, then open https://ca.account.sony.com/api/v1/ssocookie). The NPSSO is used once and discarded; only the access and refresh tokens are stored, encrypted with `APP_ENCRYPTION_KEY`. Losing or changing that key means reconnecting. This relies on Sony's unofficial API, which can change or break without notice. Refresh tokens expire after about two months; the library then shows a Reconnect banner, and you connect again with a fresh NPSSO. PlayStation cover and trophy images load from `image.api.playstation.com` and `*.playstation.net`, which the Content-Security-Policy allows.

**GOG.** There is nothing to configure on the server (the endpoint overrides above exist for tests). Each profile connects its own account in the Sync tab by signing in on GOG's page and pasting the code or redirect URL. The code is used once and discarded; only the access and refresh tokens (and GOG user id) are stored, encrypted with `APP_ENCRYPTION_KEY`, so losing or changing that key means reconnecting. GOG documents no refresh-token lifetime; if a refresh is rejected the library shows a Reconnect banner. This relies on GOG's unofficial Galaxy endpoints, which can change or break without notice. GOG cover images load from `*.gog.com` and `images.gog-statics.com`, which the Content-Security-Policy allows.

To diagnose PSN problems, run the probe from a source checkout (`just psn-probe --verbose`, the probes are not in the image; it asks for an NPSSO, or reads `$PSN_NPSSO`). It signs in, calls each endpoint and prints counts and a sample, never tokens. `--save DIR` writes the responses with account ids removed; review them before sharing.

The other integrations have probes too: `just steam-probe --profile NAME`, `just gog-probe --profile NAME` and `just igdb-probe --profile NAME` (they read the profile's saved connection from the database, so point `DATABASE_URL` at a copy of yours). Use them when achievements are missing, GOG matches nothing, time-to-beat values look wrong or store images are blocked (see [DEVELOPMENT.md](DEVELOPMENT.md#checking-the-live-apis); CHANGELOG, "Needs live verification"). They store nothing and print no secrets.

## Docker / Compose

```sh
git clone <this repository's URL> gamestack && cd gamestack
cp .env.example .env            # fill in APP_ENCRYPTION_KEY and the Discord settings
chmod 600 .env                  # it holds the encryption key and the Discord secret
docker compose run --rm --no-deps --entrypoint python gamestack -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
docker compose up --build -d    # http://127.0.0.1:8080, data in the `gamestack-data` volume
```

* `GAMESTACK_BIND` / `GAMESTACK_PORT` (set in `.env`) change the published address (default `127.0.0.1:8080`). Set `GAMESTACK_PUBLIC_ORIGIN` to the address you open (for Compose on one machine `http://localhost:8080`, plus `GAMESTACK_COOKIE_SECURE=false` if your browser will not keep the Secure cookie on plain http). The container **will not start** without the Discord settings. Anyone who can reach the address still has to sign in with an allowed Discord account, and any other host name you use must be in `GAMESTACK_ALLOWED_HOSTS`. **The iPhone/iPad app cannot sign in yet** and so cannot use a Discord-protected install.
* The container runs as a non-root user (uid 10001) with a read-only root filesystem; only `/app/data` and `/tmp` are writable. `docker compose ps` shows `healthy` once `/api/v1/ready` answers.
* **Update:** `git pull && docker compose up --build -d`. Migrations run on start. If the database is behind the new version, a consistent copy is first written next to it as `gamestack.db.bak-<revision>` (named after the revision it was taken at, and never overwritten), so a failed upgrade can be undone with the restore steps below.

### Backup and restore

Do not copy or tar the live volume: the database is in WAL mode, so the files can be inconsistent while the app writes. Use the SQLite online backup instead, which is safe while the app runs:

```sh
just backup-docker        # Compose install: copies a snapshot to ./backups/gamestack-<time>.db
just backup               # source checkout (`just dev`): writes data/backups/gamestack-<time>.db
```

Without `just`, the Compose equivalent is:

```sh
docker compose exec gamestack python -m app.backup               # prints the file it wrote inside the volume
docker compose cp gamestack:/app/data/backups/gamestack-<time>.db ./backups/
```

Keep `.env` (it holds `APP_ENCRYPTION_KEY`) with the backup; saved connections cannot be decrypted without it. Each snapshot is checked with `PRAGMA integrity_check` (the command fails, and deletes the copy, if the check does not pass), is readable by its owner only (`0600` in a `0700` `backups/` folder), and only the newest `BACKUP_KEEP` (default 14) stay in the volume's `backups/` folder. The pre-upgrade `gamestack.db.bak-<revision>` copies are private too, and the newest three are kept.

**Restore** (Compose), replacing the current database with a snapshot:

```sh
docker compose stop gamestack
docker compose run --rm --no-deps -v "$PWD/backups:/b:ro" --entrypoint sh gamestack \
  -c 'rm -f /app/data/gamestack.db-wal /app/data/gamestack.db-shm && cp /b/gamestack-<time>.db /app/data/gamestack.db'
docker compose up -d
```

To undo a failed upgrade, restore `/app/data/gamestack.db.bak-<revision>` (see `ls /app/data`) the same way (`cp /app/data/gamestack.db.bak-<revision> /app/data/gamestack.db`, in the same `sh -c`). For a source checkout: stop the app, delete `data/gamestack.db-wal` and `-shm`, copy the snapshot over `data/gamestack.db`, start again.

* **Export library** (Sync page) downloads one profile's library as JSON or CSV. It complements the database backup and does not replace it: it holds games, statuses, ratings, notes, store progress and achievement data, but not IGDB metadata, sync history, saved connections or `.env`. It never includes credentials, so it is safe to keep alongside other files, though it does contain your notes.

## Kubernetes

```sh
kubectl create namespace gamestack
kubectl -n gamestack create secret generic gamestack-secrets --from-literal=APP_ENCRYPTION_KEY=... \
  --from-literal=DISCORD_CLIENT_ID=... --from-literal=DISCORD_CLIENT_SECRET=... \
  --from-literal=GAMESTACK_PUBLIC_ORIGIN=https://gamestack.example.com --from-literal=GAMESTACK_DISCORD_ALLOWED_IDS=...
# edit deploy/k8s/base/kustomization.yaml (image)
kubectl -n gamestack apply -k deploy/k8s/base
```

* `base`: one replica, `Recreate` strategy, SQLite on a 1Gi PVC, `ClusterIP` service, a `NetworkPolicy` admitting only `ingress-nginx`, and restricted pod security (non-root, read-only rootfs, no capabilities, seccomp).
* `ingress.example.yaml`: an ingress-nginx example (TLS, optionally also restricted by source IP). Not applied by the base. The Discord variables above are required (the pod exits without them); the probes send `Host: localhost`, which the host check allows. With `kubectl port-forward` use `GAMESTACK_PUBLIC_ORIGIN=http://localhost:8000`, `GAMESTACK_COOKIE_SECURE=false` and that redirect URI in Discord.
* **SQLite means exactly one pod.** Do not raise `replicas` on the base. Keep the SQLite volume on local/block storage (not NFS/SMB): WAL mode needs working file locking.

### Rotating the encryption key

`APP_ENCRYPTION_KEY` takes a comma-separated list: the first key encrypts, all of them decrypt. To rotate:

1. Generate a new key (the command in [Docker / Compose](#docker--compose)) and set `APP_ENCRYPTION_KEY=<new>,<old>` in `.env`; restart.
2. Re-encrypt what is stored: `just rotate-key` (source checkout) or `docker compose exec gamestack python -m app.rotate_key`. It rewrites every saved connection with the new key, and changes nothing if any of them cannot be read. (Saving a connection again in the Sync tab also re-encrypts that one.)
3. Remove the old key: `APP_ENCRYPTION_KEY=<new>`, restart. Keep the old key until you have a database backup made after step 2, because older backups need it.

## Moving a local database into Compose

`just dev` keeps its SQLite database at `data/gamestack.db`. To start the Compose install from it: `docker compose run --rm --no-deps -v "$PWD/data:/old:ro" --entrypoint cp gamestack /old/gamestack.db /app/data/gamestack.db`.

## What CI covers

CI runs the backend and frontend tests, audits the locked Python dependencies (`pip-audit`) and the production npm dependencies (`pnpm audit --prod`), and builds the Docker image (which installs Python packages from the hashed `backend/requirements.lock` only). Dependabot proposes updates weekly. The tests cover the application, the database migrations on SQLite and profile isolation. The Kubernetes manifests are not exercised by CI.

## Security

- **Discord sign-in on every API call.** Without a valid session `/api/v1/*` answers `401`, except `/health` and `/ready`. Session tokens are random, stored only as SHA-256, sent in an `HttpOnly`, `SameSite=Lax` (and `Secure`) cookie, expire after 30 days of non-use and die at sign-out or when the account leaves the allowlist. The allowlist fails closed (empty means nobody).
- **Profiles are owned.** A profile belongs to one account; another account's profile id answers `404` on every route, so stored PlayStation, Steam and GOG connections cannot be used or changed by anyone else, and background syncs only start for the owner's requests. Unclaimed profiles (from before accounts) are inaccessible until `just claim-profiles`.
- **CSRF and DNS rebinding.** Cross-site writes are stopped by `SameSite=Lax` and by refusing state-changing requests whose `Origin` is another site; requests for a `Host` not in `GAMESTACK_ALLOWED_HOSTS` are refused.
- **Sign-in flow.** OAuth state and a PKCE verifier are single use and expire after 10 minutes; the state is also bound to the browser by a cookie. Failures redirect to `/?auth_error=<code>` and never repeat what Discord said. Codes, tokens and the client secret are not logged.
- `GAMESTACK_AUTH=none` removes all of this and is refused unless every allowed host is loopback. Never use it on a shared machine's open port.
- Every library, card, status, sync and credential query is scoped to the chosen profile (which must be the caller's); IDs from another profile return 404.
- API keys, account identifiers and PlayStation and GOG tokens are encrypted at rest (Fernet) with `APP_ENCRYPTION_KEY`, masked in the UI and never returned to the browser.
- IGDB credentials are a Twitch Client ID and Client Secret. IGDB, Steam, PlayStation and GOG data and images are subject to the providers' terms; review them before sharing an install with other people.
- **Rate limits.** A small in-process limiter (per client IP) answers `429` with `Retry-After` beyond about 10 requests a minute on sign-in (`/api/auth/login`, `/callback`) and on sync start, connection tests and saving a connection, and about 60 a minute on IGDB search and add-game. The IP is the one uvicorn reports; behind a reverse proxy it is the visitor's address only if uvicorn's `--proxy-headers` trusts the proxy (the image passes it; set `FORWARDED_ALLOW_IPS` to the proxy's address if it is not on loopback), otherwise every visitor shares the proxy's bucket.
- **Headers.** Every answer carries a CSP (`default-src 'self'`, images only from the known cover CDNs, `object-src 'none'`, `base-uri` and `form-action` `'self'`, no framing), `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy: same-origin`, a restrictive `Permissions-Policy`, and HSTS over https. Stored cover URLs must be https on one of the image hosts in the CSP, otherwise none is stored.
- **Files.** The process runs with `umask 077`: the database, WAL files and backups are owner-only. Run `chmod 600 .env` on the host, since it holds the encryption key and the Discord secret. The container's user (uid 10001) owns its volume and is unaffected.
- **Logs.** `key=` query values (the Steam API key) are scrubbed from logged tracebacks and stored sync errors.
- Not covered: two-factor or per-device session lists, and a Discord account takeover (anyone who controls an allowed Discord account is you).
