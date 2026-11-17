#!/usr/bin/env python3
"""games.py — manage your Obsidian game library"""

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import jinja2
import requests

# ── Retry helper ──────────────────────────────────────────────────────────────

class IGDBError(Exception):
    pass


def request_with_retry(method, url, **kwargs):
    """Exponential backoff. 429 = unlimited retries capped at 64 s.
    Other errors retried 3 times then raise IGDBError."""
    attempt = 0
    while True:
        try:
            r = requests.request(method, url, **kwargs)
        except requests.exceptions.RequestException as e:
            if attempt >= 3:
                raise IGDBError(f"Network error after 3 retries: {e}")
            delay = min(2 ** attempt, 64)
            print(f"  Network error — retrying in {delay}s...")
            time.sleep(delay)
            attempt += 1
            continue

        if r.status_code == 429:
            delay = min(2 ** attempt, 64)
            print(f"  Rate limited (429) — retrying in {delay}s...")
            time.sleep(delay)
            attempt += 1
            continue

        if 500 <= r.status_code < 600:
            if attempt >= 3:
                raise IGDBError(f"Server error {r.status_code} after 3 retries")
            delay = min(2 ** attempt, 64)
            print(f"  Server error ({r.status_code}) — retrying in {delay}s...")
            time.sleep(delay)
            attempt += 1
            continue

        r.raise_for_status()
        return r


# ── Constants ─────────────────────────────────────────────────────────────────

IGDB_BASE     = "https://api.igdb.com/v4"
STEAM_API     = "https://api.steampowered.com"
COVER_URL     = "https://images.igdb.com/igdb/image/upload/t_cover_big/{image_id}.jpg"
CSV_FILE       = "games.csv"
OUTPUT_DIR     = "Games"
TEMPLATE_FILE  = "Templates/game-note-template.md"
CACHE_DIR      = ".cache"
STEAM_GAMES    = os.path.join(CACHE_DIR, "steam_games.json")
IGDB_CACHE     = os.path.join(CACHE_DIR, "igdb_cache.json")
IMPORT_STATE   = os.path.join(CACHE_DIR, "import_state.json")

# Auto-skip known non-games (Steam tools, redistributables, etc.)
AUTO_SKIP_NAMES = (
    "redistributable", "sdk", "dedicated server", "server files",
    "beta", "test", "editor", "launcher", "workshop",
    "visual c++", "directx", "dotnet", "framework",
)
AUTO_SKIP_APPIDS = {
    "228980",   # Steamworks Common Redistributables
    "228990",   # DirectX (various)
    "231980",   # .NET Framework
    "232250",   # Steam Linux Runtime
    "1070560",  # Steam Linux Runtime - Soldier
    "1391110",  # Steam Linux Runtime - Sniper
    "1628350",  # Steam Linux Runtime - Scout
    "1887720",  # Proton EasyAntiCheat Runtime
    "1493710",  # Proton Experimental
}

CSV_FIELDS = [
    "igdb_id", "steam_app_id", "title", "genres", "platform", "release_date",
    "cover", "metacritic_score", "publishers", "developers", "status",
]

PLATFORM_ALIASES = {
    "pc":  "Steam",
    "ps4": "PlayStation 4",
    "ps5": "PlayStation 5",
    "ns":  "Nintendo Switch",
    "ns2": "Nintendo Switch 2",
}

VALID_STATUSES  = ["Backlog", "Playing", "Beaten", "Wishlist", "Dropped"]

_token: dict = {}

# ── Environment / credentials ─────────────────────────────────────────────────

def _load_json(path, default=None):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default if default is not None else {}


def _save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)


def load_env():
    path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())


def credentials():
    cid = os.environ.get("IGDB_CLIENT_ID", "")
    sec = os.environ.get("IGDB_CLIENT_SECRET", "")
    if not cid or not sec:
        print("Missing credentials — copy .env.example to .env and fill in your Twitch keys.")
        print("Get them at: https://dev.twitch.tv/console/apps")
        sys.exit(1)
    return cid, sec


def steam_credentials():
    key = os.environ.get("STEAM_API_KEY", "")
    sid = os.environ.get("STEAM_ID", "")
    if not key or not sid:
        print("Missing Steam credentials — copy .env.example to .env and fill in your Steam API key and SteamID64.")
        print("Get your API key at: https://steamcommunity.com/dev/apikey")
        print("Find your SteamID64 at: https://steamid.io/")
        sys.exit(1)
    return key, sid

# ── IGDB ──────────────────────────────────────────────────────────────────────

def get_token():
    if _token.get("value") and _token.get("expires_at", 0) > time.time():
        return _token["value"]
    cid, sec = credentials()
    r = request_with_retry("POST", "https://id.twitch.tv/oauth2/token", params={
        "client_id": cid, "client_secret": sec, "grant_type": "client_credentials",
    })
    data = r.json()
    _token["value"]      = data["access_token"]
    _token["expires_at"] = time.time() + data["expires_in"] - 60
    return _token["value"]


