# syntax=docker/dockerfile:1

# ---- Build the React app --------------------------------------------------------------------
FROM node:26.13-alpine AS frontend-build
WORKDIR /src/frontend
# Node 25+ no longer ships corepack; keep this version in step with "packageManager" in frontend/package.json.
RUN npm install -g pnpm@12.6.0
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

# ---- Python dependencies in a venv we can copy, so the final image carries no build tooling ----
FROM python:3.12-slim-trixie AS python-deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
# Hashed lock (just lock): pip refuses anything that is not pinned and matching.
COPY backend/requirements.lock /tmp/requirements.lock
RUN /opt/venv/bin/pip install --require-hashes --no-deps -r /tmp/requirements.lock

# ---- Runtime: API + static frontend in one non-root container ---------------------------------
FROM python:3.12-slim-trixie AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DATABASE_URL=sqlite:////app/data/gamestack.db \
    FRONTEND_DIST=/app/frontend/dist
RUN groupadd --system --gid 10001 gamestack \
 && useradd --system --uid 10001 --gid gamestack --home-dir /app --shell /usr/sbin/nologin gamestack \
 && mkdir -p /app/data && chown gamestack:gamestack /app/data
COPY --from=python-deps /opt/venv /opt/venv
WORKDIR /app/backend
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY deploy/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
COPY --from=frontend-build /src/frontend/dist /app/frontend/dist
USER gamestack
VOLUME ["/app/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ready', timeout=4).status == 200 else 1)"
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
