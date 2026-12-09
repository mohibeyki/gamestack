"""Fake PlayStation, GOG and Steam services (stand-ins for httpx) and the sync drivers built on them."""

import json

import httpx
from fakehttp import Router
from sqlalchemy import select

from app import igdb as igdb_module
from app import matching, psn, runs, steam
from app.models import BoardColumn, IGDBGame, Profile, SyncRun

NPSSO = "a" * 64
CODE = "AbCd-123_xyz" * 6
LOGIN_TOKEN = "gog-user-id-9999"
WISHLIST_CREDS = {"api_key": "k", "steam_id": "76561198000000000", "import_wishlist": True}


def reply(body, status=200):
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://steam.test"))


class FakeSteam:
    """Stands in for httpx.get: per app id the player's list, the schema and the global percentages."""

    def __init__(self):
        self.player: dict[str, list[dict]] = {}
        self.schema: dict[str, list[dict]] = {}
        self.percents: dict[str, list[dict]] = {}
        self.schema_fails: set[str] = set()
        self.percent_fails: set[str] = set()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, url, params=None, **_):
        if "GetPlayerAchievements" in url:
            app = params["appid"]
            self.calls.append(("player", app))
            return reply({"playerstats": {"success": True, "achievements": self.player[app]}})
        if "GetSchemaForGame" in url:
            app = params["appid"]
            self.calls.append(("schema", app))
            if app in self.schema_fails:
                return reply({}, 500)
            return reply({"game": {"availableGameStats": {"achievements": self.schema.get(app, [])}}})
        if "GetGlobalAchievementPercentagesForApp" in url:
            app = params["gameid"]
            self.calls.append(("percents", app))
            if app in self.percent_fails:
                return reply({}, 403)
            return reply({"achievementpercentages": {"achievements": self.percents.get(app, [])}})
        raise AssertionError(f"unexpected request {url}")

    def count(self, kind):
        return len([c for c in self.calls if c[0] == kind])