def igdb_query(endpoint, query, use_cache=True):
    cache = _load_json(IGDB_CACHE)
    key = f"{endpoint}:{query.strip()}"
    if use_cache and key in cache:
        return cache[key]
    cid, _ = credentials()
    try:
        r = request_with_retry(
            "POST",
            f"{IGDB_BASE}/{endpoint}",
            headers={"Client-ID": cid, "Authorization": f"Bearer {get_token()}"},
            data=query,
        )
    except IGDBError as e:
        print(f"  IGDB API error: {e}")
        return None
    data = r.json()
    if use_cache:
        cache[key] = data
        _save_json(IGDB_CACHE, cache)
    return data


def search_game(title, use_cache=True):
    escaped = title.replace('"', '\\"')
    return igdb_query("games", f"""
        fields name, genres.name, platforms.name, first_release_date,
               cover.image_id, aggregated_rating,
               involved_companies.company.name,
               involved_companies.publisher,
               involved_companies.developer;
        search "{escaped}";
        limit 8;
    """, use_cache=use_cache)


def search_igdb_by_steam_appid(appid, use_cache=True):
    """Return full IGDB game dict by Steam App ID, or None if not found.
    Raises IGDBError on API failure."""
    external = igdb_query("external_games", f"""
        fields game;
        where uid = "{appid}" & category = 1;
        limit 1;
    """, use_cache=use_cache)
    if external is None:
        raise IGDBError("external_games query failed")
    if not external or not external[0].get("game"):
        return None
    game_id = external[0]["game"]
    results = igdb_query("games", f"""
        fields name, genres.name, platforms.name, first_release_date,
               cover.image_id, aggregated_rating,
               involved_companies.company.name,
               involved_companies.publisher,
               involved_companies.developer;
        where id = {game_id};
    """, use_cache=use_cache)
    if results is None:
        raise IGDBError("games query by id failed")
    return results[0] if results else None


def pick_result(results, auto_first=False):
    if not results:
        print("No results found.")
        return None
    if len(results) == 1:
        return results[0]
    if auto_first:
        print(f"  → Auto-selected: {results[0]['name']}")
        return results[0]
    print()
    for i, g in enumerate(results, 1):
        year  = ""
        if g.get("first_release_date"):
            year = f" ({datetime.fromtimestamp(g['first_release_date'], tz=timezone.utc).year})"
        plats = ", ".join(p["name"] for p in g.get("platforms", []))
        print(f"  {i}. {g['name']}{year}  [{plats}]")
    choice = input("\nPick a number (or 0 to cancel): ").strip()
    if not choice.isdigit() or int(choice) == 0:
        return None
    idx = int(choice) - 1
    return results[idx] if idx < len(results) else None


def _is_auto_skip(appid, name):
    if appid in AUTO_SKIP_APPIDS:
        return True
    lower = name.lower()
    return any(p in lower for p in AUTO_SKIP_NAMES)


def fetch_steam_library(include_free=False, use_cache=True):
    cache = _load_json(STEAM_GAMES, {})
    now = datetime.now().isoformat()

    if use_cache and cache:
        print(f"Using cached Steam library ({len(cache)} games ever seen).")
        return cache

    key, sid = steam_credentials()
    params = {
        "key": key,
        "steamid": sid,
        "include_appinfo": "1",
        "format": "json",
    }
    if include_free:
        params["include_played_free_games"] = "1"
    r = request_with_retry("GET", f"{STEAM_API}/IPlayerService/GetOwnedGames/v1/", params=params, timeout=30)
    data = r.json().get("response", {})
    games = data.get("games", [])
    if not games:
        count = data.get("game_count", 0)
        if count == 0:
            print("Warning: Steam returned 0 games. Is your profile's game details set to public?")
            print("Check: Steam → Edit Profile → Privacy Settings → Game details → Public")
        return cache

    for g in games:
        appid = str(g.get("appid", ""))
        if not appid:
            continue
        entry = cache.get(appid, {})
        entry["name"] = g.get("name", entry.get("name", ""))
        entry["playtime_forever"] = g.get("playtime_forever", entry.get("playtime_forever", 0))
        entry["last_seen"] = now
        if "first_seen" not in entry:
            entry["first_seen"] = now
        cache[appid] = entry

    _save_json(STEAM_GAMES, cache)
    print(f"Fetched and merged Steam library ({len(games)} current, {len(cache)} total ever seen).")
    return cache


def build_row(game, platform, status, steam_app_id=""):
    genres       = "|".join(g["name"] for g in game.get("genres", []))
    release_date = ""
    if game.get("first_release_date"):
        release_date = datetime.fromtimestamp(
            game["first_release_date"], tz=timezone.utc
        ).strftime("%Y-%m-%d")
    cover = ""
    if game.get("cover", {}).get("image_id"):
        cover = COVER_URL.format(image_id=game["cover"]["image_id"])
    score = ""
    if game.get("aggregated_rating"):
        score = str(round(game["aggregated_rating"]))
    publishers, developers = [], []
    for ic in game.get("involved_companies", []):
        name = ic.get("company", {}).get("name", "")
        if ic.get("publisher"): publishers.append(name)
        if ic.get("developer"): developers.append(name)
    return {
        "igdb_id":          str(game.get("id", "")),
        "steam_app_id":     steam_app_id,
        "title":            game["name"],
        "genres":           genres,
        "platform":         platform,
        "release_date":     release_date,
        "cover":            cover,
        "metacritic_score": score,
        "publishers":       "|".join(publishers),
        "developers":       "|".join(developers),
        "status":           status,
    }

