# Gamestack — Product & Implementation Plan

**Status:** MVP implemented locally; backend, frontend, API credentials, and live Steam/IGDB flow validated. Docker image execution remains unverified because the Docker daemon is unavailable in this environment.  
**Purpose:** Product and implementation plan for a Trello-like game-library web app with a React frontend, backend, Steam sync, and IGDB-backed identity.  
**Updated:** 2026-09-28

### Update 2026-11-17: profiles and deployment

- Renamed to **Gamestack**. Scope widened from localhost-only to a private, self-hosted app shared through **profiles** with no login: a "Who's playing?" picker on startup (chosen profile kept per browser session, sent as `X-Gamestack-Profile`). Profiles are not a security boundary; see `docs/DEPLOYMENT.md`. The localhost-only statements below describe the original MVP.
- Per-profile: columns, cards, Steam items, sync runs, credentials. Shared: IGDB catalog, relationships, query cache. Migration `0004_profiles` moves existing data into one profile named "Me".
- Added Compose (optional PostgreSQL profile), non-root image, Kubernetes kustomize base + Postgres overlay, CI workflow.

### Implementation validation snapshot

- IGDB Twitch OAuth and an IGDB API query succeeded with credentials from `~/Documents/twitch.txt`; Steam API connection and owned-games fetch succeeded with credentials from `~/Documents/steam.txt` plus the existing local SteamID.
- Live Steam sync fetched 204 entries: 192 direct Steam-ID→IGDB matches, 2 exact-title matches on the first run, 10 remaining for manual review; 186 unique main-game cards were created. The current local DB has 204 Steam rows, 194 linked rows, 10 unmatched rows, 547 IGDB records (including related titles), and 366 game relationships. Subsequent syncs reuse saved matches.
- Local SQLite stores Steam source rows plus IGDB records/relationships. Credentials are encrypted in SQLite; `.env` is ignored and file-restricted.
- Backend: 7 pytest tests pass. Frontend: 9 Vitest tests cover card details, board search, sidebar/Sync navigation, column actions, inline edits, and adding directly to a column; TypeScript/Vite production build passes. The dev launcher has 6 tests covering process cleanup, migration failure, and actual Just recipe dispatch with a harmless Python shim. No real dev servers are started by those tests. Docker image/runtime validation remains pending.
- Local dev app and API were smoke-tested at `http://localhost:5173` and `http://localhost:8000`, then both processes were stopped at the user's request. No server/daemon is left running.

---

### UI and developer-workflow follow-up

- Preserved full-bleed game cards; modernized the surrounding workspace with sidebar navigation, consistent typography/surfaces, a searchable board toolbar, and independently scrolling columns.
- Focused column redesign: equal-height lanes with stable per-column accents, spacious headers, accurate total/filtered counts, a compact options popover, inline create/rename, contextual empty states, clearer drop feedback, and an anchored Add game action that preselects its column. Move controls respect board boundaries; deletion stays disabled for nonempty columns even when search hides their cards.
- Redesigned integration summaries, connection panels, matching/history lists, forms, and dialogs. Personal ratings remain 1–5 stars, separate from IGDB aggregate scores.
- Replaced the invalid `just --parallel` invocation with `scripts/dev.py`, a terminal-owned supervisor. It applies migrations, launches both localhost servers, and stops their process groups on Ctrl-C or either service exiting. `just setup`, `just backend`, `just frontend`, and `just check` are documented in `README.md`.
- Do not launch development servers from the agent session. The user runs `just dev` and reviews visual changes in their own browser; live visual review of this redesign remains user-run.

## 1. Product Goal

Build a single-user game-library website with a customizable Trello-like board. Each board card represents one canonical game and is shown only after the game has been verified against IGDB and has an IGDB ID. Store integrations import source records into store-specific SQLite tables; matching those records to a canonical IGDB game makes the game eligible for the board.

Steam is the first integration. PlayStation, Nintendo Switch, and other PC storefronts are planned later. The schema should preserve store-specific source data while allowing one canonical game to be owned in multiple stores.