def steam_sync(factory, pid, owned, monkeypatch, igdb=None):
    igdb = igdb or {}
    monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (owned, len(owned)))
    monkeypatch.setattr(
        igdb_module, "external_game_map", lambda _db, ids, _source: {a: igdb[a] for a in ids if a in igdb}
    )
    monkeypatch.setattr(
        igdb_module,
        "get_games_by_ids",
        lambda *_: [{"id": i, "name": f"Game {i}", "game_type": 0} for i in set(igdb.values())],
    )
    with factory() as db:
        if not db.scalar(select(BoardColumn).where(BoardColumn.profile_id == pid)):
            db.add_all(
                [
                    BoardColumn(profile_id=pid, name="Owned", position=1),
                    BoardColumn(profile_id=pid, name="Completed", position=2),
                ]
            )
        run = SyncRun(profile_id=pid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        runs.run_sync(db, run.id)
        db.expire_all()
        run = db.get(SyncRun, run.id)
        assert run.status == "completed", run.error_message
        return run.summary


class FakePSN:
    """Stands in for httpx.request; records calls and answers by URL."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.titles: list[dict] = []
        self.total: int | None = None
        self.page_size = 200
        self.reject_npsso = False
        self.account_id: str | None = "1111111111111111111"
        self.online_id = "PlayerOne"
        self.avatar = "https://image.api.playstation.com/avatar/xl.png"
        self.refresh_status = 200
        self.token_n = 0
        self.purchased: list[dict] = []
        self.purchased_status = 200
        self.trophies: list[dict] = []
        self.trophy_status = 200
        self.links: dict[str, list[str]] = {}
        # npCommunicationId -> (trophy definitions, the account's earned state); unknown lists are empty.
        self.trophy_lists: dict[str, tuple[list[dict], list[dict]]] = {}
        self.trophy_groups: dict[str, list[dict]] = {}  # npCommunicationId -> trophyGroups of the groups endpoint
        self.trophy_groups_status = 200
        self.trophy_list_fails: set[str] = set()  # lists answering 404 while the others work
        self.statuses: list[int] = []  # forced statuses for the next gamelist calls (rate-limit tests)

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        req = httpx.Request(method, url)
        if url.endswith("/oauth/authorize"):
            if self.reject_npsso:
                return httpx.Response(200, request=req)
            return httpx.Response(302, headers={"location": f"{psn.REDIRECT_URI}?code=v3.abc"}, request=req)
        if url.endswith("/oauth/token"):
            if kw["data"]["grant_type"] == "refresh_token" and self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"error": "invalid_grant"}, request=req)
            self.token_n += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{self.token_n}",
                    "expires_in": 3599,
                    "refresh_token": f"refresh-{self.token_n}",
                    "refresh_token_expires_in": 5184000,
                },
                request=req,
            )
        if "profile2" in url:
            profile = {
                "onlineId": self.online_id,
                "avatarUrls": [
                    {"size": "s", "avatarUrl": "https://image.api.playstation.com/avatar/s.png"},
                    {"size": "xl", "avatarUrl": self.avatar},
                ],
            }
            if self.account_id:
                profile["accountId"] = self.account_id
            return httpx.Response(200, json={"profile": profile}, request=req)
        if url.endswith("/graphql/v1/op"):
            if self.purchased_status != 200:
                return httpx.Response(self.purchased_status, request=req)
            variables = json.loads(kw["params"]["variables"])
            start, size = variables["start"], variables["size"]
            page = self.purchased[start : start + size]
            return httpx.Response(200, json={"data": {"purchasedTitlesRetrieve": {"games": page}}}, request=req)
        if "/npCommunicationIds/" in url:
            np_id = url.split("/npCommunicationIds/")[1].split("/")[0]
            if url.endswith("/trophyGroups"):
                if self.trophy_groups_status != 200:
                    return httpx.Response(self.trophy_groups_status, request=req)
                return httpx.Response(200, json={"trophyGroups": self.trophy_groups.get(np_id, [])}, request=req)
            if np_id in self.trophy_list_fails:
                return httpx.Response(404, request=req)
            defined, earned = self.trophy_lists.get(np_id, ([], []))
            assert kw["params"]["npServiceName"] in ("trophy", "trophy2")
            return httpx.Response(200, json={"trophies": earned if "/users/me/" in url else defined}, request=req)
        if url.endswith("/titles/trophyTitles"):
            ids = kw["params"]["npTitleIds"].split(",")
            assert len(ids) <= psn.LINK_BATCH
            titles = [
                {"npTitleId": tid, "trophyTitles": [{"npCommunicationId": np} for np in self.links[tid]]}
                for tid in ids
                if tid in self.links
            ]
            return httpx.Response(200, json={"titles": titles}, request=req)
        if url.endswith("/trophyTitles"):
            if self.trophy_status != 200:
                return httpx.Response(self.trophy_status, request=req)
            return httpx.Response(
                200, json={"trophyTitles": self.trophies, "totalItemCount": len(self.trophies)}, request=req
            )
        if "gamelist" in url:
            if self.statuses:
                return httpx.Response(self.statuses.pop(0), headers={"retry-after": "1"}, request=req)
            offset = int(kw["params"]["offset"])
            page = self.titles[offset : offset + self.page_size]
            nxt = offset + self.page_size if offset + self.page_size < len(self.titles) else None
            total = len(self.titles) if self.total is None else self.total
            return httpx.Response(200, json={"titles": page, "nextOffset": nxt, "totalItemCount": total}, request=req)
        raise AssertionError(f"unexpected request {url}")


def title(
    tid, name, category, duration, concept=None, plays=1, first="2024-01-01T10:00:00Z", last="2024-02-01T10:00:00Z"
):
    return {
        "titleId": tid,
        "name": name,
        "category": category,
        "playCount": plays,
        "playDuration": duration,
        "firstPlayedDateTime": first,
        "lastPlayedDateTime": last,
        "imageUrl": f"https://images.igdb.com/{tid}.png",
        "concept": {"id": concept, "name": name} if concept else None,
    }


def psn_connect(client, headers):
    response = client.put("/api/v1/integrations/psn", json={"npsso": NPSSO}, headers=headers)
    assert response.status_code == 200, response.text
    return response


def psn_fake_igdb(monkeypatch, games: dict[str, int], *, store: dict[str, int] | None = None, alt=None, searches=None):
    """Replace IGDB: title search returns `games` (name -> igdb_id) with optional alternative names, the
    PlayStation Store id lookup returns `store`, and add_game_by_id creates the row."""

    def search(db, t, limit=10, **kw):
        if searches is not None:
            searches.append((t, kw.get("platforms")))
        return [
            {"id": i, "name": n, "alternative_names": [{"name": a} for a in (alt or {}).get(n, [])]}
            for n, i in games.items()
        ]

    monkeypatch.setattr(matching, "search_games", search)
    monkeypatch.setattr(igdb_module, "external_game_map", lambda db, uids, source: dict(store or {}))

    def add(db, igdb_id):
        game = db.get(IGDBGame, igdb_id)
        if not game:
            game = IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={"game_type": 0})
            db.add(game)
            db.flush()
        return game

    monkeypatch.setattr(matching, "add_game_by_id", add)
    monkeypatch.setattr(
        igdb_module, "get_games_by_ids", lambda db, ids: [{"id": i, "name": f"G{i}", "game_type": 0} for i in ids]
    )
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)


def psn_run_sync(client, factory, headers):
    response = client.post("/api/v1/sync/psn", headers=headers)
    assert response.status_code == 202, response.text
    with factory() as db:
        runs.run_sync(db, response.json()["id"])
        run = db.get(SyncRun, response.json()["id"])
        return run.status, run.summary, run.error_message


def bought(tid, name, concept, platform="PS5", membership="NONE", product=None):
    return {
        "titleId": tid,
        "conceptId": str(concept) if concept else None,
        "name": name,
        "platform": platform,
        "membership": membership,
        "productId": product or f"UP0000-{tid}_00-PRODUCT",
        "image": {"url": f"https://image.api.playstation.com/{tid}.png"},
        "isActive": True,
    }


def trophy(np_id, name, platform="PS4", progress=0, platinum=0, last="2024-05-01T00:00:00Z"):
    return {
        "npCommunicationId": np_id,
        "trophyTitleName": name,
        "trophyTitlePlatform": platform,
        "trophyTitleIconUrl": f"https://image.api.playstation.com/trophy/{np_id}.png",
        "progress": progress,
        "earnedTrophies": {"platinum": platinum, "gold": 1, "silver": 2, "bronze": 3},
        "lastUpdatedDateTime": last,
    }


class FakeGOG:
    """Stands in for httpx.request; records calls and answers by URL."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.products: list[dict] = []
        self.page_size = 2
        self.reject_code = False
        self.refresh_status = 200
        self.library_status = 200
        self.reported_total: int | None = None
        self.token_n = 0
        self.token_error = "invalid_grant"
        self.user_id: str | None = LOGIN_TOKEN
        self.username = "galaxy_fan"

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        req = httpx.Request(method, url)
        if url.endswith("/token"):
            grant = kw["params"]["grant_type"]
            if (grant == "authorization_code" and self.reject_code) or (
                grant == "refresh_token" and self.refresh_status != 200
            ):
                status = self.refresh_status if grant == "refresh_token" else 400
                return httpx.Response(status, json={"error": self.token_error}, request=req)
            self.token_n += 1
            body = {
                "access_token": f"access-{self.token_n}",
                "expires_in": 3600,
                "refresh_token": f"refresh-{self.token_n}",
            }
            if self.user_id:
                body["user_id"] = self.user_id
            return httpx.Response(200, json=body, request=req)
        if url.endswith("/userData.json"):
            return httpx.Response(200, json={"username": self.username, "email": "me@example.com"}, request=req)
        if url.endswith("/account/getFilteredProducts"):
            if self.library_status != 200:
                return httpx.Response(self.library_status, request=req)
            page = kw["params"]["page"]
            size = self.page_size
            pages = max(1, -(-len(self.products) // size))
            total = len(self.products) if self.reported_total is None else self.reported_total
            return httpx.Response(
                200,
                json={
                    "page": page,
                    "totalPages": pages,
                    "totalProducts": total,
                    "products": self.products[(page - 1) * size : page * size],
                },
                request=req,
            )
        raise AssertionError(f"unexpected request {url}")


def product(pid, title, is_game=True, **extra):
    return {
        "id": pid,
        "title": title,
        "slug": title.lower().replace(" ", "_"),
        "isGame": is_game,
        "image": f"//images.gog-statics.com/{pid}",
        **extra,
    }


def gog_connect(client, headers, code=CODE):
    response = client.put("/api/v1/integrations/gog", json={"code": code}, headers=headers)
    assert response.status_code == 200, response.text
    return response


def gog_fake_igdb(monkeypatch, games: dict[str, int], *, ids: dict[str, int] | None = None, searches=None):
    """Title search returns `games` (name -> igdb_id); the GOG id lookup returns `ids` (product id -> igdb_id)."""

    def search(db, t, limit=10, **kw):
        if searches is not None:
            searches.append(t)
        return [{"id": i, "name": n} for n, i in games.items()]

    def add(db, igdb_id):
        game = db.get(IGDBGame, igdb_id)
        if not game:
            game = IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={"game_type": 0})
            db.add(game)
            db.flush()
        return game

    monkeypatch.setattr(matching, "search_games", search)
    monkeypatch.setattr(matching, "add_game_by_id", add)
    monkeypatch.setattr(
        igdb_module, "get_games_by_ids", lambda db, ids: [{"id": i, "name": f"G{i}", "game_type": 0} for i in ids]
    )
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)
    seen: list[tuple] = []
    monkeypatch.setattr(
        igdb_module, "external_game_map", lambda db, uids, source: seen.append((uids, source)) or dict(ids or {})
    )
    return seen


def gog_run_sync(client, factory, headers):
    response = client.post("/api/v1/sync/gog", headers=headers)
    assert response.status_code == 202, response.text
    with factory() as db:
        runs.run_sync(db, response.json()["id"])
        run = db.get(SyncRun, response.json()["id"])
        return run.status, run.summary, run.error_message


def wish(appid, priority=0, added=1700000000):
    return {"appid": appid, "priority": priority, "date_added": added}


def wishlist_profile(db, name="Me", columns=("Wishlist", "Owned")):
    user = Profile()
    db.add(user)
    db.flush()
    cols = {}
    for i, column in enumerate(columns, 1):
        cols[column] = BoardColumn(profile_id=user.id, name=column, position=i * 1024)
        db.add(cols[column])
    db.flush()
    return user.id, cols


def wishlist_sync(db, uid, monkeypatch, *, wishlist, owned=(), creds=None, igdb_map=None, games=None):
    """One Steam sync with everything external mocked. `wishlist` is a list, or an exception to raise."""
    run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
    db.add(run)
    db.commit()
    calls = {"wishlist": 0, "maps": []}

    def fake_wishlist(_creds):
        calls["wishlist"] += 1
        if isinstance(wishlist, Exception):
            raise wishlist
        return wishlist

    def fake_map(_db, app_ids, _source):
        calls["maps"].append(list(app_ids))
        return {app_id: (igdb_map or {})[app_id] for app_id in app_ids if app_id in (igdb_map or {})}

    monkeypatch.setattr(steam, "credentials_for", lambda *_: creds or WISHLIST_CREDS)
    monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (list(owned), len(owned)))
    monkeypatch.setattr(steam, "fetch_wishlist", fake_wishlist)
    monkeypatch.setattr(igdb_module, "external_game_map", fake_map)
    monkeypatch.setattr(
        igdb_module,
        "get_games_by_ids",
        lambda _db, ids: [{"id": i, "name": (games or {}).get(i, f"Game {i}"), "game_type": 0} for i in ids],
    )
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)
    runs.run_sync(db, run.id)
    db.expire_all()
    return db.get(SyncRun, run.id), calls


