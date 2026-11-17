# Project Review: Backlogg — Obsidian Game Library Manager

Date: 2026-05-03
Scope: `games.py`, data layer, CLI UX, code quality, architecture

---

## 1. Functionality Assessment

### What's Working Well

| Feature | Status | Notes |
|---------|--------|-------|
| **IGDB search + add** | ✅ | Interactive picker, `--first` auto-select, slug dedup |
| **Update existing** | ✅ | Preserves platform/status, re-renders note, deletes old file on rename |
| **Remove** | ✅ | Deletes CSV row + `.md` note file |
| **Bulk import from file** | ✅ | One title per line, skips duplicates |
| **Steam import** | ✅ | Steam App ID → IGDB mapping, name fallback, persistent cache |
| **Incremental rendering** | ✅ | `add`/`update`/`import` render only affected notes |
| **Full re-render** | ✅ | `render` command for template changes |
| **Clean orphans** | ✅ | Removes `.md` files with no matching CSV row |
| **Stats** | ✅ | Counts by status, platform, genre, score average |
| **Dry-run everywhere** | ✅ | All mutating commands support `--dry-run` |
| **API retry logic** | ✅ | 429 unlimited (capped at 64s), other errors 3 retries |
| **Steam cache** | ✅ | Persistent `.cache/steam_games.json`, merge-on-fetch, never deletes |
| **IGDB cache** | ✅ | Query-keyed `.cache/igdb_cache.json` |
| **Import state tracking** | ✅ | Per-appid status: `imported`/`missing`/`error`/`skipped` |
| **Auto-skip non-games** | ✅ | Hardcoded appids + name patterns |
| **Obsidian Bases config** | ✅ | 15 views, card aspect ratio, filters, sorting |

### What's Missing or Fragile

*All previously-identified issues have been fixed or accepted by design. See history below.*

| Issue | Severity | Description |
|-------|----------|-------------|
| ~~**No `steam_app_id` in CSV**~~ | ✅ **Fixed** | Added `steam_app_id` column. Auto-migrates old CSVs by matching titles from `import_state.json`. Empty for manually-added games. |
| ~~**Stale `blocklist.csv` file**~~ | ✅ **Fixed** | Deleted from disk. |
| **CSV as single source of truth** | 🟡 By Design | CSV is the canonical library. `import_state.json` and `Games/*.md` are derived. This is intentional. |
| ~~**`save_csv` is not atomic**~~ | ✅ **Fixed** | Now writes to a temp file and uses `os.replace()` for atomic swap. |
| ~~**`cmd_import_steam` reloads CSV every iteration**~~ | ✅ **Fixed** | Moved `load_csv()` outside the loop. |
| ~~**No per-appid "not a game" marking**~~ | ✅ **Fixed** | Added `skip`/`unskip` commands. Auto-skip list still exists as defaults, but users can manually mark any appid as skipped. |
| ~~**`cmd_import` (file bulk import) doesn't use IGDB cache**~~ | ✅ **Fixed** | `search_game()` defaults `use_cache=True`. Review item was incorrect. |
| ~~**`remove` doesn't sync to `import_state`**~~ | ✅ **Fixed** | `remove` now sets `dropped` status in `import_state.json`. `import-steam` skips dropped games by default. Use `--include-dropped` to re-import them. |
| ~~**`load_csv` validates but doesn't fix**~~ | ✅ **Fixed** | Invalid status is auto-corrected to `Backlog` with a warning, and the CSV is re-saved. |
| ~~**No validation for `platform` in CSV**~~ | ✅ **Fixed** | Invalid platform is auto-corrected to `Steam` with a warning, and the CSV is re-saved. |
| **Template edit requires full re-render** | 🟢 Low | `render` command exists. Remember to run it after editing `Templates/game-note-template.md`. Not auto-detected by design. |
| ~~**No `move` command**~~ | ✅ **Fixed** | Added `move` command to change platform/status without hitting IGDB. |
| ~~**`blocklist.csv` still in `.gitignore`**~~ | ✅ **Fixed** | Removed from `.gitignore`. |
| ~~**No `merge` for duplicates**~~ | ✅ **Fixed** | Added `merge` command. Keeps first entry, removes second and its note file. |

---

## 2. Code Quality Review

### Strengths

- **Single-file script** — Easy to understand, no package complexity
- **Consistent CLI patterns** — Every command has `--dry-run` and `-y/--yes`
- **Clear function naming** — `cmd_*` for commands, `load_`/`save_` for I/O
- **Jinja2 templating** — Clean separation between data and presentation
- **Incremental I/O** — `render_one`, `save_csv` after each game during import
- **Docstrings** — Most functions have clear purpose descriptions

### Issues

#### A. Global mutable state
```python
_token: dict = {}
```
Module-level mutable state. Acceptable for a CLI script, but not ideal.

#### ~~B. Magic string return type~~ ✅ Fixed
```python
def search_igdb_by_steam_appid(appid, use_cache=True):
    ...
    if external is None:
        raise IGDBError("external_games query failed")
```
Now raises `IGDBError` on failure. Callers use `try/except`.

#### ~~C. Repeated `load_csv()` in loops~~ ✅ Fixed
~~`load_csv()` was called on every iteration of the Steam import loop.~~
**Fixed** — `cmd_import_steam` now loads CSV once before the loop. `save_csv()` after each game still provides crash safety.

#### D. `pick_result` has side effects (prints)
Mixes I/O with business logic, making testing hard. Acceptable for a CLI script.