## 2. MVP Scope

### Must have

- React web frontend with one customizable board, customizable columns, and drag-and-drop; support hundreds of title cards with a desktop-first layout. Mobile support is deferred beyond the MVP.
- Backend API and persistent database; frontend must not call IGDB or Steam directly.
- Board loading and ordering must remain responsive with hundreds of cards; fetch compact card summaries for the board and load full details on demand.
- Search IGDB or enter an IGDB ID; verify a game before it can appear as a top-level board card. The card must have an IGDB ID.
- Store-specific SQLite tables for imports, starting with Steam. Imported source records remain available for matching/review even if no canonical game has been established.
- Steam library sync that imports or updates Steam source records idempotently. The Steam owned-games API does not reliably report DLC ownership; DLC catalog relationships are loaded from IGDB and shown nested without implying ownership.
- Match Steam App IDs to IGDB games where possible; surface uncertain or unmatched records for review rather than silently choosing a wrong game.
- A single canonical game/card can be linked to multiple store records; it appears once on the board regardless of how many stores own it.
- Show game cover/title and useful board fields; open a detail view to edit metadata and progress.
- Record sync status and report imported, matched, unmatched, and failed items.
- Basic filtering/search and usable empty/loading/error states.

### Explicitly not in the first MVP

- PlayStation Network or Nintendo account sync.
- Epic, GOG, Xbox, or other PC storefront sync.
- Price tracking, social features, recommendations, or multi-user collaboration.
- Automatic two-way updates to storefront accounts.
- Complex, user-defined automation or a general-purpose plugin marketplace.

### Legacy data

- Do not import `games.csv` or notes. Keep the existing local files untouched; store sync is the only planned population path for this rebuild.

## 3. Core User Flows

### A. Manage the backlog

1. Open the customizable board and see verified IGDB games grouped into user-defined columns.
2. Drag a card to another column; the backend persists its position.
3. Open a card to edit notes, rating, store associations, and other agreed fields.
4. Add a game through IGDB search or a manual entry.

### B. Sync Steam

1. Configure Steam credentials/identity in the Steam integration popup in the Sync tab; values are encrypted server-side.
2. Run **Sync Steam** and see progress/result summary.
3. Backend fetches owned Steam apps, reconciles them with saved Steam app IDs, then asks IGDB for corresponding game records/metadata.
4. Automatically link confident IGDB matches and create/update the canonical IGDB game record. Every successfully matched game gets one board card automatically. Put unmatched titles in the Sync tab, where the user can search IGDB and choose the correct game; selecting a match creates/links the IGDB game and board card.
5. Re-run sync without creating duplicate store records, duplicate canonical games/cards, or resetting user-managed board placement/notes.
6. A failed/incomplete sync must not delete previously imported source records.

### C. Resolve a match

1. Open the dedicated Sync tab and review unmatched Steam titles.
2. Search IGDB and manually select the correct canonical game for each title.
3. Save the relationship, create/link the canonical IGDB record, and automatically add its single card to the board.
4. Reuse the saved decision during later syncs so matching work is not repeated.

## 4. Proposed UX / Information Architecture

- **Board (`/`)**: Primary kanban view. Columns represent backlog workflow status; cards show cover, title, and compact ownership/platform indicators.
- **Game detail (`/games/:id`)**: Metadata, status, notes, rating (if included), library ownership, and match/source information.
- **Add/search (`/add`)**: Search IGDB and add a selected result; allow manual entry only if confirmed as MVP scope.
- **Sync tab (`/sync`)**: Dedicated navigation tab for each platform integration. Each integration has a **Connect/Configure popup** where the user enters credentials/account info, sees connection state, and can test the connection. The tab also provides manual sync buttons, sync results, and the unmatched-title queue with per-title IGDB search/selection.
- **Settings (`/settings`)**: General board/app preferences and library management; platform credentials are entered through the Sync tab's integration-specific popups.