# ── CSV ───────────────────────────────────────────────────────────────────────

def load_csv():
    if not os.path.exists(CSV_FILE):
        return []
    with open(CSV_FILE, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    # One-time migration: old CSV without steam_app_id column
    if rows and "steam_app_id" not in rows[0]:
        print("Migrating CSV to add steam_app_id column...")
        state = _load_json(IMPORT_STATE, {})
        title_to_appid = {
            info.get("title", "").lower(): appid
            for appid, info in state.items()
            if info.get("status") == "imported"
        }
        for row in rows:
            appid = title_to_appid.get(row.get("title", "").lower(), "")
            row["steam_app_id"] = appid
        save_csv(rows)
        print("Migration complete.")

    # Ensure all rows have the key (forward compat)
    for row in rows:
        row.setdefault("steam_app_id", "")

    # schema validation + auto-correction
    fixed = False
    valid_platforms = set(PLATFORM_ALIASES.values())
    for i, row in enumerate(rows, start=2):
        title = row.get("title", "").strip()
        if not title:
            print(f"Warning: row {i} has no title — skipping in render.", file=sys.stderr)
        status = row.get("status", "").strip()
        if status and status not in VALID_STATUSES:
            print(
                f"Warning: row {i} ('{title}') has invalid status '{status}'. "
                f"Auto-corrected to 'Backlog'.",
                file=sys.stderr,
            )
            row["status"] = "Backlog"
            fixed = True
        platform = row.get("platform", "").strip()
        if platform and platform not in valid_platforms:
            print(
                f"Warning: row {i} ('{title}') has invalid platform '{platform}'. "
                f"Auto-corrected to 'Steam'.",
                file=sys.stderr,
            )
            row["platform"] = "Steam"
            fixed = True
    if fixed:
        save_csv(rows)
    return rows


def save_csv(rows, dry_run=False):
    if dry_run:
        print(f"\n[DRY-RUN] Would write {len(rows)} row(s) to '{CSV_FILE}'")
        return
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(tmp, CSV_FILE)
    except Exception:
        os.remove(tmp)
        raise

# ── Rendering ─────────────────────────────────────────────────────────────────

def slugify(text):
    text = text.lower()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_]+', '-', text)
    text = re.sub(r'-+', '-', text)
    return text.strip('-')


def make_filename(row):
    slug    = slugify(row.get("title", "untitled"))
    igdb_id = row.get("igdb_id", "").strip()
    year    = row.get("release_date", "")[:4]
    parts   = [p for p in [year, slug, igdb_id] if p]
    return "-".join(parts) + ".md"


def render_row(template_text, row):
    env = jinja2.Environment(trim_blocks=True, keep_trailing_newline=True)

    def yaml_filter(value):
        if not value:
            return ""
        special = (':', '#', '{', '}', '[', ']', '&', '*', '!', '|', '>', "'", '"')
        if any(c in value for c in special):
            escaped = str(value).replace('"', '\\"')
            return f'"{escaped}"'
        return str(value)

    env.filters["yaml"] = yaml_filter

    context = dict(row)
    for field in ("genres", "publishers", "developers"):
        value = row.get(field, "")
        context[f"{field}_list"] = [v.strip() for v in value.split("|") if v.strip()]

    template = env.from_string(template_text)
    return template.render(context)


def _load_template():
    with open(TEMPLATE_FILE, encoding="utf-8") as f:
        return f.read()


def render_one(row, dry_run=False, template_text=None):
    """Render a single note. Returns the written filename."""
    title = row.get("title", "").strip()
    if not title:
        return None
    if template_text is None:
        template_text = _load_template()
    filename = os.path.join(OUTPUT_DIR, make_filename(row))
    if dry_run:
        print(f"  [DRY-RUN] Would write: {filename}")
        return filename
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(filename, "w", encoding="utf-8") as out:
        out.write(render_row(template_text, row))
    print(f"  {filename}")
    return filename


def render_all(rows=None, dry_run=False):
    template = _load_template()
    if rows is None:
        rows = load_csv()
    count = 0
    for row in rows:
        if render_one(row, dry_run=dry_run, template_text=template):
            count += 1
    action = "Would render" if dry_run else "Rendered"
    print(f"\n{action} {count} note(s) in '{OUTPUT_DIR}/'")

# ── Helpers ───────────────────────────────────────────────────────────────────

