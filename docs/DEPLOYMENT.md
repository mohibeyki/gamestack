# Deploying Gamestack

Gamestack is built for **private** deployments: your machine, a home server, a VPN or tailnet, an internal cluster. It has **no login** and none is planned. Instead, like a streaming service's "Who's watching?", every browser session starts by picking a **profile**.

## Profiles

* A profile is a name that owns a library, ratings and notes, a Steam library, sync history and any saved connection credentials. IGDB metadata (the game catalog) is shared by everyone.
* On a fresh install there are no profiles; the first screen asks you to create one. Profiles can be added, renamed and deleted from the picker ("Manage profiles"). Deleting a profile deletes everything it owns.
* The browser remembers the choice (localStorage) and sends it as the `X-Gamestack-Profile` header, so it opens straight into that profile next time. Choosing "Switch profile" (the profile button in the sidebar) returns to the picker, where the last profile used is highlighted. Each browser or device remembers its own choice.
* **Profiles are not a security boundary.** Anyone who can reach the app can open any profile (and see its notes and Steam ID). That is the intended trade-off for a private deployment. If you need to keep people out, restrict network access in front of the app (VPN/tailnet, firewall, a basic-auth or IP-allowlist proxy). Never publish it to the open internet as-is.

## Configuration

Settings come from environment variables (or `.env`); see `.env.example`.

| Variable | Purpose |
|---|---|
| `APP_ENCRYPTION_KEY` | **Required.** Encrypts saved connections in the database. Back it up with the database. A missing or wrong key is reported as a clear `503`. |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, `STEAM_API_KEY` | Optional, set once for the whole instance so profiles only need their own SteamID64. A profile may override them in the Sync tab. |
| `DATABASE_URL` | SQLite file by default; PostgreSQL via `postgresql+psycopg://…`. |
| `CORS_ORIGINS` | Only needed if a different web origin calls the API (the bundled UI is same-origin). |
| `ENABLE_DOCS` | `true` serves `/docs` and `/openapi.json` (off by default). |
| `AUTO_SYNC_HOURS` | Any request for a profile starts a background sync of each connected store (Steam, PlayStation) whose last sync started longer ago than this; default `24`, `0` turns it off. Failed syncs count, so a broken connection is retried once a day, not on every request. |

A SteamID64 is personal and is never shared between profiles; credentials are stored per profile.

**PlayStation.** There is nothing to configure on the server (optional overrides: `PSN_AUTH_URL`, `PSN_API_URL`, `PSN_PROFILE_URL`, `PSN_GRAPHQL_URL`). Each profile connects its own account in the Sync tab by pasting an NPSSO token (sign in at playstation.com, then open https://ca.account.sony.com/api/v1/ssocookie). The NPSSO is used once and discarded; only the access and refresh tokens are stored, encrypted with `APP_ENCRYPTION_KEY`. Losing or changing that key means reconnecting. This relies on Sony's unofficial API, which can change or break without notice. Refresh tokens expire after about two months; when sync reports the sign-in has expired, reconnect with a fresh NPSSO. The covers shown for unmatched PSN titles load from `image.api.playstation.com`, which the Content-Security-Policy allows.

To diagnose PSN problems, run the probe inside the container: `python -m app.psn_probe --verbose` (it asks for an NPSSO, or reads `$PSN_NPSSO`). It signs in, calls each endpoint and prints counts and a sample, never tokens. `--save DIR` writes the responses with account ids removed; review them before sharing.

## Docker / Compose

```sh
cp .env.example .env            # fill in APP_ENCRYPTION_KEY at least
docker compose up --build -d    # http://127.0.0.1:8080, data in the `gamestack-data` volume
```

* `GAMESTACK_BIND` / `GAMESTACK_PORT` change the published address (default `127.0.0.1:8080`). Publishing on a LAN address means everyone on that network can open every profile.
* PostgreSQL: set `POSTGRES_PASSWORD` and `DATABASE_URL=postgresql+psycopg://gamestack:<pw>@postgres:5432/gamestack` in `.env`, then `docker compose --profile postgres up -d`.
* The container runs as a non-root user (uid 10001) with a read-only root filesystem; only `/app/data` and `/tmp` are writable. Migrations run automatically at start (`RUN_MIGRATIONS=false` to disable).
* Back up the volume: `docker run --rm -v gamestack_gamestack-data:/d -v "$PWD":/b alpine tar czf /b/gamestack-data.tgz -C /d .` (the volume name is prefixed by your Compose project name).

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

## Upgrading from the single-user version

The first start after upgrading migrates the existing database in place, with no data lost: everything that was there (statuses, cards, Steam library, sync history, saved credentials) becomes one profile named **Me**, which you can rename in the picker. A database with no data gets no profile. Take a copy of `data/` first; the migration cannot be downgraded. The default database file is now `data/gamestack.db`; if you have an older `data/backlogg.db`, rename it before starting.

To move a local database into the Compose volume: `docker compose run --rm --no-deps -v "$PWD/data:/old:ro" --entrypoint cp gamestack /old/gamestack.db /app/data/gamestack.db`.

## Not verified here

The Docker image has not been built and the Kubernetes manifests have not been applied to a cluster or exercised against PostgreSQL in this environment: Compose and Kustomize output were validated offline. The application, migrations (SQLite, including upgrade of a real single-user database) and profile isolation are covered by the test suite.