MVP is desktop-first; responsive/mobile layout and touch drag-and-drop are deferred.

## 5. Proposed Architecture

### Frontend

- React + TypeScript + Vite.
- Board/card components with drag-and-drop; evaluate a maintained library such as `dnd-kit` during implementation.
- API client handles loading, optimistic status moves with rollback on failure, and server errors.
- Keep credentials and third-party API calls out of the browser.

### Backend

- Python + FastAPI.
- Backend owns validation, database access, IGDB integration, Steam integration, and sync orchestration.
- Start with a versioned REST/JSON API for a small MVP unless GraphQL is specifically preferred. Do not build both API styles.
- Store third-party secrets server-side; redact them from logs and errors.

### Database / deployment proposal

- SQLite for the initial single-user deployment, with migrations and persistent storage. Keep database access behind a service/repository boundary so Postgres can be adopted for multi-user use later.
- Use FastAPI + SQLAlchemy (or SQLModel) + Alembic migrations; settle on one ORM approach before implementation.
- **Backend hosting recommendation:** start with a small self-hosted VPS or home server using Docker Compose and a persistent disk-mounted SQLite database. This is a simple fit for a single-user app and avoids ephemeral managed-host storage. Keep it private behind a VPN or authenticated reverse proxy if reachable beyond localhost. If managed hosting is preferred, choose a service with persistent volumes and a single backend instance; do not use ephemeral filesystem storage for SQLite.
- Keep frontend/backend separable in deployment; provide local development commands and documented backup/restore.
- Authentication and multi-user support are deferred until a later phase. Until authentication exists, restrict access to localhost or a trusted private LAN/VPN; do not expose the unauthenticated app publicly. Keep a future user/account boundary feasible in the domain model.

## 6. Domain Model (Proposed)

Keep canonical game metadata separate from ownership and user workflow data.

### `IGDBGame` (canonical game catalog)

- IGDB ID is the primary key and canonical identity. Users add a game by searching IGDB by title or entering an IGDB ID; do not allow arbitrary non-IGDB game records.
- Persist all data IGDB returns for each selected game, both queryable normalized fields and the complete response payload, subject to IGDB's applicable data-retention terms. The database is the local persisted copy; IGDB remains the authoritative source.
- Board cards use the IGDB ID for identification and uniqueness.
- Store-specific ownership records remain in their dedicated tables and have a foreign key to this IGDB ID after matching; unmatched source records may have a null FK until resolved.

### `Library`

- User-visible library/store definition, such as Steam, PlayStation, Nintendo Switch, Epic, GOG, or Manual.
- Integration type and active/configuration state; do not store secrets in ordinary library records unless encrypted.

### Store-specific import tables

Use a dedicated table per integration as requested; do not force every store's raw data into one generic imports table. Proposed names:

- **`steam_library_items`** — preferred over `steam_imports`: rows represent persisted Steam source records, not one-time import events. Store every app returned by Steam, including non-game entries, with unique Steam App ID, normalized fields such as title/playtime/last-played, classification (main game/DLC/other where known), optional parent Steam App ID for DLC, timestamps, sync state, nullable FK to `IGDBGame.igdb_id` until matched, and provider JSON wherever terms permit.
- Main games and DLC are the relevant user-facing content. Other Steam app types remain recorded in the source table but should not clutter matching/review or the board by default.
- IGDB-linked DLC is displayed hierarchically under its main game's card/detail, not as a separate top-level board card. Steam's owned-games response does not identify which DLC the user owns.
- Later: `playstation_library_items`, `nintendo_library_items`, `epic_library_items`, etc., each retaining all available source records and store-specific fields.

Keep sync-event history separate in a `sync_runs` table. Persist each provider's available fields (normalized for common UI/filter use and raw JSON for future fields, subject to provider terms), with fetched/last-synced timestamps. Ordinary page views use the database, not third-party APIs; integrations are queried only by explicit or scheduled sync/refresh. A store record may exist without an IGDB match; it must not create a board card until linked to a verified canonical main game. On a successful automatic or manual match, create/update the canonical IGDB record and automatically ensure one main-game card exists. IGDB-linked DLC records are nested under their parent and do not get top-level cards; multiple store records for the same main-game IGDB ID resolve to the same card.