def _find_existing(rows, title):
    """Find a row by exact lowercase match, then by slug match."""
    lower = title.lower()
    for r in rows:
        if r["title"].lower() == lower:
            return r, False
    slug = slugify(title)
    for r in rows:
        if slugify(r["title"]) == slug:
            return r, True
    return None, False


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_add(args):
    rows     = load_csv()
    existing, slug_match = _find_existing(rows, args.title)
    if existing:
        match_type = " (slug match)" if slug_match else ""
        print(f"'{existing['title']}' is already in your library{match_type} (status: {existing['status']}).")
        print("Use the 'update' command to re-fetch and update it.")
        sys.exit(0)

    print(f"Searching IGDB for: {args.title}")
    game = pick_result(search_game(args.title), auto_first=args.first)
    if not game:
        print("Cancelled.")
        sys.exit(0)

    row = build_row(game, PLATFORM_ALIASES[args.platform], args.status.capitalize())
    _print_row(row)

    if args.dry_run:
        print("\n[DRY-RUN] Previewing add operation...")
        save_csv(rows + [row], dry_run=True)
        render_one(row, dry_run=True)
        print(f"\n[DRY-RUN] Would add: {row['title']}")
        return

    if not args.yes and input("\nAdd to library? [Y/n] ").strip().lower() == "n":
        print("Cancelled.")
        sys.exit(0)

    save_csv(rows + [row])
    render_one(row)
    print(f"\nAdded: {row['title']}")


def cmd_update(args):
    rows     = load_csv()
    existing, slug_match = _find_existing(rows, args.title)
    if not existing:
        print(f"'{args.title}' not found. Use the 'add' command to add it first.")
        sys.exit(1)
    if slug_match:
        print(f"[Note: matched '{existing['title']}' by slug]")

    print(f"Updating '{existing['title']}'...")
    print(f"Searching IGDB for: {args.title}")
    game = pick_result(search_game(args.title), auto_first=args.first)
    if not game:
        print("Cancelled.")
        sys.exit(0)

    platform = PLATFORM_ALIASES[args.platform] if args.platform else existing.get("platform", PLATFORM_ALIASES["pc"])
    status   = args.status.capitalize() if args.status else existing.get("status", "Backlog")
    row      = build_row(game, platform, status)
    _print_row(row)

    updated_rows = [r for r in rows if r["title"].lower() != row["title"].lower()] + [row]
    old_filename = os.path.join(OUTPUT_DIR, make_filename(existing))

    if args.dry_run:
        print("\n[DRY-RUN] Previewing update operation...")
        save_csv(updated_rows, dry_run=True)
        render_one(row, dry_run=True)
        print(f"\n[DRY-RUN] Would update: {row['title']}")
        return

    if not args.yes and input("\nUpdate? [Y/n] ").strip().lower() == "n":
        print("Cancelled.")
        sys.exit(0)

    save_csv(updated_rows)
    new_filename = render_one(row)
    if new_filename and old_filename != new_filename and os.path.exists(old_filename):
        os.remove(old_filename)
        print(f"  Removed old: {old_filename}")
    print(f"\nUpdated: {row['title']}")


def cmd_render(args):
    render_all(dry_run=args.dry_run)


def cmd_list(args):
    rows = load_csv()
    if args.status:
        rows = [r for r in rows if r["status"].lower() == args.status.lower()]
    if args.platform:
        rows = [r for r in rows if r["platform"].lower() == args.platform.lower()]
    if args.query:
        q = args.query.lower()
        rows = [r for r in rows if q in r["title"].lower()]

    if not rows:
        print("No games match your criteria.")
        return

    print(f"\n  {'Title':<36} {'Status':<10} {'Platform':<18} {'Score':<6}")
    print("  " + "-" * 72)
    for r in rows:
        score = r.get("metacritic_score", "") or "-"
        print(f"  {r['title']:<36} {r['status']:<10} {r['platform']:<18} {score:<6}")
    print(f"\n  Total: {len(rows)} game(s)")


def cmd_remove(args):
    rows = load_csv()
    existing, slug_match = _find_existing(rows, args.title)
    if not existing:
        print(f"'{args.title}' not found.")
        sys.exit(1)
    if slug_match:
        print(f"[Note: matched '{existing['title']}' by slug]")

    remaining = [r for r in rows if r["title"].lower() != existing["title"].lower()]
    filename = os.path.join(OUTPUT_DIR, make_filename(existing))

    if args.dry_run:
        print(f"\n[DRY-RUN] Would remove: {existing['title']}")
        save_csv(remaining, dry_run=True)
        if os.path.exists(filename):
            print(f"  [DRY-RUN] Would delete: {filename}")
        return

    if not args.yes and input(f"\nRemove '{existing['title']}'? [y/N] ").strip().lower() != "y":
        print("Cancelled.")
        sys.exit(0)

    save_csv(remaining)
    if os.path.exists(filename):
        os.remove(filename)
        print(f"  Deleted: {filename}")

    # Sync import_state: mark as dropped so it's not auto-re-imported
    appid = existing.get("steam_app_id", "").strip()
    if appid:
        state = _load_json(IMPORT_STATE, {})
        state[appid] = {
            "status": "dropped",
            "title": existing["title"],
            "updated_at": datetime.now().isoformat(),
        }
        _save_json(IMPORT_STATE, state)

    print(f"\nRemoved: {existing['title']}")