# ---------------------------------------------------------------------------------------------------
# Xbox

XUID = "2535400000000001"
USER_HASH = "9876543210987654321"
GAMERTAG = "MasterChief"
XBOX_CODE = "code-xbox-1111"
XBOX_REDIRECT = "http://localhost:8000/api/auth/xbox/callback"


def xbox_title(
    title_id,
    name,
    *,
    scid=None,
    devices=("XboxOne",),
    kind="Game",
    source_version=None,
    current=0,
    total=0,
    played="2026-11-20T10:00:00.1234567Z",
):
    """A titlehub title; `total` is the gamerscore the title offers."""
    return {
        "titleId": title_id,
        "name": name,
        "type": kind,
        "devices": list(devices),
        "serviceConfigId": scid or f"scid-{title_id}",
        "displayImage": f"http://store-images.s-microsoft.com/image/{title_id}",
        "achievement": {
            "currentAchievements": current,
            "totalAchievements": 0,
            "currentGamerscore": current * 10,
            "totalGamerscore": total,
            **({"sourceVersion": source_version} if source_version else {}),
        },
        "titleHistory": {"lastTimePlayed": played, "visible": True, "canHide": False},
    }


def xbox_one_achievement(ident, name, *, earned_at=None, rarity=None, secret=False):
    return {
        "id": str(ident),
        "name": name,
        "description": f"{name} done",
        "lockedDescription": f"Do {name}",
        "isSecret": secret,
        "progressState": "Achieved" if earned_at else "NotStarted",
        "progression": {"timeUnlocked": earned_at or "0001-01-01T00:00:00.0000000Z"},
        "mediaAssets": [
            {"name": f"{ident}.png", "type": "Icon", "url": f"http://images-eds.xboxlive.com/image?id={ident}"}
        ],
        "rewards": [{"type": "Gamerscore", "value": "10"}],
        **({"rarity": {"currentCategory": "Rare", "currentPercentage": rarity}} if rarity is not None else {}),
    }


