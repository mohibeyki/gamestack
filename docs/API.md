# HTTP API

The web app and other clients use the same JSON API under `/api/v1`. There is no login: a request names its profile with the `X-Gamestack-Profile` header (the numeric profile id from `GET /api/v1/profiles`). A missing, malformed or deleted profile gives `401`; another profile's ids give `404`. Errors are `{"detail": "message"}`. Timestamps (`started_at`, `last_played_at`, `earned_at`, ...) are ISO 8601 in UTC with an explicit offset, for example `2026-11-25T02:51:07.037487+00:00`; the fraction may be absent. Date-only fields (`finish_date`, `release_date`) are plain `YYYY-MM-DD` dates. Keep the server on a private network (see the README's Security section). Interactive docs (`/docs`) are off unless `ENABLE_DOCS=true`.

## Main endpoints

| Method and path | Purpose |
| --- | --- |
| `GET /profiles`, `POST /profiles`, `PATCH /profiles/{id}`, `DELETE /profiles/{id}` | Profiles (`{"profiles": [{"id", "name"}]}`); these need no header. |
| `GET /board` | `{"columns": [{"id", "name", "position", "cards": [Card]}], "syncing": ["steam", ...]}`. A card has `id`, `igdb_id`, `position`, `notes`, `user_rating`, `finish_date`, `game`, `stores` (one entry per Steam, PlayStation or GOG item with playtime and trophy or achievement progress) and `dlc`. |
| `PATCH /cards/{id}/move`, `PATCH /cards/{id}`, `POST/PATCH/DELETE /columns...` | Move and edit cards, manage statuses. A move (`{"target_column_id", "before_card_id"?}`) returns `{"ok", "card_id", "column_id", "position", "card"}`, where `card` is the moved card in the same shape as the cards in `GET /board` (its `position` is the new one), so clients need not reload the board; positions of the other cards in both columns change too. |
| `POST /cards/move` | Move several cards to one status at once (see below). |
| `DELETE /cards/{id}`, `POST /cards/delete` | Remove one or several games from the library (see "Removing games"). |
| `GET /igdb/search?q=`, `POST /games` | Find an IGDB game and add it to the library. |
| `GET /games/{igdb_id}` | One game: `game`, `igdb_data`, `card`, `stores`, `dlc`. |
| `GET /activity?days=90` | Playtime gained per UTC day and per game (see Playtime history below). |
| `GET /games/{igdb_id}/activity` | Cumulative playtime of one game over time (see below). |
| `GET /review/{year}` | Year in review of the profile (see below). |
| `GET /upcoming` | Library games releasing soon, grouped by month (see below). |
| `GET /stats` | Library statistics, including the `achievements` block below. |
| `GET /integrations` | Which stores are connected (never secrets). `steam.import_wishlist` (boolean, default `true`) is the profile's wishlist setting. |
| `PUT /integrations/steam/settings` | `{"import_wishlist": bool}` (fields left out are unchanged; credentials are kept) returns `{"import_wishlist"}`. |
| `POST /sync/steam`, `/sync/psn`, `/sync/gog` | Start a sync: `202 {"id", "status"}`; `409` when one is running or the store is not connected. |
| `GET /sync/runs`, `GET /sync/runs/{id}` | `{"id", "platform", "status": "queued/running/completed/failed", "started_at", "finished_at", "summary", "error_message"}`; `summary.skipped_sources` lists parts that were skipped (`{"source", "error"}`). |
| `GET /export.json`, `GET /export.csv` | Download the library. |

## Time to beat

Every game summary (`game` in board cards, `GET /games/{igdb_id}`, DLC entries and the `POST /games` response) has `time_to_beat`: `null` when IGDB has no figure (or it has not been fetched yet), else

```json
{"hastily": 8.5, "normally": 12.0, "completely": 20.3, "count": 14}
```

Values are **hours** (one decimal); each of `hastily` (rushed), `normally` (main story) and `completely` can be `null`, and `count` is IGDB's number of submissions (or `null`). Clients that need one number use `normally`, else `hastily`, else `completely`. The figures are read from the local database; they are fetched from IGDB (`game_time_to_beats`) when a game is added or a Steam sync matches it, and filled in for existing games by a bounded background lookup that a `GET /board` queues (at most 100 games, every 15 minutes per profile; the throttle is in memory per server process). Seconds are stored; the API rounds to 0.1 h.