### `GameRelationship`

- Preserve hierarchy between canonical games, especially main game → DLC/expansion, using an explicit relationship table or equivalent parent-child model.
- Store provider-specific parent identifiers too (for example Steam DLC App ID → base-game App ID), since the canonical IGDB relationship and store relationship may differ or be unavailable.
- Show DLC nested under the main game's card/detail; DLC does not get a separate top-level board card.

### `Board` / `BoardColumn` / `BoardCard`

- Boards and columns are user-customizable: persist names, ordering, and column membership rather than hardcoding statuses.
- MVP has exactly one Trello-style board. Its columns and their order are customizable; multiple boards are out of scope.
- A card links to a canonical game that has an IGDB ID, and has a board/column relationship and explicit ordering position. Successful IGDB matching automatically creates the canonical record and board card if absent.
- Per-column card order is a core feature, not incidental sorting: drag/drop and manual reordering must persist across reloads. Moving within/across columns must update column membership and ordering atomically.
- Enforce one card per canonical game on the board so multi-store ownership never duplicates the card.
- User-managed fields belong to the board card or a user-game record, separate from IGDB metadata: free-text notes, the user's own 1–5 star rating, and finish date are confirmed MVP fields. Keep the personal rating separate from IGDB's 0–100 aggregate rating.

### `SyncRun` / source match provenance

- Sync run records start/end, result, counts, and safe diagnostic messages.
- Automatically matched source IDs and manually selected external-ID-to-game decisions are persisted on the source row, including the match method, so future syncs reuse them without repeating match work.
- Store every Steam app returned by the provider, but classify records as main game, DLC, or other where possible. Matching and user-facing flows focus on main games and DLC; other records remain stored but out of the way.

**Confirmed modeling rule:** one board card represents one canonical IGDB game, regardless of how many store-specific records link to it. Unmatched store records live in their integration tables and remain off-board until verified.

## 7. Integration and Reconciliation Rules

### Steam

- Steam integration is read-only in MVP: fetch ownership and identifiers; never modify Steam account data.
- Keep API access and credentials on the backend. The user enters SteamID and Steam Web API key in the Steam Connect popup; game details must be visible to Steam's API.
- Persist submitted credentials securely server-side (encrypted at rest using an application secret supplied to the container); mask them in the UI and never return or log their values. Apply the same pattern to future platform credentials.
- Persist all available Steam library fields needed by the app (including playtime and last-played where provided), plus the provider payload where allowed, so normal UI use does not re-query Steam.
- Steam sync is user-triggered by a button in the Sync tab for the MVP; do not schedule automatic syncs initially.
- Persist sync state and timestamps and make reconciliation idempotent.
- Provide an explicit refresh/retry path; document Steam API visibility/privacy requirements.
- A sync should be transactional or staged: validate the response before applying changes, and preserve existing data on partial failure.
- Reconcile removals only after a complete, validated successful Steam response; empty, failed, or partial responses must never trigger deletion.
- If an app is absent from a complete successful response, delete its Steam source row. If it had no IGDB match, it is removed entirely; if it was linked to a verified IGDB game, keep that canonical game and its board card, removing only the Steam association.

### IGDB

- Use IGDB as the canonical metadata/catalog provider and for linking source games to recognized titles.
- Keep IGDB credentials on the backend; implement rate-limit handling, bounded retries for transient failures, and persistent query caching with a refresh strategy.
- Store the selected IGDB ID and match provenance; do not rely on title text alone for durable identity.
- Treat IGDB matching as assisted identity resolution. Ambiguous matches require user confirmation.
- Confirm IGDB terms, attribution, image usage, and any caching requirements before release.

### Future integrations

