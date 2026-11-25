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

struct DecodingTests {
    @Test func profiles() throws {
        let list = try decode(ProfileList.self, "profiles")
        #expect(list.profiles.map(\.name) == ["Alex", "Sam"])
    }

    @Test func board() throws {
        let board = try decode(Board.self, "board")
        #expect(board.columns.count == 7)
        #expect(board.columns.map(\.name).first == "Wishlist")
        #expect(board.syncing == [])
        let all = board.columns.flatMap(\.cards)
        #expect(all.count == 9)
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
    }

    @Test func boardWithoutSyncingField() throws {
        let board = try APIClient.decode(Board.self, from: Data(#"{"columns":[]}"#.utf8))
        #expect(board.syncing == nil)
        #expect(Format.syncingMessage(board.syncing) == nil)
    }

    @Test func playstationStore() throws {
        let board = try decode(Board.self, "board")
        let celeste = try #require(board.columns.flatMap(\.cards).first { $0.igdbId == 26165 })
        let psn = try #require(celeste.stores.first)
        #expect(psn.platform == "PlayStation")
        #expect(psn.platinum == true)
        #expect(psn.platforms == ["PS4"])
        #expect(psn.owned == true)
        #expect(psn.trophyProgress == 100)
        #expect(psn.appId == "concept:1")
    }

    @Test func gameDetail() throws {
        let detail = try decode(GameDetail.self, "game_detail")
        #expect(detail.game.name == "Elden Ring")
        #expect(detail.card?.columnId != nil)
        #expect(detail.igdbData?.summary?.contains("Elden Ring") == true)
        #expect(detail.igdbData?.genreNames == ["RPG", "Adventure"])
        #expect(detail.igdbData?.developerNames == ["Some Studio"])
        #expect(detail.stores.first?.achievementsEarned == 20)
        #expect(detail.dlc.count == 1)
    }

    @Test func stats() throws {
        let stats = try decode(Stats.self, "stats")
        #expect(stats.gameCount == 9)
        #expect(stats.columnCounts.count == 7)
        #expect(stats.playtime.totalMinutes > 0)
        #expect(stats.storeCounts.steam == 4)
        #expect(stats.ratings.distribution.count == 5)
        #expect(stats.finishedByYear.map(\.year) == [2023])
        #expect(stats.topPlayed.first?.name == "The Witcher 3: Wild Hunt")
    }

    @Test func integrations() throws {
        let status = try decode(IntegrationStatuses.self, "integrations")
        #expect(status.steam.configured == false)
        #expect(status.psn.needsReconnect == false)
        #expect(status.gog?.loginUrl?.hasPrefix("https://auth.gog.com") == true)
        #expect(status.igdb.shared == false)
    }

    @Test func syncRuns() throws {
        let runs = try decode(SyncRunList.self, "sync_runs").runs
        #expect(runs.count == 2)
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
    }

    @Test func activeRun() throws {
        let run = try APIClient.decode(SyncRun.self, from: Data(#"{"id":3,"platform":"gog","status":"running","started_at":"2026-01-01T10:00:00","finished_at":null,"summary":{},"error_message":null}"#.utf8))
        #expect(run.isActive)
    }

    @Test func unmatched() throws {
        let steam = try decode(SteamUnmatchedResponse.self, "steam_unmatched").items
        #expect(steam.first?.appId == "555")
        #expect(steam.first?.playtimeForever == 120)
        let psn = try decode(PSNUnmatchedResponse.self, "psn_unmatched").items
        #expect(psn.first?.titleId == "concept:2")
        let gog = try decode(GOGUnmatchedResponse.self, "gog_unmatched").items
        #expect(gog.first?.productId == "999")
    }

    @Test func cardUpdate() throws {
        let result = try decode(CardUpdateResult.self, "card_update")
        #expect(result.userRating == 3)
        #expect(result.finishDate == nil)
    }

    @Test func errorDetail() {
        #expect(APIClient.detail(from: Data(#"{"detail":"Profile not found"}"#.utf8)) == "Profile not found")
        #expect(APIClient.detail(from: Data(#"{"detail":[{"msg":"too short"},{"msg":"bad"}]}"#.utf8)) == "too short bad")
        #expect(APIClient.detail(from: Data("nope".utf8)) == nil)
    }

    @Test func decodingFailureIsReported() {
        #expect(throws: APIError.self) { try APIClient.decode(Board.self, from: Data("{}".utf8)) }
    }
}