`GET /stats` has `"backlog": {"hours": 142.4, "games": 9, "unknown": 3}`: the estimated hours to beat (main-story estimate as above) of every game without a finish date in a status other than Wishlist, Finished, Completed, Gave up and Not gonna bother (matched case-insensitively), `games` being how many of those have an estimate and `unknown` how many do not.

## Playtime history

Steam and PlayStation report cumulative playtime only, so each Steam or PlayStation sync stores a snapshot per store item whose playtime changed since the item's last snapshot. Activity is each **increase over the item's highest total seen so far** (its high-water mark), attributed to the **UTC date of the snapshot** that reached it. This is an approximation: with the daily automatic sync the granularity is about a day, and playtime from several days between two syncs lands on the day of the second one. Decreases (resets) are ignored, and playtime counts again only once it passes the earlier high, so a dip and recovery is never counted twice. Playtime of a game owned on several stores is added up. A game already in a store's first sync is a baseline, not activity (first seen with 5 h counts nothing; 2 h more at the next sync counts 2 h). A game that first appears in a later sync of a store that already had history (a new purchase) counts from zero: its first sync records a 0-minute snapshot just before the real one, so the playtime it had then is activity. Snapshots are kept when a store drops an item, and attribution is **retroactive**: each snapshot belongs to the game its item is matched to now, or, when the item no longer exists, to the game recorded when the snapshot was taken. Activity of an item matched later therefore moves to the game for the whole window, not only from the match on.

### `GET /activity?days=90`

`days` is 1 to 366 (default 90); the window is the last `days` UTC days including today. Only snapshots up to now count.

```json
{
  "days": 90, "from": "2026-08-27", "to": "2026-11-24", "total_minutes": 1260,
  "by_day": [{"date": "2026-08-27", "minutes": 0}, "... one entry per day, oldest first, zeros included"],
  "games": [
    {"igdb_id": 113112, "title": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
     "minutes": 840, "last_active": "2026-11-23T12:00:00+00:00"}
  ]
}
```

`games` has the games matched to the library with activity in the window, most minutes first; `last_active` is the time of the latest snapshot that gained playtime. `total_minutes` and `by_day` also count store items that are not matched to a game yet, so they can exceed the sum of `games`.

### `GET /games/{igdb_id}/activity`

`404` for an unknown IGDB game. `playtime_history` has one point per capture time (sync) at which one of the game's store items changed, oldest first: `date` is the ISO 8601 UTC time and `minutes` the game's cumulative playtime then, all its store items added up with each carried forward at its latest value. The series starts at the first capture where every one of the game's items has a snapshot, so a store whose history began later does not make the line climb; it is empty or has one point until a game's playtime has changed once, and clients draw a chart from two points.

```json
{"igdb_id": 113112, "playtime_history": [
  {"date": "2026-11-01T10:00:00+00:00", "minutes": 60},
  {"date": "2026-11-10T10:00:00+00:00", "minutes": 180}
]}
```

## Year in review

### `GET /review/{year}`

`year` is 1970 to 2100 (else `422`). Everything is the current profile's, in UTC, and read from the local database. A year without data returns the same shape with zeros and `"empty": true`.

```json
{
  "year": 2026,
  "years": [2024, 2025, 2026],
  "empty": false,
  "finished": {"count": 2, "games": [
    {"igdb_id": 113112, "title": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
     "finish_date": "2026-03-05", "user_rating": 5}]},
  "perfect": {"count": 2, "platinums": 1, "games": [
    {"igdb_id": 113112, "title": "Hades", "cover_url": "//...", "store": "steam", "kind": "complete",
     "earned_at": "2026-01-09T12:00:00+00:00"}]},
  "achievements": {"unlocked": 41, "rarest": "an unlock as in /achievements/recent, or null"},
  "playtime": {"available": true, "partial": true, "total_minutes": 5400,
    "top_games": [{"igdb_id": 113112, "title": "Hades", "cover_url": "//...", "minutes": 840}]},
  "added": {"count": 12, "games": [{"igdb_id": 113112, "title": "Hades", "cover_url": "//..."}]},
  "genres": [{"name": "Role-playing (RPG)", "count": 2}],
  "by_month": [{"month": "2026-01", "finished": 0, "unlocks": 3, "minutes": 120}, "... 12 entries"]
}
```

