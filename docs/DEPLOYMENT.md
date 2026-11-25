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
| `APP_ENCRYPTION_KEY` | **Required.** Encrypts saved connections in the database. Back it up with the database. A missing or wrong key is reported as a clear `503`. |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, `STEAM_API_KEY` | Optional, set once for the whole instance so profiles only need their own SteamID64. A profile may override them in the Sync tab. |
| `DATABASE_URL` | SQLite file by default; PostgreSQL via `postgresql+psycopg://…`. |
| `CORS_ORIGINS` | Only needed if a different web origin calls the API (the bundled UI is same-origin). |
| `ENABLE_DOCS` | `true` serves `/docs` and `/openapi.json` (off by default). |
| `AUTO_SYNC_HOURS` | Any request for a profile starts a background sync of each connected store (Steam, PlayStation, GOG) whose last sync started longer ago than this, for profiles with IGDB credentials; default `24`, `0` turns it off. Failed syncs count, so a broken connection is retried once per interval, not on every request. |
| `IGDB_CACHE_TTL_HOURS` | How long IGDB search results are cached; default `168`. |
| `FRONTEND_DIST` | Folder of the built web app that the API serves; the image sets it up, a source checkout uses `frontend/dist`. |
| `IGDB_BASE_URL`, `TWITCH_TOKEN_URL`, `STEAM_API_URL`, `PSN_AUTH_URL`, `PSN_API_URL`, `PSN_GRAPHQL_URL`, `PSN_PROFILE_URL`, `GOG_AUTH_URL`, `GOG_EMBED_URL` | Provider endpoints. The defaults are the real services; override only for tests or a proxy. |
| `GAMESTACK_BIND`, `GAMESTACK_PORT`, `POSTGRES_PASSWORD`, `RUN_MIGRATIONS` | Used by Compose and the container entrypoint, see below. |

A SteamID64 and PlayStation and GOG sign-ins are personal and never shared between profiles; credentials are stored per profile.

**PlayStation.** There is nothing to configure on the server (the endpoint overrides above exist for tests). Each profile connects its own account in the Sync tab by pasting an NPSSO token (sign in at playstation.com, then open https://ca.account.sony.com/api/v1/ssocookie). The NPSSO is used once and discarded; only the access and refresh tokens are stored, encrypted with `APP_ENCRYPTION_KEY`. Losing or changing that key means reconnecting. This relies on Sony's unofficial API, which can change or break without notice. Refresh tokens expire after about two months; the library then shows a Reconnect banner, and you connect again with a fresh NPSSO. PlayStation cover and trophy images load from `image.api.playstation.com` and `*.playstation.net`, which the Content-Security-Policy allows.

**GOG.** There is nothing to configure on the server (the endpoint overrides above exist for tests). Each profile connects its own account in the Sync tab by signing in on GOG's page and pasting the code or redirect URL. The code is used once and discarded; only the access and refresh tokens (and GOG user id) are stored, encrypted with `APP_ENCRYPTION_KEY`, so losing or changing that key means reconnecting. GOG documents no refresh-token lifetime; if a refresh is rejected the library shows a Reconnect banner. This relies on GOG's unofficial Galaxy endpoints, which can change or break without notice. GOG cover images load from `*.gog.com` and `images.gog-statics.com`, which the Content-Security-Policy allows.

To diagnose PSN problems, run the probe inside the container: `python -m app.psn_probe --verbose` (it asks for an NPSSO, or reads `$PSN_NPSSO`). It signs in, calls each endpoint and prints counts and a sample, never tokens. `--save DIR` writes the responses with account ids removed; review them before sharing.

The other integrations have probes too: `python -m app.steam_probe --profile NAME`, `python -m app.gog_probe --profile NAME` and `python -m app.igdb_probe --profile NAME`. Use them when achievements are missing, GOG matches nothing, time-to-beat values look wrong or store images are blocked (README, "Checking the live APIs"; CHANGELOG, "Needs live verification"). They store nothing and print no secrets.

## Docker / Compose

```sh
cp .env.example .env            # fill in APP_ENCRYPTION_KEY at least
docker compose up --build -d    # http://127.0.0.1:8080, data in the `gamestack-data` volume
```

* `GAMESTACK_BIND` / `GAMESTACK_PORT` change the published address (default `127.0.0.1:8080`). Publishing on a LAN address means everyone on that network can open every profile.
* PostgreSQL: set `POSTGRES_PASSWORD` and `DATABASE_URL=postgresql+psycopg://gamestack:<pw>@postgres:5432/gamestack` in `.env`, then `docker compose --profile postgres up -d`.
* The container runs as a non-root user (uid 10001) with a read-only root filesystem; only `/app/data` and `/tmp` are writable. Migrations run automatically at start (`RUN_MIGRATIONS=false` to disable, as the PostgreSQL Kubernetes overlay does).
* Back up the volume: `docker run --rm -v gamestack_gamestack-data:/d -v "$PWD":/b alpine tar czf /b/gamestack-data.tgz -C /d .` (the volume name is prefixed by your Compose project name).
* **Export library** (Sync page) downloads one profile's library as JSON or CSV. It complements the volume backup and does not replace it: it holds games, statuses, ratings, notes, store progress and achievement data, but not IGDB metadata, sync history, saved connections or `.env`. It never includes credentials, so it is safe to keep alongside other files, though it does contain your notes.

## Kubernetes

```sh
kubectl create namespace gamestack
kubectl -n gamestack create secret generic gamestack-secrets --from-literal=APP_ENCRYPTION_KEY=...
# edit deploy/k8s/base/kustomization.yaml (image)
kubectl -n gamestack apply -k deploy/k8s/base
```

* `base`: one replica, `Recreate` strategy, SQLite on a 1Gi PVC, `ClusterIP` service, a `NetworkPolicy` admitting only `ingress-nginx`, and restricted pod security (non-root, read-only rootfs, no capabilities, seccomp).
* `ingress.example.yaml`: an ingress-nginx example restricted by source IP (or basic auth). Not applied by the base. For private access you can skip the ingress and use `kubectl port-forward` or a VPN.
* `overlays/postgres`: PostgreSQL (`DATABASE_URL` in the Secret), 2 replicas, rolling updates and a migration `Job` to run once per release.
* **SQLite means exactly one pod.** Do not raise `replicas` on the base. Keep the SQLite volume on local/block storage (not NFS/SMB): WAL mode needs working file locking. Use Postgres if you only have network file storage.

## Moving a local database into Compose

`just dev` keeps its SQLite database at `data/gamestack.db`. To start the Compose install from it: `docker compose run --rm --no-deps -v "$PWD/data:/old:ro" --entrypoint cp gamestack /old/gamestack.db /app/data/gamestack.db`.

## What CI covers

CI runs the backend and frontend tests and builds the Docker image. The tests cover the application, the database migrations on SQLite and profile isolation. The Kubernetes manifests and the PostgreSQL setup are not exercised by CI.