- Implement the first integration through a small internal adapter/service contract (fetch source items, normalize identifiers, reconcile matches), not a broad plugin framework.
- Add PlayStation, Nintendo, and other PC stores only after their authentication/API availability and ownership semantics are researched.

## 8. Initial API Surface (Proposed REST)

Exact routes/types may change during design, but MVP capabilities include:

- `GET /api/v1/board` — columns and cards for the board.
- `PATCH /api/v1/cards/{id}` — status/column, ordering, and editable user fields.
- `GET /api/v1/games` and `GET /api/v1/games/{id}` — search/list/detail.
- `GET /api/v1/igdb/search?q=...` and a mutation to add/attach a selected IGDB result.
- `POST /api/v1/sync/steam` — start or run a Steam sync.
- `GET /api/v1/sync/runs` and `GET /api/v1/sync/runs/{id}` — result/progress.
- Endpoints to list and resolve unmatched Steam items, and to ignore/unignore a source item.

Do not expose IGDB tokens or Steam API keys in API responses. If sync is asynchronous, return a run ID and expose pollable status; avoid adding a task queue unless sync duration requires it.

## 9. Delivery Phases and Acceptance Criteria

### Phase 0 — Product decisions and wireframes — Complete (status semantics deferred)

- Confirmed one customizable board, one card per IGDB game, per-store source tables, manual match review, desktop-first UI, REST API, localhost-only access, and Docker Compose.
- Exact meaning/names of workflow columns remain intentionally open; the preliminary user-supplied columns are seeded and editable.

**Exit:** Core schema and MVP flows are defined; remaining semantics do not block the MVP.

### Phase 1 — Repository and backend foundation — Complete

- Created clean `backend/` and `frontend/` structure.
- Added configuration/secrets handling, health endpoint, SQLite, Alembic migration, Ruff, pytest, and local development setup.
- Added the initial schema and seeded preliminary board columns.

**Exit:** App starts locally; migration creates the schema; health check and backend tests pass.

### Phase 2 — Board and IGDB workflow — Complete

- Implemented REST API and React board, cards, editable/reorderable columns, card detail/edit, title filtering, IGDB search/add-by-ID, and persisted card order.
- Steam-matched main games default to Owned; manual IGDB additions default to Wishlist or a user-selected column. Existing placement and personal fields survive sync.

**Exit:** User can add/search an IGDB game, reorder/move cards, edit personal fields, refresh, and retain changes.

### Phase 3 — Steam + IGDB reconciliation — Complete for MVP

- Implemented Steam fetch, batched IGDB Steam-ID lookup, conservative exact-title fallback, persistent source records, IGDB payload/query-cache storage, idempotent matching, sync-run reporting, unmatched review/manual matching, and hide-as-other classification.
- Added mocked tests for successful/failed syncs, duplicate source links, unique cards, ordering, and DLC nesting; also ran a live sync with the configured accounts.

**Exit:** Repeated syncs reuse saved matches and avoid duplicate cards; incomplete responses do not remove source rows; unmatched titles are resolvable in the Sync tab.

### Phase 4 — Hardening and deployment — Partially validated

- Authentication is deferred; localhost-only binding is enforced for development and Docker port mapping.
- Added Docker Compose, persistent SQLite storage, backup/restore instructions, operational logs, credential encryption, and user-facing errors.
- Compose configuration validates, but image build/runtime and backup restoration still need testing because the Docker daemon is unavailable. Mobile/touch support is intentionally deferred.

**Exit:** Local development works and secrets remain server-side; container runtime/restore verification remains pending.

### Phase 5 — Future integrations / optional migration — Deferred

- User chose not to import legacy `games.csv` or notes; the new app starts empty before store sync.
- PlayStation, Nintendo Switch, Epic/GOG/etc. integrations remain future work. Their table pattern is planned but integrations are not implemented.

## 10. Testing Strategy