#### E. `make_filename` uses `igdb_id` which can change
If IGDB reassigns an ID or you `update` and get a different match, the filename changes. The `update` command handles old file deletion, but it's risky.

#### F. No type hints
1311 lines with no type annotations. Fine for a personal tool, makes refactoring harder.

#### G. `_find_existing` has O(n) search
```python
def _find_existing(rows, title):
    # Two linear scans
    for r in rows: ...
    for r in rows: ...
```
Trivial at 150 games. Might matter at 5000. A dictionary index would be better.

---

## 3. Best Practices Assessment

### Security

| Check | Status |
|-------|--------|
| API keys in `.env`, not committed | ✅ `.env` in `.gitignore` |
| `.env.example` with placeholders | ✅ |
| No secrets in error messages | ⚠️ Steam API errors could leak `steamid` in tracebacks |

### Error Handling

| Check | Status |
|-------|--------|
| Network errors retried | ✅ |
| Rate limiting handled | ✅ |
| Invalid CSV warns but continues | ✅ |
| Missing file handled (create if absent) | ✅ |
| API 4xx errors (bad auth) not specially handled | ⚠️ 401/403 would retry 3x then crash |

### Data Integrity

| Check | Status |
|-------|--------|
| Duplicate detection | ✅ Slug + exact match |
| Atomic writes | ✅ Writes to temp file, `os.replace()` for atomic swap |
| Backup before write | ❌ No `.bak` files |
| Schema validation | ✅ Auto-corrects invalid `status` → `Backlog`, invalid `platform` → `Steam` |

### Git Hygiene

| Check | Status |
|-------|--------|
| `.gitignore` for secrets/cache | ✅ |
| Generated files not committed | ⚠️ `Games/` and `games.csv` are ~67KB and growing |
| `Games.base` committed | ✅ (config, should be tracked) |

---

## 4. Architecture Review

### Data Flow

```
Steam API → steam_games.json (persistent cache)
                ↓
           import_state.json (tracks status per appid)
                ↓
           IGDB API → igdb_cache.json (query cache)
                ↓
           games.csv (single source of truth for library)
                ↓
           Games/*.md (Obsidian notes, generated)
                ↓
           Games.base (Obsidian Bases views, config)
```

### The CSV Problem

`games.csv` is the **single source of truth**:
- Re-written entirely on every `save_csv()`
- Not indexed (O(n) lookups)
- ~~Missing the `steam_app_id` foreign key~~ ✅ Fixed
- Not version-control friendly (full file changes on every import)

### Cache Coherence

Three separate JSON caches with no cross-referencing:
- `steam_games.json` — what Steam says you own
- `igdb_cache.json` — what IGDB returned for queries
- `import_state.json` — what we've processed

These can drift:
- ~~You `remove` a game from CSV → `import_state` still says `imported`~~ ✅ Fixed — now sets `dropped`
- You manually edit CSV → `import_state` doesn't know
- IGDB updates data → `igdb_cache` is stale

---

## 5. Recommendations (Prioritized)

### 🔴 High Priority

All high-priority items have been addressed. See fixed items above.

### 🟡 Medium Priority

**5. Replace `"error"` sentinel with exceptions**

### 🟡 Medium Priority

**5. Replace `"error"` sentinel with exceptions**
~~Returning `"error"` as a string is fragile.~~
**Fixed** — `search_igdb_by_steam_appid()` now raises `IGDBError` on API failure. Callers use `try/except`.

**6. Load CSV once per command**
~~Pass `rows` as a parameter instead of reloading in loops.~~
**Fixed** — `cmd_import_steam` now loads CSV once before the loop.

**7. Add `status` command for import_state**
```bash
python3 games.py import-status
# → Imported: 140  Missing: 12  Error: 3  Skipped: 45
```

**8. Atomic CSV writes**
~~`save_csv` overwrites in-place.~~
**Fixed** — now writes to a temp file and uses `os.replace()` for atomic swap.
```python
def save_csv(rows, ...):
    import tempfile
    with tempfile.NamedTemporaryFile("w", delete=False, ...) as f:
        writer = csv.DictWriter(f, ...)
        ...
    os.replace(tmp_path, CSV_FILE)  # atomic on POSIX
```

### 🟢 Low Priority

**9. Add type hints**
At least to the core data structures.

**10. Extract constants to a config file**
`AUTO_SKIP_APPIDS`, `AUTO_SKIP_NAMES`, `PLATFORM_ALIASES` could live in a `.yaml` or `.json` config.

**11. Add `--status` to `import-steam`**
~~Currently `-s` works but isn't very useful since Steam games are all PC.~~
**Already works** — `-s Backlog` exists and is functional.

**12. Consider `toml` or `json` for the main library**
If CSV friction becomes annoying, a structured format with `steam_app_id` as key would be cleaner.

---

## Overall Grade

| Category | Score | Notes |
|----------|-------|-------|
| Functionality | A- | Full CRUD, Steam import, dedup, merge, skip/unskip, stats, clean |
| Code Quality | B+ | Clean structure; remaining gaps are type hints and O(n) scans |
| Error Handling | A- | Robust retry, atomic writes, auto-correction, exception-based errors |
| Architecture | B+ | Persistent caches, import state tracking, CSV with foreign key |
| Maintainability | B+ | Single file, ~1100 lines; well-organized but getting long |

**Bottom line:** This is a polished personal tool. The core architecture (caches, state tracking, CSV with `steam_app_id`) is solid. Remaining items are type hints, config extraction, and optional auth-error handling.
