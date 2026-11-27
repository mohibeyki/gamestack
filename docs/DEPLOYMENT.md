# Deploying Gamestack

Gamestack is built for **private** deployments: your machine, a home server, a VPN or tailnet, an internal cluster. It has **no login** and none is planned. Instead, like a streaming service's "Who's watching?", every browser session starts by picking a **profile**.

## Profiles

* A profile is a name that owns a library, ratings and notes, its Steam, PlayStation and GOG data, sync history and any saved connection credentials. IGDB metadata (the game catalog) is shared by everyone.
* A new install has no profiles; the first screen asks you to create one. Profiles can be added, renamed and deleted from the picker ("Manage profiles"). Deleting a profile deletes everything it owns.
* The browser remembers the choice (localStorage) and sends it as the `X-Gamestack-Profile` header, so it opens straight into that profile next time. Choosing "Switch profile" (the profile button in the sidebar) returns to the picker, where the last profile used is highlighted. Each browser or device remembers its own choice.
* **Profiles are not a security boundary.** Anyone who can reach the app can open any profile (and see its notes, Steam ID and PlayStation online ID). That is the intended trade-off for a private deployment. If you need to keep people out, restrict network access in front of the app (VPN/tailnet, firewall, a basic-auth or IP-allowlist proxy). Never publish it to the open internet as-is.

## Configuration

Settings come from environment variables (or `.env`); see `.env.example`.

| Variable | Purpose |
|---|---|
| `APP_ENCRYPTION_KEY` | **Required.** Encrypts saved connections in the database. Back it up with the database. The Docker image will not start without a valid key; outside Docker a missing or wrong key logs a warning and saving credentials fails with a clear `503`. |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, `STEAM_API_KEY` | Optional, set once for the whole instance so profiles only need their own SteamID64. A profile may override them in the Sync tab. |
| `DATABASE_URL` | A SQLite URL (`sqlite:////path/to/gamestack.db`); anything else is rejected at start. Defaults to `data/gamestack.db` (the image uses `/app/data/gamestack.db`). |
| `CORS_ORIGINS` | Only needed if a different web origin calls the API (the bundled UI is same-origin). |
| `LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING`, `ERROR` or `CRITICAL`. Logs carry timestamps and never contain tokens or credentials. |
| `ENABLE_DOCS` | `true` serves `/docs` and `/openapi.json` (off by default). |
| `AUTO_SYNC_HOURS` | Any request for a profile starts a background sync of each connected store (Steam, PlayStation, GOG) whose last sync started longer ago than this, for profiles with IGDB credentials; default `24`, `0` turns it off. Failed syncs count, so a broken connection is retried once per interval, not on every request. |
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
cp .env.example .env            # fill in APP_ENCRYPTION_KEY at least
docker compose run --rm --no-deps --entrypoint python gamestack -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
docker compose up --build -d    # http://127.0.0.1:8080, data in the `gamestack-data` volume
```

* `GAMESTACK_BIND` / `GAMESTACK_PORT` (set in `.env`) change the published address (default `127.0.0.1:8080`). **The iPhone/iPad app cannot reach the default**: set `GAMESTACK_BIND` to the server's LAN address (or `0.0.0.0`) and connect the app to `http://<that address>:8080` (plain http, which the app allows). **There is no authentication**: everyone who can reach that address can open every profile and use your saved store connections. Do this only on a trusted LAN, or put a VPN/tailnet or an authenticating reverse proxy in front.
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

Keep `.env` (it holds `APP_ENCRYPTION_KEY`) with the backup; saved connections cannot be decrypted without it. Snapshots accumulate in the volume's `backups/` folder; delete old ones when you like.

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
kubectl -n gamestack create secret generic gamestack-secrets --from-literal=APP_ENCRYPTION_KEY=...
# edit deploy/k8s/base/kustomization.yaml (image)
kubectl -n gamestack apply -k deploy/k8s/base
```

* `base`: one replica, `Recreate` strategy, SQLite on a 1Gi PVC, `ClusterIP` service, a `NetworkPolicy` admitting only `ingress-nginx`, and restricted pod security (non-root, read-only rootfs, no capabilities, seccomp).
* `ingress.example.yaml`: an ingress-nginx example restricted by source IP (or basic auth). Not applied by the base. For private access you can skip the ingress and use `kubectl port-forward` or a VPN.
* **SQLite means exactly one pod.** Do not raise `replicas` on the base. Keep the SQLite volume on local/block storage (not NFS/SMB): WAL mode needs working file locking.

## Moving a local database into Compose

`just dev` keeps its SQLite database at `data/gamestack.db`. To start the Compose install from it: `docker compose run --rm --no-deps -v "$PWD/data:/old:ro" --entrypoint cp gamestack /old/gamestack.db /app/data/gamestack.db`.

## What CI covers

CI runs the backend and frontend tests and builds the Docker image. The tests cover the application, the database migrations on SQLite and profile isolation. The Kubernetes manifests are not exercised by CI.

## Security

- **No authentication, by design.** A profile separates one person's library from another's, but it is **not** a security boundary: anyone who can reach the app can open any profile. Run it on localhost, a home network, a VPN/tailnet or an internal cluster, never on the open internet.
- Every library, card, status, sync and credential query is scoped to the chosen profile; IDs from another profile return 404.
- API keys, account identifiers and PlayStation and GOG tokens are encrypted at rest (Fernet) with `APP_ENCRYPTION_KEY`, masked in the UI and never returned to the browser.
- IGDB credentials are a Twitch Client ID and Client Secret. IGDB, Steam, PlayStation and GOG data and images are subject to the providers' terms; review them before sharing an install with other people.
