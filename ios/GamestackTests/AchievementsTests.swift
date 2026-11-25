import Foundation
import Testing
@testable import Gamestack

struct AchievementsTests {
    @Test func steamList() throws {
        let data = try decode(GameAchievements.self, "achievements_steam")
        #expect(data.igdbId == 1905)
        let list = try #require(data.stores.first)
        #expect(list.store == "steam")
        #expect(list.gameKey == "1145360")
        #expect(list.summary.total == 6)
        #expect(list.summary.earned == 4)
        #expect(list.summary.percent == 66)
        #expect(list.summary.byType == nil)
        let first = list.achievements[0]
        #expect(first.earned)
        #expect(first.iconLockedUrl?.hasSuffix("_gray.jpg") == true)
        #expect(first.trophyType == nil)
        #expect(first.rarity == 30.1)
        #expect(list.achievements.contains { $0.hidden && !$0.earned })
        #expect(list.achievements.last?.earned == false)
        #expect(list.achievements.last?.earnedAt == nil)
    }

    @Test func playstationList() throws {
        let list = try #require(try decode(GameAchievements.self, "achievements_psn").stores.first)
        #expect(list.store == "psn")
        #expect(list.gameKey == "NPWR1_00")
        #expect(list.summary.byType?["platinum"]?.earned == 1)
        #expect(list.summary.byType?["gold"]?.total == 2)
        #expect(list.achievements[0].trophyType == .platinum)
        #expect(list.achievements[0].group == "default")
        #expect(list.achievements[0].iconLockedUrl == nil)
    }

    @Test func recentUnlocks() throws {
        let unlocks = try decode(RecentUnlocks.self, "achievements_recent").unlocks
        #expect(unlocks.count == 8)
        let first = try #require(unlocks.first)
        #expect(!first.achievementId.isEmpty)
        #expect(DateParsing.date(first.earnedAt) != nil)
        // Newest first.
        let dates = unlocks.compactMap { DateParsing.date($0.earnedAt) }
        #expect(dates == dates.sorted(by: >))
        #expect(unlocks.contains { $0.trophyType == .platinum })
        #expect(unlocks.contains { $0.store == "steam" } && unlocks.contains { $0.store == "psn" })
    }

    @Test func statsBlock() throws {
        let ach = try #require(try decode(Stats.self, "stats").achievements)
        #expect(ach.total == 11)
        #expect(ach.unlocked == 8)
        #expect(ach.byMonth.count == 12)
        #expect(ach.byMonth.last?.month.count == 7)
        let rarities = ach.rarest.compactMap(\.rarity)
        #expect(!rarities.isEmpty)
        #expect(rarities == rarities.sorted())
    }

    @Test func statsWithoutBlockStillDecode() throws {
        var object = try #require(JSONSerialization.jsonObject(with: fixture("stats")) as? [String: Any])
        object.removeValue(forKey: "achievements")
        let stats = try APIClient.decode(Stats.self, from: JSONSerialization.data(withJSONObject: object))
        #expect(stats.achievements == nil)
    }

    @Test func groupsUnlocksByDay() throws {
        let unlocks = try decode(RecentUnlocks.self, "achievements_recent").unlocks
        let groups = UnlockGrouping.byDay(unlocks)
        #expect(groups.map(\.unlocks.count).reduce(0, +) == unlocks.count)
        #expect(groups.count >= 2)
        #expect(groups.map(\.day) == groups.map(\.day).sorted(by: >))
    }

    @Test func formatting() {
        #expect(AchievementText.rarity(2.54) == "2.5%")
        #expect(AchievementText.rarity(42.5) == "43%")
        #expect(AchievementText.rarity(nil) == nil)
        #expect(StatsView.monthLabel("2026-03") == Calendar.current.shortMonthSymbols[2])
        #expect(StatsView.monthLabel("bad") == "bad")
    }

    @Test func requestUsesRevealQuery() throws {
        let client = APIClient(baseURL: URL(string: "http://h:1")!, profileId: 1)
        let request = try client.makeRequest("GET", "/api/v1/games/5/achievements", query: [URLQueryItem(name: "reveal", value: "1")])
        #expect(request.url?.absoluteString == "http://h:1/api/v1/games/5/achievements?reveal=1")
    }
}