- Backend unit tests for domain rules, status moves, deduplication, and match resolution.
- Integration tests with a temporary database and mocked Steam/IGDB APIs.
- Frontend tests for board interactions, edit flows, loading/error states, drag/drop persistence, and stable ordering after reload.
- Backend tests for within-column reorder, cross-column moves, order collisions, and atomic persistence.
- Mobile layout and touch-specific drag-and-drop are deferred; prioritize desktop board usability for MVP.
- End-to-end smoke test: add/search game → board card → move card → Steam sync → resolve an unmatched item.
- Verify migrations and backup/restore on a clean environment.
- Never require live third-party API credentials for the normal test suite.

## 11. Risks / Decisions to Validate

- Steam library visibility and API coverage may prevent importing some libraries; require a clear connection/setup check.
- IGDB may not provide a reliable direct Steam mapping for every app; matching must support user review and saved overrides.
- Store ownership is not the same thing as backlog status; model them separately.
- Multiple store records must converge on one canonical IGDB game/card; uniqueness and match resolution need database constraints and tests.
- Protect private account data and API keys, especially if the app is reachable outside localhost.
- IGDB usage, attribution, image requirements, and provider data-retention rules must be reviewed before distribution; persistence of raw responses is subject to those terms.
- Steam's owned-games API does not reliably enumerate DLC ownership. The MVP stores the API's returned Steam rows and nests IGDB-linked DLC under main games, but does not claim every nested DLC is owned on Steam.

## 12. Clarifying Questions

### Confirmed

- MVP has one Trello-style board with customizable columns and column order; multiple boards are out of scope.
- One canonical game appears once as one card, even if present in multiple stores.
- A card appears only after the game is verified and has an IGDB ID; users add games through IGDB title search or by entering an IGDB ID, with no arbitrary non-IGDB game records.
- IGDB ID is the canonical game primary key. Persist all IGDB-returned game data; each matched store row references that ID via a foreign key.
- Do not migrate the legacy local `games.csv` or notes. A fresh app starts without legacy data and is populated through user actions/store sync; the current local database has been populated by Steam sync.
- Each store integration has its own SQLite source table. Proposed Steam table: `steam_library_items` (preferred over `steam_imports`); sync history is separate.
- Initial release is single-user; keep a reasonable path to multi-user later.
- Backend API choice: FastAPI with REST/JSON; GraphQL is not part of the MVP.
- MVP is desktop-first; mobile support and touch drag-and-drop are deferred.
- Steam sync runs only when the user presses the Sync button in the Sync tab; scheduled automatic sync is out of MVP.
- Steam credentials are entered in a dedicated Sync-tab popup and stored securely on the backend; the user's Steam game details must be visible to the API. Never expose the key to the frontend. Future integrations use equivalent platform-specific popups.
- Steam sync has its own UI tab: automatically match confident titles, then let the user select an IGDB match for each unmatched title. Every matched IGDB game is created/linked and automatically appears as a board card.
- Preliminary board labels: Wishlist, Owned, Playlist, Finished, Completed, Gave up, Not gonna bother. Their exact semantics/organization will be decided later.
- Personal card fields: notes, finish date, and personal rating on a user-friendly 1–5 star scale; IGDB's 0–100 aggregate rating remains provider metadata.
- Deploy self-hosted with Docker Compose and persistent SQLite storage.
- The unauthenticated MVP is localhost-only; do not bind to the LAN or expose it publicly. Authentication/multi-user support comes later.
- Persist all available provider data (including Steam playtime and last-played data) to minimize repeat API queries; use stored data for normal app views.
- Persist every Steam library entry returned by the API; focus matching and user-facing flows on main games and DLC, preserving IGDB parent/child relationships. Show IGDB-linked DLC nested under its main game's card/detail; other app types remain stored but out of the way. Steam's owned-games endpoint does not reliably report DLC ownership.
- On a complete Steam sync, delete source rows for apps no longer present. Unmatched records disappear; verified IGDB games and their board cards remain without the Steam association.

### Still to decide

No blocking questions remain for the decisions discussed so far. Board-column names and semantics are intentionally deferred for a later discussion.
