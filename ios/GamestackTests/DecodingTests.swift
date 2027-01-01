import Foundation
import Testing
@testable import Gamestack

private final class BundleToken {}

func fixture(_ name: String) throws -> Data {
    let bundle = Bundle(for: BundleToken.self)
    let url = try #require(bundle.url(forResource: name, withExtension: "json"), "missing fixture \(name)")
    return try Data(contentsOf: url)
}

func decode<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
    try APIClient.decode(type, from: fixture(name))
}

private let fixtureTypes: [String: any (Decodable & Sendable).Type] = [
    "auth_providers": AuthProviders.self, "auth_me": AuthMe.self, "live_board": Board.self, "live_integrations": IntegrationStatuses.self,
    "live_stats": Stats.self, "live_sync_runs": SyncRunList.self, "live_achievements_psn": GameAchievements.self,
    "live_game_detail": GameDetail.self, "live_completion": Completion.self, "live_upcoming": Upcoming.self,
    "live_activity": Activity.self, "live_review": YearReview.self, "live_goals": Goals.self, "live_badges": BadgeList.self,
    "live_achievements_recent": RecentUnlocks.self,
    "board": Board.self, "game_detail": GameDetail.self, "stats": Stats.self,
    "stats_backlog": Stats.self, "integrations": IntegrationStatuses.self, "integrations_steam": IntegrationStatuses.self,
    "sync_runs": SyncRunList.self, "sync_step": SyncStep.self, "sync_runs_wishlist": SyncRunList.self, "steam_unmatched": SteamUnmatchedResponse.self,
    "psn_unmatched": PSNUnmatchedResponse.self, "gog_unmatched": GOGUnmatchedResponse.self, "card_update": CardUpdateResult.self,
    "activity": Activity.self, "game_activity": GameActivity.self, "review": YearReview.self, "review_empty": YearReview.self,
    "upcoming": Upcoming.self, "bulk_move": BulkMoveResult.self, "achievements_steam": GameAchievements.self,
    "achievements_psn": GameAchievements.self, "achievements_recent": RecentUnlocks.self,
    "connected_apps": ConnectedApps.self, "play_next": PlayNext.self,
    "completion": Completion.self, "completion_idle": Completion.self, "goals": Goals.self, "badges": BadgeList.self,
]

struct DecodingTests {
    @Test(arguments: fixtureTypes.keys.sorted()) func fixtureDecodes(_ name: String) throws {
        func open<T: Decodable>(_ type: T.Type) throws { _ = try decode(type, name) }
        let type = try #require(fixtureTypes[name] as (any Decodable.Type)?)
        try open(type)
    }

    @Test func connectedApps() throws {
        let connected = try decode(ConnectedApps.self, "connected_apps")
        #expect(connected.apps.map(\.accessLabel) == ["Read and change", "Read only"])
        #expect(connected.apps[0].lastUsedText.hasPrefix("Last used "))
        #expect(connected.apps[1].lastUsedText == "Never used")
        #expect(connected.apps.map(\.redirectHost) == [nil, "claude.ai"])
        #expect(connected.changes.allSatisfy { !$0.relativeTime.isEmpty })
    }

    @Test func upcoming() throws {
        let upcoming = try decode(Upcoming.self, "upcoming")
        #expect(upcoming.groups.map(\.key) == ["out-now", "next-year-and-later", "tba"])
        let tunic = try #require(upcoming.groups.first?.games.first)
        #expect(tunic.library == Upcoming.Game.Library(cardId: 15, columnId: 1, status: "Wishlist"))
        #expect(tunic.platforms == ["PC", "PS5"] && tunic.released)
        let someday = try #require(upcoming.groups.last?.games.first)
        #expect(someday.releaseDate == nil && someday.library == nil && someday.dateLabel == "TBA")
        #expect(upcoming.platforms.selected == ["pc", "ps5"] && upcoming.platforms.fromStores)
        #expect(upcoming.platforms.available.map(\.label) == ["PC", "PS5", "Switch"])
    }

    @Test func board() throws {
        let board = try decode(Board.self, "board")
        #expect(board.syncing == [])
        let all = board.columns.flatMap(\.cards)
        let witcher = try #require(all.first { $0.igdbId == 1942 })
        #expect(witcher.userRating == 5)
        #expect(witcher.notes == "Loved it.")
        #expect(witcher.game.coverUrl == "//images.igdb.com/igdb/image/upload/t_thumb/co1wyy.jpg")
        let steam = try #require(witcher.stores.first)
        #expect(steam.platform == "Steam")
        #expect(steam.appId == "292030")
        #expect(steam.playtimeForever == 6000)
        #expect(steam.perfect == true)
        #expect(steam.achievementsTotal == 78)
        let elden = try #require(all.first { $0.igdbId == 119133 })
        #expect(elden.dlc.map(\.name) == ["Elden Ring: Shadow of the Erdtree"])
        let celeste = try #require(all.first { $0.igdbId == 26165 })
        let psn = try #require(celeste.stores.first)
        #expect(psn.platform == "PlayStation")
        #expect(psn.platinum == true)
        #expect(psn.platforms == ["PS4"])
        #expect(psn.owned == true)
        #expect(psn.trophyProgress == 100)
        #expect(psn.appId == "concept:1")
    }