def cmd_move(args):
    rows = load_csv()
    existing, slug_match = _find_existing(rows, args.title)
    if not existing:
        print(f"'{args.title}' not found.")
        sys.exit(1)
    if slug_match:
        print(f"[Note: matched '{existing['title']}' by slug]")

    changed = []
    new_platform = PLATFORM_ALIASES.get(args.platform, existing["platform"])
    new_status = args.status.capitalize() if args.status else existing["status"]

    if new_platform == existing["platform"] and new_status == existing["status"]:
        print(f"No change for '{existing['title']}'.")
        return

    for r in rows:
        if r["title"].lower() == existing["title"].lower():
            r["platform"] = new_platform
            r["status"] = new_status
        changed.append(r)

    if args.dry_run:
        print(f"\n[DRY-RUN] Would move: {existing['title']}")
        print(f"  Platform: {existing['platform']} → {new_platform}")
        print(f"  Status:   {existing['status']} → {new_status}")
        return

    save_csv(changed)
    render_one(existing)
    print(f"\nMoved: {existing['title']}")
    print(f"  Platform: {new_platform}")
    print(f"  Status:   {new_status}")


def cmd_merge(args):
    rows = load_csv()
    keep, slug_match_a = _find_existing(rows, args.keep)
    drop, slug_match_b = _find_existing(rows, args.drop)
    if not keep:
        print(f"'{args.keep}' not found.")
        sys.exit(1)
    if not drop:
        print(f"'{args.drop}' not found.")
        sys.exit(1)
    if slug_match_a:
        print(f"[Note: matched keep '{keep['title']}' by slug]")
    if slug_match_b:
        print(f"[Note: matched drop '{drop['title']}' by slug]")

    if keep["title"].lower() == drop["title"].lower():
        print("Cannot merge a game with itself.")
        sys.exit(1)

    print(f"\nKeep:  {keep['title']}")
    print(f"Drop:  {drop['title']}")

    if args.dry_run:
        print("\n[DRY-RUN] Would merge:")
        print(f"  Keep: {keep['title']}")
        print(f"  Drop: {drop['title']}")
        return

    if not args.yes and input("\nConfirm merge? [y/N] ").strip().lower() != "y":
        print("Cancelled.")
        sys.exit(0)

    remaining = [r for r in rows if r["title"].lower() != drop["title"].lower()]
    drop_file = os.path.join(OUTPUT_DIR, make_filename(drop))
    if os.path.exists(drop_file):
        os.remove(drop_file)
        print(f"  Deleted: {drop_file}")

    save_csv(remaining)
    print(f"\nMerged into: {keep['title']}")


def cmd_import(args):
    if not os.path.exists(args.file):
        print(f"File not found: {args.file}")
        sys.exit(1)

    with open(args.file, encoding="utf-8") as f:
        titles = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]

    if not titles:
        print("No titles found in file.")
        sys.exit(0)

    rows = load_csv()
    added, skipped = 0, 0
    platform = PLATFORM_ALIASES[args.platform]
    status = args.status.capitalize()

    for title in titles:
        existing, _ = _find_existing(rows, title)
        if existing:
            print(f"  Skip: '{title}' already exists as '{existing['title']}'")
            skipped += 1
            continue

        print(f"  Searching: {title}")
        game = pick_result(search_game(title), auto_first=args.first)
        if not game:
            print(f"  Skip: no results for '{title}'")
            skipped += 1
            continue

        row = build_row(game, platform, status)
        rows.append(row)
        print(f"  Found: {row['title']}")
        added += 1
        if not args.dry_run:
            render_one(row)

    if added == 0:
        print("\nNo games were added.")
        return

    if args.dry_run:
        print(f"\n[DRY-RUN] Would add {added} game(s), skip {skipped}")
        save_csv(rows, dry_run=True)
        return

    if not args.yes and input(f"\nAdd {added} game(s) to library? [Y/n] ").strip().lower() == "n":
        print("Cancelled.")
        sys.exit(0)

    save_csv(rows)
    print(f"\nAdded {added} game(s). Skipped {skipped}.")