- `years` lists the years (ascending) with a finish date, an unlock, an added game or at least one playtime snapshot (a sync that saw playtime change); it need not contain the requested year.
- `finished` is the cards whose **finish date** falls in the year (a status alone does not count), oldest first. `genres` are the most common IGDB genres of those games (at most 6), when IGDB data is stored.
- `perfect` is one entry per achievement or trophy list finished in the year: `kind` `"platinum"` (the platinum trophy was earned) or `"complete"` (every achievement earned; the date is the last unlock). Only games matched to the library are listed. `platinums` is how many are platinums.
- `achievements.unlocked` counts unlocks dated in the year; `rarest` is the one with the lowest global rarity, `null` if none has a rarity.
- `playtime` comes from the snapshot history above, which only exists since that feature shipped. `available: false` (with `total_minutes` and each month's `minutes` `null`) means no history existed by the end of the year; `partial: true` means history began during the year, so the total misses what came before. `top_games` has the ten most played games of the year.
- `added` counts the cards created in the year (`games` lists the first 48). A library imported in one go therefore shows its import date.

## Achievements

Steam achievements and PlayStation trophies share one shape. `store` is `"steam"` or `"psn"`. `rarity` is the percent of players who earned it (Steam: global percentage, PlayStation: `trophyEarnedRate`) or `null`.

### `GET /games/{igdb_id}/achievements`

Query: `reveal=1` shows the real name and description of hidden achievements that are still locked (otherwise `"name": "Hidden achievement"`, `"description": null`, and `icon_url` and `icon_locked_url` are `null` too, so the icon cannot give it away). `404` for an unknown IGDB game; a game without achievements returns `"stores": []`.

```json
{
  "igdb_id": 113112,
  "stores": [
    {
      "store": "steam",
      "item_key": "1145360",
      "game_key": "1145360",
      "title": "Hades",
      "summary": {"total": 49, "earned": 20, "locked": 29, "percent": 40},
      "achievements": [
        {
          "id": "ACH_FIRST_ESCAPE",
          "name": "Escaped!",
          "description": "Escape from the Underworld.",
          "icon_url": "https://cdn.steamstatic.com/steamcommunity/public/images/apps/1145360/abc.jpg",
          "icon_locked_url": "https://cdn.steamstatic.com/steamcommunity/public/images/apps/1145360/def.jpg",
          "hidden": false,
          "earned": true,
          "earned_at": "2026-03-01T12:00:00+00:00",
          "rarity": 42.5,
          "trophy_type": null,
          "group": null
        }
      ]
    }
  ]
}
```

- One entry per list of achievements: a Steam app, or a PlayStation trophy list (`game_key` is the `NPWR…` id, so a game with PS4 and PS5 versions has two entries). `item_key` is the Steam app id or PlayStation title key of the library item.
- `achievements` are sorted earned first (newest unlock first), then locked by `rarity` descending (most common first, unknown last).
- PlayStation entries have `trophy_type` (`bronze`, `silver`, `gold`, `platinum`), `group` (`default` or a DLC group id) and `summary.by_type`: `{"platinum": {"earned", "total"}, "gold": ..., "silver": ..., "bronze": ...}`. Steam entries have `icon_locked_url` (a grey icon); PlayStation uses `icon_url` for both states.

### `GET /achievements/recent?limit=50`

`limit` is 1 to 200 (default 50). Latest unlocks across the profile's library (only items matched to a game), newest first. `game_key` is the list the achievement belongs to (see above); `store`, `game_key` and `id` together identify an unlock, since the same `id` can occur in several lists:

```json
{"unlocks": [
  {"igdb_id": 113112, "game_name": "Hades", "cover_url": "//images.igdb.com/.../t_thumb/x.jpg",
   "store": "steam", "game_key": "1145360", "id": "ACH_FIRST_ESCAPE", "name": "Escaped!", "description": "...",
   "icon_url": "https://...", "trophy_type": null, "earned_at": "2026-03-01T12:00:00+00:00", "rarity": 42.5}
]}
```

### `achievements` in `GET /stats`

```json
{"total": 120, "unlocked": 61,
 "by_month": [{"month": "2025-12", "count": 3}, "... 12 entries, oldest first, the current month last"],
 "rarest": ["up to 5 unlocks with the shape above, lowest rarity first (unlocks without a rarity are left out)"]}
```

`total` counts every achievement of matched library games, `unlocked` the earned ones.

### Export

`GET /export.json` lists each game's Steam items with `achievements` and PlayStation items with `trophies`: the objects above (hidden ones unmasked) plus `list` (the trophy list id). No tokens or account ids are included.

### How the data is collected

- **Steam**: for a game whose playtime changed since the last check (the same gating as the progress figures, at most 750 games per sync), `GetPlayerAchievements` supplies the unlock state and time. Names, descriptions, icons, hidden flags and global percentages (`GetSchemaForGame/v2`, `GetGlobalAchievementPercentagesForApp/v2`) are cached per app, shared by all profiles and refetched after 30 days; at most 300 apps per sync are fetched (two requests each). Cached definitions that are older than 30 days are also refreshed without a playtime change, for games the profile has achievements in (at most 50 per sync, oldest first), and the stored names, descriptions, icons, hidden flags and rarity of every profile are updated. An app whose definitions cannot be fetched (or come back empty) is skipped for 6 hours after the first failure, doubling per consecutive failure up to 30 days, so it cannot hold up other games.
- **PlayStation**: a trophy list is read (two requests: its definitions and the account's earned state) only when Sony reports different progress than at the last read, at most 150 lists per sync, most recently updated first. A list that fails is skipped with the same growing delay (6 hours up to 30 days).
- A failure never fails a sync: it is listed in `summary.skipped_sources` and retried by a later sync (after the delay above for definitions and trophy lists).

## Steam wishlist

A Steam sync (after the owned games, unless the profile switched `import_wishlist` off) reads `IWishlistService/GetWishlist/v1` for the profile's SteamID, matches the apps to IGDB by Steam app id, and adds matched games that have no card yet to the status named "Wishlist" (case-insensitive). Existing cards are never moved or removed by this import. Its figures are in the run's `summary`, present only when the whole wishlist step finished (a failure part-way leaves them out, with the skip below):

```json
{"wishlist_items": 12, "wishlist_matched": 10, "wishlist_unmatched": 2, "wishlist_in_library": 3, "wishlist_added": 7}
```

`wishlist_items` is the wishlist size (apps the profile already owns on Steam are left out), `wishlist_in_library` the matched games that already had a card, `wishlist_added` the cards created. A failure, or a missing Wishlist status, adds `{"source": "wishlist", "error": "..."}` to `skipped_sources`; the sync still completes.

## Upcoming releases

### `GET /upcoming?today=YYYY-MM-DD`

The profile's cards (any status) whose earliest known release date is today or later, or within the last 30 days, grouped by period. Read from the local database; nothing is fetched. Games without a date, or whose only dates are IGDB's "to be determined", are left out.

```json
{
  "today": "2026-11-24", "from": "2026-10-25", "count": 3,
  "groups": [
    {"key": "2026-11", "label": "November 2026", "games": [
      {"igdb_id": 113112, "title": "Hades II", "cover_url": "https://images.igdb.com/.../t_thumb/x.jpg",
       "release_date": "2026-11-30", "date_precision": "day", "date_label": "Nov 30, 2026", "released": false,
       "platforms": ["PC", "Nintendo Switch"], "card_id": 12, "column_id": 3, "status": "Wishlist"}]},
    {"key": "2027-Q2", "label": "Q2 2027", "games": ["..."]},
    {"key": "2027", "label": "2027", "games": ["..."]}
  ]
}
```

- Query `today` (optional) is the client's local date, so `released` and the 30-day window follow the user's calendar instead of UTC. It is clamped to within one day of the UTC date (the most any time zones differ), and a malformed value is a 422; without it the UTC date is used. The web app and iOS send it. `today` and `from` in the response are the dates used. Groups are in chronological order; within a group games are sorted by `release_date`, then title.
- `release_date` is the earliest date over IGDB's platforms and regions. `date_precision` is `"day"`, `"month"`, `"quarter"` or `"year"` as IGDB reports it; for the last two `release_date` is the date IGDB stores (usually the end of the period), so show `date_label` ("Nov 30, 2026", "Apr 2027", "Q2 2027", "2027") instead of formatting it.
- Group `key` is `YYYY-MM` (day and month precision), `YYYY-Qn` or `YYYY`; a quarter or year group sorts after the exact months it spans. `released` is `release_date <= today`.
- `platforms` are IGDB abbreviations (or names) from the stored game record; `status` is the name of the card's status.

## Moving several cards

### `POST /cards/move`

```json
{"card_ids": [12, 7, 31], "target_column_id": 3}
```

Appends the cards to the end of the target status in the order given (so `[12, 7, 31]` ends as 12, 7, 31), whatever statuses they came from; a card already in the target moves behind the others like the rest. The positions in the target and in every status the cards left are renumbered. It is all or nothing: if any card or the target is missing or belongs to another profile the answer is `404` and nothing moves. `card_ids` has 1 to 500 distinct ids (`422` when empty or too long, `400` when an id repeats).

```json
{"ok": true, "column_id": 3,
 "previous": [{"card_id": 12, "column_id": 1, "position": 2048}, "... in the order given"],
 "cards": ["... the moved cards in the order given, in the same shape as the cards in GET /board, with their new positions"]}
```

`previous` is each card's status, position and `before_card_id` before the move (the id of the card that followed it in that status, whether or not that card moved too, or `null` if it was last), for an Undo. A request holds at most 500 cards; a client with more sends several requests and undoes the last one first. There is no bulk undo call: put the cards back with `PATCH /cards/{id}/move` (`target_column_id` the old `column_id`, `before_card_id` the old one). Do it for each original status, from the highest old `position` to the lowest, not in request order: a card that followed another is then already back when the other is put before it. If a `before_card_id` card is no longer in that status (it was deleted or moved by someone else in the meantime), send `null` instead, which puts the card at the end. The web app does this.

## Removing games

### `DELETE /cards/{id}`

Removes the card from the profile's library and renumbers the positions of its status. `204` with no body; `404` for an unknown card or another profile's card.

### `POST /cards/delete`

```json
{"card_ids": [12, 7, 31]}
```

Removes several cards at once. `204`, all or nothing: if any card is missing or belongs to another profile the answer is `404` and nothing is removed. `card_ids` has 1 to 500 distinct ids (`422` when empty or too long, `400` when an id repeats).

What removal means:

- The game is recorded as **dismissed** for the profile, with the card's rating, notes, finish date and the date it was first added. Store syncs (Steam, PlayStation, GOG), the Steam wishlist import and re-matching never create a card for a dismissed game. Their store items stay, so playtime, trophies and achievements are kept and re-adding the game restores them, but a removed game is **hidden everywhere games are listed or counted**: the board, stats (including the `achievements` block), export, year in review (top played, perfect games, rarest unlock, unlock counts, playtime totals, the list of years), upcoming releases, `GET /achievements/recent` and `GET /activity` (its `games` list and its `total_minutes` / `by_day`; playtime of store items that match no game still counts). `GET /games/{igdb_id}`, `GET /games/{igdb_id}/achievements` and `GET /games/{igdb_id}/activity` still work for it (`"card": null`).
- Adding the game again on purpose clears the dismissal: `POST /games`, a CSV import, or matching a store item to it by hand (`.../match`). The new card gets the rating, notes, finish date and added date it had when it was removed.
- There is no undo call. To undo, `POST /games` with the old `igdb_id` and the old `column_id`, then `PATCH /cards/{id}/move` with the new card id and `before_card_id` as for a bulk move. The web app does this.