def xbox_legacy_achievement(ident, name, *, earned_at=None):
    return {
        "id": ident,
        "name": name,
        "unlocked": bool(earned_at),
        "isSecret": False,
        "description": f"{name} done",
        "lockedDescription": f"Do {name}",
        "timeUnlocked": earned_at or "0001-01-01T00:00:00.0000000Z",
        "gamerscore": 10,
    }


class FakeXbox(Router):
    """Microsoft sign-in, Xbox authorization, titlehub, achievements and userstats."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.xuid, self.gamertag = XUID, GAMERTAG
        self.token_error: tuple[int, str] | None = None
        self.xsts_error: int | None = None
        self.titles: list[dict] = []
        self.achievements: dict[str, list[dict]] = {}
        self.minutes: dict[str, int] = {}
        self.failing: dict[str, int] = {}
        self.tokens_issued = 0
        self.page_size = 0
        self.achievement_requests: list[tuple[str, dict]] = []
        self.url = ""
        self.on("POST", "login.live.com/oauth20_token", self.token)
        self.on(
            "POST",
            "user.auth.xboxlive.com",
            {"Token": "user-token-aaaa", "DisplayClaims": {"xui": [{"uhs": USER_HASH}]}},
        )
        self.on("POST", "xsts.auth.xboxlive.com", self.xsts)
        self.on(
            "GET",
            "titlehub.xboxlive.com",
            lambda kw: self.guard("titlehub", {"xuid": self.xuid, "titles": self.titles}),
        )
        self.on("GET", "/titleachievements", lambda kw: self.achievements_for(kw, "legacy"))
        self.on("GET", "/achievements", lambda kw: self.achievements_for(kw, "one"))
        self.on("GET", "userstats.xboxlive.com", self.stats)

    def guard(self, name, body):
        status = self.failing.get(name)
        return httpx.Response(status, json={"error": "x"}) if status else body

    def token(self, kwargs):
        if self.token_error:
            return httpx.Response(self.token_error[0], json={"error": self.token_error[1]})
        self.tokens_issued += 1
        return {
            "token_type": "bearer",
            "expires_in": 3600,
            "scope": "Xboxlive.signin Xboxlive.offline_access",
            "access_token": f"access-{self.tokens_issued}",
            "refresh_token": f"refresh-{self.tokens_issued}",
            "user_id": "1234",
        }

    def xsts(self, kwargs):
        if self.xsts_error:
            return httpx.Response(401, json={"XErr": self.xsts_error})
        claims = {"xid": self.xuid, "gtg": self.gamertag, "uhs": USER_HASH}
        return {"Token": "xsts-token-bbbb", "DisplayClaims": {"xui": [claims]}}

    def achievements_for(self, kwargs, kind):
        title_id = kwargs["params"]["titleId"]
        self.achievement_requests.append((kind, kwargs))
        failing = self.failing.get(f"achievements:{title_id}")
        if failing:
            return httpx.Response(failing, json={"error": "x"})
        rows = self.achievements.get(title_id, [])
        token = kwargs["params"].get("continuationToken")
        page = self.page_size
        start = int(token) if token else 0
        more = start + page < len(rows) if page else False
        body = {"achievements": rows[start : start + page] if page else rows}
        body["pagingInfo"] = {"continuationToken": str(start + page) if more else None, "totalRecords": len(rows)}
        return body

    def request(self, method, url, **kwargs):
        self.url = url
        return super().request(method, url, **kwargs)

    def stats(self, kwargs):
        scid = self.url.split("/scids/")[1].split("/")[0]
        if scid in self.minutes:
            stat = [
                {
                    "xuid": self.xuid,
                    "scid": scid,
                    "name": "MinutesPlayed",
                    "type": "Integer",
                    "value": str(self.minutes[scid]),
                }
            ]
        else:
            stat = []
        failing = self.failing.get(f"userstats:{scid}")
        if failing:
            return httpx.Response(failing, json={"error": "x"})
        return self.guard("userstats", {"statlistscollection": [{"stats": stat}]})