def cmd_import_steam(args):
    state = _load_json(IMPORT_STATE, {})
    platform = PLATFORM_ALIASES[args.platform]
    status = args.status.capitalize()
    use_igdb_cache = not args.refresh_igdb

    print("Fetching Steam library...")
    steam_games = fetch_steam_library(include_free=args.include_free, use_cache=not args.refresh_steam)
    if not steam_games:
        print("No Steam games available.")
        sys.exit(0)

    # Build candidate list: all games from cache that aren't yet resolved
    candidates = []
    for appid, info in sorted(
        steam_games.items(),
        key=lambda x: x[1].get("playtime_forever", 0),
        reverse=True,
    ):
        name = info.get("name", "").strip()
        if not name:
            continue

        st = state.get(appid, {})
        st_status = st.get("status")

        if st_status in ("imported", "skipped"):
            continue
        if st_status == "dropped" and not args.include_dropped:
            continue

        if _is_auto_skip(appid, name):
            state[appid] = {"status": "skipped", "title": name, "reason": "auto-skip", "updated_at": datetime.now().isoformat()}
            continue

        candidates.append((appid, name))

    if not candidates:
        # Sync any CSV entries back to state (in case manual additions match Steam games)
        rows = load_csv()
        for appid, info in steam_games.items():
            name = info.get("name", "").strip()
            existing, _ = _find_existing(rows, name)
            if existing and state.get(appid, {}).get("status") != "imported":
                state[appid] = {"status": "imported", "title": existing["title"], "updated_at": datetime.now().isoformat()}
        _save_json(IMPORT_STATE, state)
        print("\nNo new Steam games to process.")
        return

    print(f"\nFound {len(candidates)} Steam game(s) to process.")
    added, missing, errored = 0, 0, 0
    rows = load_csv()

    for appid, title in candidates:
        existing, _ = _find_existing(rows, title)
        if existing:
            state[appid] = {"status": "imported", "title": existing["title"], "updated_at": datetime.now().isoformat()}
            continue

        prev = state.get(appid, {})
        prev_status = prev.get("status")
        if prev_status == "missing":
            print(f"  Retrying (was missing): {title}")
        elif prev_status == "error":
            print(f"  Retrying (was error): {title}")
        else:
            print(f"  Searching: {title}")

        try:
            game = search_igdb_by_steam_appid(appid, use_cache=use_igdb_cache)
        except IGDBError as e:
            print(f"  IGDB API error: {e}")
            state[appid] = {"status": "error", "title": title, "error": str(e), "updated_at": datetime.now().isoformat()}
            errored += 1
            continue
        if game:
            print(f"    → Matched by Steam App ID")
        else:
            results = search_game(title, use_cache=use_igdb_cache)
            if results is None:
                state[appid] = {"status": "error", "title": title, "error": "IGDB search error", "updated_at": datetime.now().isoformat()}
                errored += 1
                continue
            game = pick_result(results, auto_first=args.first)
        if not game:
            state[appid] = {"status": "missing", "title": title, "updated_at": datetime.now().isoformat()}
            missing += 1
            continue

        row = build_row(game, platform, status, steam_app_id=appid)
        rows.append(row)
        print(f"  Found: {row['title']}")
        added += 1
        state[appid] = {"status": "imported", "title": row["title"], "igdb_id": row["igdb_id"], "updated_at": datetime.now().isoformat()}

        if not args.dry_run:
            save_csv(rows)
            render_one(row)
            _save_json(IMPORT_STATE, state)

    if args.dry_run:
        print(f"\n[DRY-RUN] Would add {added} game(s), missing {missing}, error {errored}")
        save_csv(load_csv(), dry_run=True)
    else:
        print(f"\nAdded {added} game(s). Missing: {missing}. Errors: {errored}.")

    _save_json(IMPORT_STATE, state)


def cmd_stats(_args):
    from collections import Counter

    rows = load_csv()
    if not rows:
        print("Library is empty.")
        return

    total = len(rows)
    by_status = Counter(r["status"] for r in rows)
    by_platform = Counter(r["platform"] for r in rows)

    all_genres = []
    for r in rows:
        all_genres.extend(g.strip() for g in r.get("genres", "").split("|") if g.strip())
    by_genre = Counter(all_genres)

    print(f"\n  Total games: {total}")
    print(f"\n  By status:")
    for s in VALID_STATUSES:
        count = by_status.get(s, 0)
        bar = "█" * count
        print(f"    {s:<10} {count:>3} {bar}")

    print(f"\n  By platform:")
    for plat, count in by_platform.most_common():
        print(f"    {plat:<18} {count:>3}")

    print(f"\n  Top genres:")
    for genre, count in by_genre.most_common(5):
        print(f"    {genre:<25} {count:>3}")

    scores = [int(r["metacritic_score"]) for r in rows if r.get("metacritic_score", "").strip()]
    if scores:
        avg = sum(scores) / len(scores)
        print(f"\n  Average score: {avg:.1f}  (from {len(scores)} rated)")

    print(f"\n  Platform aliases:")
    for alias, name in PLATFORM_ALIASES.items():
        print(f"    {alias:<4} → {name}")


def cmd_clean(args):
    rows = load_csv()
    expected = {make_filename(r) for r in rows if r.get("title", "").strip()}
    removed = 0
    orphans = []

    if os.path.isdir(OUTPUT_DIR):
        for name in os.listdir(OUTPUT_DIR):
            if not name.endswith(".md"):
                continue
            if name not in expected:
                path = os.path.join(OUTPUT_DIR, name)
                orphans.append(path)

    if not orphans:
        print("No orphan notes found.")
        return

    if args.dry_run:
        print(f"[DRY-RUN] Would remove {len(orphans)} orphan note(s):")
        for p in orphans:
            print(f"  {p}")
        return

    if not args.yes and input(f"Remove {len(orphans)} orphan note(s)? [y/N] ").strip().lower() != "y":
        print("Cancelled.")
        return

    for p in orphans:
        os.remove(p)
        print(f"  Removed: {p}")
        removed += 1
    print(f"\nRemoved {removed} orphan note(s).")


