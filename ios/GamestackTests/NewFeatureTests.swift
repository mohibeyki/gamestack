import Foundation
import Testing
@testable import Gamestack

// Logic around the playtime, review, upcoming and bulk-move responses: time to beat, Pick for me, activity buckets and the "older server" detection.

struct ActivityLogicTests {
    private func days(_ minutes: [Int]) -> [Activity.Day] {
        minutes.enumerated().map { Activity.Day(date: String(format: "2026-01-%02d", $0.offset + 1), minutes: $0.element) }
    }

    @Test func lastDaysSumsTheEnd() {
        let byDay = days([10, 20, 30, 40])
        #expect(ActivityLogic.lastDays(byDay, 2) == 70)
        #expect(ActivityLogic.lastDays(byDay, 30) == 100)
        #expect(ActivityLogic.lastDays([], 7) == 0)
    }

    @Test func backlogNote() {
        #expect(ActivityLogic.backlogNote(.init(hours: 517, games: 14, unknown: 1)) == "To beat 14 games not finished; 1 without an estimate")
        #expect(ActivityLogic.backlogNote(.init(hours: 3, games: 1, unknown: 0)) == "To beat 1 game not finished")
    }

    @Test func weeklyBucketsEndTodayAndDropPartialWeeks() {
        // 17 days: two full weeks ending today, the 3 oldest days are a partial week and are left out.
        let byDay = days((1...17).map { $0 })
        let weeks = ActivityLogic.weeklyBuckets(byDay)
        #expect(weeks.count == 2)
        #expect(weeks[0].start == "2026-01-04")
        #expect(weeks[0].minutes == (4...10).reduce(0, +))
        #expect(weeks[1].start == "2026-01-11")
        #expect(weeks[1].minutes == (11...17).reduce(0, +))
        #expect(ActivityLogic.weeklyBuckets(days([1, 2, 3])).isEmpty)
    }

    @Test func weeklyBucketsCapAtChartWeeks() {
        let weeks = ActivityLogic.weeklyBuckets(days(Array(repeating: 60, count: 182)))
        #expect(weeks.count == ActivityLogic.chartWeeks)
        #expect(weeks.allSatisfy { $0.minutes == 420 })
        #expect(ActivityLogic.weeklyBuckets(days(Array(repeating: 60, count: 366))).count == ActivityLogic.chartWeeks)
    }

    @Test func hoursText() {
        #expect(ActivityLogic.hours(minutes: 0) == "0 h")
        #expect(ActivityLogic.hours(minutes: 270) == "4.5 h")
        #expect(ActivityLogic.hours(minutes: 600) == "10 h")
    }
}

struct TimeToBeatLogicTests {
    private func entry(_ id: Int, _ name: String, _ ttb: TimeToBeat?, column: String = "Owned", completed: Bool = false) -> Entry {
        let stores = completed ? [StoreSource(platform: "Steam", appId: "\(id)", perfect: true)] : []
        let game = GameSummary(igdbId: id, name: name, timeToBeat: ttb)
        return Entry(card: Card(id: id, igdbId: id, position: id, notes: "", game: game, stores: stores, dlc: []), columnId: 1, columnName: column)
    }

    private let long = TimeToBeat(hastily: 20, normally: 30, completely: 60, count: 10)
    private let short = TimeToBeat(hastily: nil, normally: 9.9, completely: nil, count: 3)

    @Test func estimateOrder() {
        #expect(TimeToBeat(hastily: 5, normally: 8, completely: 12).estimate == 8)
        #expect(TimeToBeat(hastily: 5, normally: nil, completely: 12).estimate == 5)
        #expect(TimeToBeat(hastily: nil, normally: nil, completely: 12).estimate == 12)
        #expect(TimeToBeat().estimate == nil)
    }

    @Test func shortIsUnderTenHoursAndUnknownIsNotShort() {
        #expect(entry(1, "a", short).card.game.isShort)
        #expect(!entry(2, "b", TimeToBeat(normally: 10)).card.game.isShort)
        #expect(!entry(3, "c", nil).card.game.isShort)
        #expect(!entry(4, "d", TimeToBeat()).card.game.isShort)
        #expect(FilterKey.short.matches(entry(1, "a", short).card))
        #expect(!FilterKey.short.matches(entry(3, "c", nil).card))
        #expect(FilterKey.short.label == "Short (< 10 h)")
    }

