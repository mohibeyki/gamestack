import Foundation
import Testing
@testable import Gamestack

struct AchievementsTests {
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
        #expect(Format.monthLabel("2026-03") == Calendar.current.shortMonthSymbols[2])
        #expect(Format.monthLabel("bad") == "bad")
    }
}