def cmd_skip(args):
    state = _load_json(IMPORT_STATE, {})
    appid = args.appid.strip()
    if not appid.isdigit():
        print(f"Invalid app ID: '{appid}' — must be numeric.")
        sys.exit(1)
    state[appid] = {
        "status": "skipped",
        "title": args.title or "",
        "reason": "manual",
        "updated_at": datetime.now().isoformat(),
    }
    _save_json(IMPORT_STATE, state)
    print(f"Skipped: {appid}" + (f" ({args.title})" if args.title else ""))


def cmd_unskip(args):
    state = _load_json(IMPORT_STATE, {})
    appid = args.appid.strip()
    if appid not in state:
        print(f"App ID {appid} not found in import state.")
        sys.exit(1)
    if state[appid].get("status") != "skipped":
        print(f"App ID {appid} is not skipped (status: {state[appid].get('status')}).")
        sys.exit(1)
    del state[appid]
    _save_json(IMPORT_STATE, state)
    print(f"Unskipped: {appid}")


def _print_row(row):
    print(f"\n  Title:    {row['title']}")
    print(f"  Platform: {row['platform']}")
    print(f"  Genres:   {row['genres']}")
    print(f"  Released: {row['release_date']}")
    print(f"  Score:    {row['metacritic_score']}")
    print(f"  Status:   {row['status']}")

# ── Argument parsing ──────────────────────────────────────────────────────────