    @Test func shortestToBeatSortsUnknownLastAndTiesByTitle() {
        let entries = [entry(1, "Zed", long), entry(2, "Unknown", nil), entry(3, "Beta", short), entry(4, "Alpha", short),
                       entry(5, "Fallback", TimeToBeat(hastily: nil, normally: nil, completely: 15))]
        let sorted = LibraryLogic.sort(entries, by: .beat).map(\.card.game.name)
        #expect(sorted == ["Alpha", "Beta", "Fallback", "Zed", "Unknown"])
        #expect(SortKey.beat.label == "Shortest to beat")
    }

    @Test func pickCandidatesPreferPlaylistAndSkipFinished() {
        func column(_ id: Int, _ name: String, _ cards: [Card]) -> Column { Column(id: id, name: name, position: id, cards: cards) }
        let a = entry(1, "A", long).card, b = entry(2, "B", short).card
        let done = entry(3, "Done", long, completed: true).card
        let columns = [column(1, "Owned", [a]), column(2, " Playlist ", [b, done])]
        let picked = LibraryLogic.pickCandidates(in: columns)
        #expect(picked.cards.map(\.id) == [2])
        #expect(picked.source == "Playlist")
        // An empty Playlist falls back to Owned.
        let fallback = LibraryLogic.pickCandidates(in: [column(1, "Owned", [a, done]), column(2, "Playlist", [])])
        #expect(fallback.cards.map(\.id) == [1])
        #expect(fallback.source == "Owned games")
        #expect(LibraryLogic.pickCandidates(in: [column(1, "Wishlist", [a])]).cards.isEmpty)
    }

    @Test func pickAvoidsTheCurrentGameUnlessItIsTheOnlyOne() {
        var generator = SystemRandomNumberGenerator()
        let pool = [entry(1, "A", long).card, entry(2, "B", long).card]
        for _ in 0..<20 { #expect(LibraryLogic.pick(from: pool, avoiding: 1, using: &generator)?.id == 2) }
        #expect(LibraryLogic.pick(from: [pool[0]], avoiding: 1, using: &generator)?.id == 1)
        #expect(LibraryLogic.pick(from: [], avoiding: nil, using: &generator) == nil)
    }

    @Test func tileTextForTimeToBeat() {
        #expect(Format.timeToBeat(long) == "~30\u{00A0}h main · 60\u{00A0}h complete")
    }
}

struct BulkEditLogicTests {
    @Test func chunksOfFiveHundred() {
        let ids = Array(1...1201)
        let chunks = ids.chunked(into: APIClient.bulkLimit)
        #expect(chunks.map(\.count) == [500, 500, 201])
        #expect(chunks.flatMap { $0 } == ids)
        #expect([Int]().chunked(into: 500).isEmpty)
    }

    @Test func olderServersAreRecognised() {
        // 405: the path exists for other methods; bare 404: no such route. A card that is really missing says so.
        #expect(APIClient.unsupportedIfMissing(APIError.server(status: 405, message: "Method Not Allowed")) as? APIError == .unsupported)
        #expect(APIClient.unsupportedIfMissing(APIError.notFound("Not Found")) as? APIError == .unsupported)
        #expect(APIClient.unsupportedIfMissing(APIError.notFound("Card not found")) as? APIError == .notFound("Card not found"))
        #expect(APIClient.unsupportedIfMissing(APIError.server(status: 500, message: "boom")) as? APIError == .server(status: 500, message: "boom"))
        #expect(APIError.unsupported.userMessage.contains("server"))
    }

    @Test func requestBodyMatchesTheDocs() throws {
        let client = APIClient(baseURL: URL(string: "http://h:1")!, profileId: 3)
        let body = try JSONSerialization.jsonObject(with: client.json(["card_ids": [12, 7], "target_column_id": 3])) as? [String: Any]
        #expect(body?["card_ids"] as? [Int] == [12, 7])
        #expect(body?["target_column_id"] as? Int == 3)
    }
}