    @Test func syncRuns() throws {
        let runs = try decode(SyncRunList.self, "sync_runs").runs
        let failed = runs[0]
        #expect(failed.status == "failed")
        #expect(failed.errorMessage == "Sony rejected the sign-in")
        #expect(!failed.isActive)
        let steam = runs[1]
        #expect(steam.counters.map(\.key) == ["matched", "unmatched"])
        #expect(steam.counters.map(\.value) == [4, 1])
        #expect(steam.skippedSources.first?.source == "achievements")
        #expect(steam.skippedSources.first?.error == "private")
        #expect(DateParsing.date(steam.startedAt) != nil)
        let running = try APIClient.decode(SyncRun.self, from: Data(#"{"id":3,"platform":"gog","status":"running","started_at":"2026-01-01T10:00:00","finished_at":null,"summary":{},"error_message":null}"#.utf8))
        #expect(running.isActive)
    }

    @Test func syncStepIgnoresUnknownFields() throws {
        let step = try decode(SyncStep.self, "sync_step")
        #expect(step.advanced == 7 && step.pending)
        #expect(step.runs.first?.progress?.done == 3 && step.runs.first?.isActive == true)
    }

    @Test func healthCarriesTheServerVersionWhenThereIsOne() throws {
        #expect(try APIClient.decode(HealthResponse.self, from: Data(#"{"ok":true,"version":"0.2.0"}"#.utf8)).version == "0.2.0")
        #expect(try APIClient.decode(HealthResponse.self, from: Data(#"{"ok":true}"#.utf8)).version == nil)
    }

    @Test func syncStepTiming() {
        let idle = SyncStep(runs: [], advanced: nil, pending: false)
        let busy = SyncStep(runs: [], advanced: nil, pending: true)
        let advanced = SyncStep(runs: [], advanced: 1, pending: true)
        #expect(SyncSchedule.nextDelay(reply: idle, askedAgain: false, failureDelay: .zero) == nil)
        #expect(SyncSchedule.nextDelay(reply: idle, askedAgain: true, failureDelay: .zero) == .milliseconds(300))
        #expect(SyncSchedule.nextDelay(reply: busy, askedAgain: false, failureDelay: .zero) == .seconds(2))
        #expect(SyncSchedule.nextDelay(reply: advanced, askedAgain: false, failureDelay: .zero) == .milliseconds(300))
        #expect(SyncSchedule.nextDelay(reply: nil, askedAgain: false, failureDelay: .seconds(8)) == .seconds(8))
        #expect(SyncSchedule.backoff(after: .zero) == .seconds(2))
        #expect(SyncSchedule.backoff(after: .seconds(20)) == .seconds(30))
    }

    @Test func syncStepRequestWaitsLongerThanOthers() throws {
        let client = APIClient(baseURL: URL(string: "https://h")!)
        #expect(try client.makeRequest("GET", "/api/v1/board").timeoutInterval == 20)
        #expect(try client.makeRequest("POST", "/api/v1/sync/step", timeout: APIClient.syncStepTimeout).timeoutInterval == 310)
    }

    @Test func manualMatchBodiesAndErrors() throws {
        #expect(MatchRef.id(7).body as NSDictionary == ["igdb_id": 7])
        #expect(MatchRef.text("https://www.igdb.com/games/hades").body as NSDictionary == ["igdb_ref": "https://www.igdb.com/games/hades"])
        let changed = try APIClient.decode(ChangedMatch.self, from: Data(#"{"game":{"igdb_id":9001,"name":"Sifu","extra":1},"card_id":null}"#.utf8))
        #expect(changed.game.igdbId == 9001 && changed.cardId == nil)
        let validation = Data(#"{"detail":[{"type":"value_error","msg":"Value error, Enter an IGDB ID or an IGDB game link"}]}"#.utf8)
        #expect(APIClient.detail(from: validation) == "Enter an IGDB ID or an IGDB game link")
    }

    @Test func achievementLists() throws {
        let steam = try #require(try decode(GameAchievements.self, "achievements_steam").stores.first)
        #expect(steam.summary.byType == nil)
        #expect(steam.achievements[0].trophyType == nil)
        #expect(steam.achievements[0].iconLockedUrl?.hasSuffix("_gray.jpg") == true)
        let hidden = try #require(steam.achievements.first { $0.hidden && !$0.earned })
        #expect(hidden.iconUrl == nil && hidden.iconLockedUrl == nil)
        let psn = try #require(try decode(GameAchievements.self, "achievements_psn").stores.first)
        #expect(psn.summary.byType?["platinum"]?.earned == 1)
        #expect(psn.summary.byType?["gold"]?.total == 2)
        #expect(psn.achievements[0].trophyType == .platinum)
        #expect(psn.achievements[0].iconLockedUrl == nil)
    }

    @Test func identities() throws {
        func unlock(_ extra: String) throws -> Unlock {
            let json = #"{"igdb_id":1,"game_name":"G","store":"psn","id":"5","name":"N"\#(extra)}"#
            return try APIClient.decode(Unlock.self, from: Data(json.utf8))
        }
        #expect(try unlock(#","game_key":"NPWR1_00""#).id != unlock(#","game_key":"NPWR2_00""#).id)
        let json = #"""
        {"year":2026,"years":[2026],"empty":false,"finished":{"count":0,"games":[]},
         "perfect":{"count":2,"platinums":1,"games":[
           {"igdb_id":1,"title":"A","cover_url":null,"store":"psn","kind":"platinum","earned_at":"2026-01-09T12:00:00+00:00"},
           {"igdb_id":1,"title":"A","cover_url":null,"store":"steam","kind":"complete","earned_at":"2026-01-09T12:00:00+00:00"}]},
         "achievements":{"unlocked":3,"rarest":null},
         "playtime":{"available":false,"partial":false,"total_minutes":null,"top_games":[]},
         "added":{"count":0,"games":[]},"genres":[],"by_month":[]}
        """#
        let review = try APIClient.decode(YearReview.self, from: Data(json.utf8))
        #expect(Set(review.perfect.games.map(\.id)).count == 2)
    }

    @Test func progressEndpoints() throws {
        let completion = try decode(Completion.self, "completion")
        #expect(completion.totals.byYear.map(\.year) == [2025, 2026])
        #expect(completion.trophyCase[1].earnedAt == nil && completion.trophyCase[1].rarestRarity == nil)
        #expect(completion.almostThere[0].next[0].hidden)
        #expect(completion.quickWins[0].remainingHours == 1.5)
        #expect(completion.targets.map(\.met) == [false, true] && completion.targets[0].progress == 75)
        #expect(completion.goneCold[0].daysAgo == 85)
        #expect(completion.maybeFinished[0].cardId == 12 && completion.maybeFinished[0].playedHours == 11.0)
        #expect(completion.burndown.map(\.backlog) == [41, 39])
        #expect(try decode(Board.self, "board").columns.flatMap(\.cards).first { $0.id == 4 }?.target == "beat")
        #expect(completion.pace.monthsToClear == 80)
        #expect(try decode(Completion.self, "completion_idle").pace.monthsToClear == nil)
        let goals = try decode(Goals.self, "goals")
        #expect(goals.finished.onTrack == false && goals.platinums.goal == nil)
        let badges = try decode(BadgeList.self, "badges")
        #expect(badges.badges[0].earned.count == 2 && badges.badges[1].tier == 0)
        #expect(badges.milestones[0].id == "finisher:2")
    }

    @Test func wishlistLine() throws {
        let run = try #require(try decode(SyncRunList.self, "sync_runs_wishlist").runs.first)
        #expect(run.wishlistLine == "12 wishlisted on Steam, 7 added · 2 not matched to IGDB")
        #expect(run.counters.map(\.key) == ["matched", "unmatched"])
        #expect(try #require(try decode(SyncRunList.self, "sync_runs").runs.last).wishlistLine == nil)
        func syncRun(_ summary: String, status: String = "completed", platform: String = "steam") throws -> SyncRun {
            try APIClient.decode(SyncRun.self, from: Data(#"{"id":1,"platform":"\#(platform)","status":"\#(status)","summary":\#(summary)}"#.utf8))
        }
        #expect(try syncRun(#"{"wishlist_items":0,"wishlist_added":0}"#).wishlistLine == "0 wishlisted on Steam, 0 added")
        #expect(try syncRun(#"{"wishlist_items":3}"#).wishlistLine == "3 wishlisted on Steam, 0 added")
        #expect(try syncRun(#"{"matched":2}"#).wishlistLine == nil)
        #expect(try syncRun(#"{"wishlist_items":3}"#, status: "failed").wishlistLine == nil)
        #expect(try syncRun(#"{"wishlist_items":3}"#, platform: "gog").wishlistLine == nil)
    }

    @Test func errors() {
        #expect(APIClient.detail(from: Data(#"{"detail":"Profile not found"}"#.utf8)) == "Profile not found")
        #expect(APIClient.detail(from: Data(#"{"detail":[{"msg":"too short"},{"msg":"bad"}]}"#.utf8)) == "too short bad")
        #expect(APIClient.detail(from: Data("nope".utf8)) == nil)
        #expect(throws: APIError.self) { try APIClient.decode(Board.self, from: Data("{}".utf8)) }
    }
}