def main():
    load_env()

    platform_choices = "  ".join(f"{k} → {v}" for k, v in PLATFORM_ALIASES.items())
    status_choices   = ", ".join(VALID_STATUSES)

    parser = argparse.ArgumentParser(
        prog="games.py",
        description="Manage your Obsidian game library.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    # ── add ──────────────────────────────────────────────────────────────────
    p_add = sub.add_parser(
        "add",
        help="Search IGDB and add a new game",
        description="Search IGDB for a game and add it to your library.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"platforms:  {platform_choices}\n"
            f"statuses:   {status_choices}"
        ),
    )
    p_add.add_argument("title", help="Game title to search on IGDB")
    p_add.add_argument(
        "-p", dest="platform", choices=PLATFORM_ALIASES, default="pc",
        metavar="PLATFORM",
        help=f"Platform alias (default: pc → Steam)",
    )
    p_add.add_argument(
        "-s", dest="status", default="Backlog",
        metavar="STATUS",
        help=f"Status (default: Backlog)",
    )
    p_add.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_add.add_argument(
        "--first", action="store_true",
        help="Auto-select the first IGDB result (non-interactive)",
    )
    p_add.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── update ───────────────────────────────────────────────────────────────
    p_upd = sub.add_parser(
        "update",
        help="Re-fetch from IGDB and update an existing entry",
        description="Re-fetch game data from IGDB and update an existing library entry.\n"
                    "Platform and status are preserved unless explicitly overridden.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"platforms:  {platform_choices}\n"
            f"statuses:   {status_choices}"
        ),
    )
    p_upd.add_argument("title", help="Title of the game to update (must exist in library)")
    p_upd.add_argument(
        "-p", dest="platform", choices=PLATFORM_ALIASES, default=None,
        metavar="PLATFORM",
        help="Override platform (keeps existing value if omitted)",
    )
    p_upd.add_argument(
        "-s", dest="status", default=None,
        metavar="STATUS",
        help="Override status (keeps existing value if omitted)",
    )
    p_upd.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_upd.add_argument(
        "--first", action="store_true",
        help="Auto-select the first IGDB result (non-interactive)",
    )
    p_upd.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── render ───────────────────────────────────────────────────────────────
    p_render = sub.add_parser(
        "render",
        help="Regenerate all .md notes from the CSV",
        description="Regenerate every .md file in Games/ from the current games.csv and template.",
    )
    p_render.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )

    # ── list ─────────────────────────────────────────────────────────────────
    p_list = sub.add_parser(
        "list",
        help="List games in your library",
        description="List all games or filter by status, platform, or title search.",
    )
    p_list.add_argument("query", nargs="?", help="Optional title substring to search for")
    p_list.add_argument(
        "--status", choices=VALID_STATUSES, metavar="STATUS",
        help="Filter by status",
    )
    p_list.add_argument(
        "--platform", choices=list(PLATFORM_ALIASES.values()), metavar="PLATFORM",
        help="Filter by platform",
    )

    # ── remove ───────────────────────────────────────────────────────────────
    p_rem = sub.add_parser(
        "remove",
        help="Remove a game from your library",
        description="Remove a game from the CSV and delete its note file.",
    )
    p_rem.add_argument("title", help="Title of the game to remove")
    p_rem.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_rem.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── move ─────────────────────────────────────────────────────────────────
    p_move = sub.add_parser(
        "move",
        help="Change platform or status without re-fetching IGDB",
        description="Change a game's platform or status. Does not hit the IGDB API.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"platforms:  {platform_choices}\n"
            f"statuses:   {status_choices}"
        ),
    )
    p_move.add_argument("title", help="Title of the game to move")
    p_move.add_argument(
        "-p", dest="platform", choices=PLATFORM_ALIASES, default=None,
        metavar="PLATFORM",
        help="New platform (keeps existing value if omitted)",
    )
    p_move.add_argument(
        "-s", dest="status", default=None,
        metavar="STATUS",
        help="New status (keeps existing value if omitted)",
    )
    p_move.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_move.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── merge ────────────────────────────────────────────────────────────────
    p_merge = sub.add_parser(
        "merge",
        help="Merge two duplicate entries",
        description="Remove the second entry and keep the first. Deletes the second's note file.",
    )
    p_merge.add_argument("keep", help="Title of the entry to keep")
    p_merge.add_argument("drop", help="Title of the entry to remove")
    p_merge.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_merge.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── import ───────────────────────────────────────────────────────────────
    p_imp = sub.add_parser(
        "import",
        help="Bulk import games from a text file",
        description="Read one game title per line from a file and add them all.",
    )
    p_imp.add_argument("file", help="Path to text file with one title per line")
    p_imp.add_argument(
        "-p", dest="platform", choices=PLATFORM_ALIASES, default="pc",
        metavar="PLATFORM",
        help=f"Platform alias for all imports (default: pc → Steam)",
    )
    p_imp.add_argument(
        "-s", dest="status", default="Backlog",
        metavar="STATUS",
        help=f"Status for all imports (default: Backlog)",
    )
    p_imp.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_imp.add_argument(
        "--first", action="store_true",
        help="Auto-select the first IGDB result for each title",
    )
    p_imp.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── import-steam ─────────────────────────────────────────────────────────
    p_steam = sub.add_parser(
        "import-steam",
        help="Import your Steam library",
        description="Fetch your owned games from Steam and add them via IGDB search.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Requires STEAM_API_KEY and STEAM_ID in .env\n"
            "Get API key: https://steamcommunity.com/dev/apikey\n"
            "Find SteamID64: https://steamid.io/"
        ),
    )
    p_steam.add_argument(
        "-p", dest="platform", choices=PLATFORM_ALIASES, default="pc",
        metavar="PLATFORM",
        help=f"Platform alias (default: pc → Steam)",
    )
    p_steam.add_argument(
        "-s", dest="status", default="Backlog",
        metavar="STATUS",
        help=f"Status for all imports (default: Backlog)",
    )
    p_steam.add_argument(
        "--dry-run", action="store_true",
        help="Preview changes without writing to disk",
    )
    p_steam.add_argument(
        "--first", action="store_true",
        help="Auto-select the first IGDB result for each title",
    )

    p_steam.add_argument(
        "--include-free", action="store_true",
        help="Include free-to-play games (e.g. Destiny 2, Apex)",
    )
    p_steam.add_argument(
        "--refresh-steam", action="store_true",
        help="Force re-fetch from Steam API (ignore cached library)",
    )
    p_steam.add_argument(
        "--refresh-igdb", action="store_true",
        help="Force re-query IGDB for all games (ignore cached responses)",
    )
    p_steam.add_argument(
        "--include-dropped", action="store_true",
        help="Re-import games previously removed (dropped status)",
    )
    p_steam.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    # ── stats ────────────────────────────────────────────────────────────────
    sub.add_parser(
        "stats",
        help="Show library statistics",
        description="Show counts by status, platform, genre, and score averages.",
    )

    # ── skip ─────────────────────────────────────────────────────────────────
    p_skip = sub.add_parser(
        "skip",
        help="Mark a Steam app ID as skipped (not a game)",
        description="Manually mark a Steam app ID as skipped so it won't be imported.",
    )
    p_skip.add_argument("appid", help="Steam App ID to skip")
    p_skip.add_argument("title", nargs="?", help="Optional title for reference")

    # ── unskip ───────────────────────────────────────────────────────────────
    p_unskip = sub.add_parser(
        "unskip",
        help="Unskip a previously skipped Steam app ID",
        description="Remove a Steam app ID from the skipped list so it can be imported again.",
    )
    p_unskip.add_argument("appid", help="Steam App ID to unskip")

    # ── clean ────────────────────────────────────────────────────────────────
    p_clean = sub.add_parser(
        "clean",
        help="Remove notes for games no longer in the CSV",
        description="Delete Markdown files in Games/ that don't have a matching CSV row.",
    )
    p_clean.add_argument(
        "--dry-run", action="store_true",
        help="Preview orphan files without deleting",
    )
    p_clean.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip confirmation prompt",
    )

    args = parser.parse_args()
    {"add": cmd_add, "update": cmd_update, "render": cmd_render,
     "list": cmd_list, "remove": cmd_remove, "move": cmd_move,
     "merge": cmd_merge, "import": cmd_import,
     "import-steam": cmd_import_steam,
     "stats": cmd_stats, "clean": cmd_clean,
     "skip": cmd_skip, "unskip": cmd_unskip}[args.command](args)


if __name__ == "__main__":
    main()
