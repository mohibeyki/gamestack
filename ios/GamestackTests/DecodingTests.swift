import Foundation
import Testing
@testable import Gamestack

private final class BundleToken {}

/// Fixtures are real backend responses (see the files in Fixtures/).
func fixture(_ name: String) throws -> Data {
    let bundle = Bundle(for: BundleToken.self)
    let url = try #require(bundle.url(forResource: name, withExtension: "json"), "missing fixture \(name)")
    return try Data(contentsOf: url)
}

func decode<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
    try APIClient.decode(type, from: fixture(name))
}

private let fixtureTypes: [String: any (Decodable & Sendable).Type] = [
    "profiles": ProfileList.self, "board": Board.self, "game_detail": GameDetail.self, "stats": Stats.self,
    "stats_backlog": Stats.self, "integrations": IntegrationStatuses.self, "integrations_steam": IntegrationStatuses.self,
    "sync_runs": SyncRunList.self, "sync_runs_wishlist": SyncRunList.self, "steam_unmatched": SteamUnmatchedResponse.self,
    "psn_unmatched": PSNUnmatchedResponse.self, "gog_unmatched": GOGUnmatchedResponse.self, "card_update": CardUpdateResult.self,
    "activity": Activity.self, "game_activity": GameActivity.self, "review": YearReview.self, "review_empty": YearReview.self,
    "upcoming": Upcoming.self, "bulk_move": BulkMoveResult.self, "achievements_steam": GameAchievements.self,
    "achievements_psn": GameAchievements.self, "achievements_recent": RecentUnlocks.self,
]

struct DecodingTests {
    /// Every documented response decodes into our model.
    @Test(arguments: fixtureTypes.keys.sorted()) func fixtureDecodes(_ name: String) throws {
        func open<T: Decodable>(_ type: T.Type) throws { _ = try decode(type, name) }
        let type = try #require(fixtureTypes[name] as (any Decodable.Type)?)
        try open(type)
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

    @Test func errors() {
        #expect(APIClient.detail(from: Data(#"{"detail":"Profile not found"}"#.utf8)) == "Profile not found")
        #expect(APIClient.detail(from: Data(#"{"detail":[{"msg":"too short"},{"msg":"bad"}]}"#.utf8)) == "too short bad")
        #expect(APIClient.detail(from: Data("nope".utf8)) == nil)
        #expect(throws: APIError.self) { try APIClient.decode(Board.self, from: Data("{}".utf8)) }
    }
}
