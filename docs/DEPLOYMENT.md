# Deploying Backlogg

Backlogg is meant to be **private**, not public. It has **no login**: who you are is decided by whatever sits in front of it.

## How identity works

| Mode | Setting | Behaviour |
|---|---|---|
| Single user (default) | `USER_HEADER` empty | Everything belongs to `DEFAULT_USER`. Fine for localhost or a home server only you can reach. |
| Multi-user | `USER_HEADER=<header name>` | Each distinct header value is a separate user with their own board, Steam library, sync history and credentials. Users are created on first visit. A request without the header gets `401`. |

The header must be set by an authenticating proxy you control (oauth2-proxy, Authelia, Authentik, Cloudflare Access, Tailscale serve, an SSO-aware ingress…). Common header names are listed in `.env.example`. Identities are compared case-insensitively.

### Protect the identity header

Backlogg believes the header. If a client can reach the app **without** going through your proxy, it can claim to be anyone. Do at least one of these, ideally both:

1. **Network isolation**: publish nothing but the proxy (Compose: no `ports:` on `backlogg`; Kubernetes: `ClusterIP` + the provided `NetworkPolicy`).
2. **Shared secret**: set `TRUSTED_PROXY_SECRET` and have the proxy send it as `X-Backlogg-Proxy-Secret` on every request. Requests without it get `403`. The app logs a warning at startup if `USER_HEADER` is set without it.

Also make sure the proxy **overwrites** (not just forwards) the identity header, so a client-supplied value never survives. `ALLOWED_USERS` can restrict who is admitted even if your IdP admits more people.

State-changing API calls whose `Origin` is a different site are refused, which stops other websites from driving your session through the proxy's cookie. The origin is compared with `Host` and `X-Forwarded-Host`; if your proxy rewrites both, list your public URL in `CORS_ORIGINS` (e.g. `https://backlogg.example.com`) or writes will return 403.

If a user's proxy session expires the UI tells them to reload and sign in again.

## Credentials

* `APP_ENCRYPTION_KEY` (required) encrypts credentials users store in the database. Back it up with the database.
* `IGDB_CLIENT_ID/SECRET` and `STEAM_API_KEY` can be set **once for the instance**, so users only need to enter their SteamID64. Users may still override them in the Sync tab.
* `STEAM_ID` from the environment is used in single-user mode only; a SteamID is personal and is never shared between users.
* A missing or wrong `APP_ENCRYPTION_KEY` is reported as `503` with a clear message (and a startup warning) rather than a generic error.
* IGDB metadata is a **shared catalog** across users; boards, cards, ratings, notes and Steam libraries are per user.

## Docker / Compose

```sh
cp .env.example .env            # fill in APP_ENCRYPTION_KEY at least
docker compose up --build -d    # http://127.0.0.1:8080, data in the `backlogg-data` volume
```

* `BACKLOGG_BIND` / `BACKLOGG_PORT` change the published address (default `127.0.0.1:8080`).
* Multi-user behind oauth2-proxy: `docker compose -f docker-compose.yml -f deploy/compose/proxy.example.yml up -d` (an example; adapt to your IdP).
* PostgreSQL: set `POSTGRES_PASSWORD` and `DATABASE_URL=postgresql+psycopg://backlogg:<pw>@postgres:5432/backlogg` in `.env`, then `docker compose --profile postgres up -d`.
* The container runs as a non-root user (uid 10001) with a read-only root filesystem; only `/app/data` and `/tmp` are writable. Migrations run automatically at start (`RUN_MIGRATIONS=false` to disable).
* Back up the volume: `docker run --rm -v backlogg_backlogg-data:/d -v "$PWD":/b alpine tar czf /b/backlogg-data.tgz -C /d .` (volume name is prefixed by your Compose project name).

## Kubernetes

```sh
kubectl create namespace backlogg
kubectl -n backlogg create secret generic backlogg-secrets --from-literal=APP_ENCRYPTION_KEY=... --from-literal=TRUSTED_PROXY_SECRET=...
# edit deploy/k8s/base/kustomization.yaml (image) and configmap.yaml (USER_HEADER, DEFAULT_USER)
kubectl -n backlogg apply -k deploy/k8s/base
```

* `base`: one replica, `Recreate` strategy, SQLite on a 1Gi PVC, `ClusterIP` service, `NetworkPolicy` admitting only `ingress-nginx`, restricted pod security (non-root, read-only rootfs, no capabilities, seccomp).
* `ingress.example.yaml`: ingress-nginx + oauth2-proxy example; not applied by the base.
* `overlays/postgres`: Postgres (`DATABASE_URL` in the Secret), 2 replicas, rolling updates, and a migration `Job` to run once per release.
* **SQLite means exactly one pod.** Do not raise `replicas` on the base. Keep the SQLite volume on local/block storage (not NFS/SMB): WAL mode needs working file locking. Use Postgres if you only have network file storage.

## Upgrading from the single-user version

The first start after upgrading migrates the existing database in place (no data is lost): all current boards, cards, Steam rows, sync history and stored credentials become owned by `DEFAULT_USER`. **Set `DEFAULT_USER` to your proxy identity (e.g. `you@example.com`) before the first multi-user start**, otherwise your old data is attached to the user `local`. Take a copy of `data/` first; the migration cannot be downgraded.

To move a local `./data/backlogg.db` into the Compose volume: `docker compose run --rm --no-deps -v "$PWD/data:/old:ro" --entrypoint cp backlogg /old/backlogg.db /app/data/backlogg.db`.

## Not verified here

The Docker image has not been built and the Kubernetes manifests have not been applied to a cluster or exercised against a real proxy or PostgreSQL in this environment: Compose and Kustomize output were validated offline, and the application, migrations (SQLite, including upgrade of a real single-user database), and multi-user isolation are covered by the test suite.
