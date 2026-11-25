import Foundation
import Testing
@testable import Gamestack

// Decoding of the playtime, review, upcoming and bulk-move responses (fixtures captured from the seeded backend) and the
// logic around them: time to beat, Pick for me, activity buckets, bulk undo and the "older server" detection.

struct NewDecodingTests {
    @Test func activity() throws {
        let activity = try decode(Activity.self, "activity")
        #expect(activity.days == 30)
        #expect(activity.byDay.count == 30)
        #expect(activity.byDay.reduce(0) { $0 + $1.minutes } == activity.totalMinutes)
        let top = try #require(activity.games.first)
        #expect(top.minutes >= (activity.games.last?.minutes ?? 0))
        #expect(DateParsing.date(top.lastActive) != nil)
    }

    @Test func gameActivity() throws {
        let history = try decode(GameActivity.self, "game_activity")
        #expect(history.igdbId == 1001)
        #expect(history.playtimeHistory.count >= 2)
        let minutes = history.playtimeHistory.map(\.minutes)
        #expect(minutes == minutes.sorted())
        #expect(ActivityLogic.historyCaption(history.playtimeHistory)?.contains(" to ") == true)
    }

    @Test func gameActivityWithoutPoints() throws {
        let history = try APIClient.decode(GameActivity.self, from: Data(#"{"igdb_id":5,"playtime_history":[]}"#.utf8))
        #expect(history.playtimeHistory.isEmpty)
        #expect(ActivityLogic.historyCaption(history.playtimeHistory) == nil)
    }

    @Test func review() throws {
        let review = try decode(YearReview.self, "review")
        #expect(review.year == 2026)
        #expect(review.years == [2025, 2026])
        #expect(!review.empty)
        #expect(review.finished.count == review.finished.games.count)
        #expect(review.finished.games.first?.finishDate?.hasPrefix("2026") == true)
        #expect(review.byMonth.count == 12)
        #expect(review.byMonth.map(\.finished).reduce(0, +) == review.finished.count)
        #expect(review.achievements.unlocked > 0)
        let rarest = try #require(review.achievements.rarest)
        #expect(rarest.rarity != nil)
        #expect(!rarest.gameName.isEmpty)
        #expect(review.playtime.available)
        #expect(review.playtime.partial == true)
        #expect(review.playtime.totalMinutes != nil)
        #expect(review.playtime.topGames.count <= 10)
        #expect(!review.genres.isEmpty)
        #expect(review.added.count >= review.added.games.count)
    }

    @Test func emptyReview() throws {
        let review = try decode(YearReview.self, "review_empty")
        #expect(review.empty)
        #expect(review.finished.count == 0)
        #expect(!review.playtime.available)
        #expect(review.playtime.totalMinutes == nil)
        #expect(review.achievements.rarest == nil)
        #expect(review.byMonth.allSatisfy { $0.minutes == nil })
    }

    @Test func reviewWithPerfectGames() throws {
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
        #expect(review.perfect.platinums == 1)
        #expect(Set(review.perfect.games.map(\.id)).count == 2) // the same game can be platinum on one store and 100% on another
    }

    @Test func upcoming() throws {
        let upcoming = try decode(Upcoming.self, "upcoming")
        #expect(upcoming.today == "2026-11-24")
        #expect(upcoming.count == upcoming.groups.reduce(0) { $0 + $1.games.count })
        #expect(upcoming.groups.map(\.key) == ["2026-11", "2026-12", "2027-01", "2027-Q2", "2027"])
        let out = try #require(upcoming.groups.first?.games.first)
        #expect(out.released)
        #expect(out.status == "Wishlist")
        #expect(out.dateLabel == "Nov 19, 2026")
        let quarter = try #require(upcoming.groups.first { $0.key == "2027-Q2" }?.games.first)
        #expect(quarter.datePrecision == "quarter")
        #expect(quarter.dateLabel == "Q2 2027")
        #expect(!quarter.released)
        #expect(!quarter.platforms.isEmpty)
    }

    @Test func statsBacklog() throws {
        let stats = try decode(Stats.self, "stats_backlog")
        let backlog = try #require(stats.backlog)
        #expect(backlog.hours == 517.0)
        #expect(backlog.games == 14)
        #expect(backlog.unknown == 1)
        #expect(ActivityLogic.backlogNote(backlog) == "To beat 14 games not finished; 1 without an estimate")
        #expect(ActivityLogic.backlogNote(.init(hours: 3, games: 1, unknown: 0)) == "To beat 1 game not finished")
        // Older servers have no backlog block.
        #expect(try decode(Stats.self, "stats").backlog == nil)
    }

    @Test func steamWishlistSetting() throws {
        #expect(try decode(IntegrationStatuses.self, "integrations_steam").steam.importWishlist == true)
        #expect(try decode(IntegrationStatuses.self, "integrations").steam.importWishlist == nil)
    }

    @Test func wishlistRunSummary() throws {
        let run = try #require(try decode(SyncRunList.self, "sync_runs_wishlist").runs.first)
        #expect(run.wishlistLine == "12 wishlisted on Steam, 7 added · 2 not matched to IGDB")
        #expect(run.counters.map(\.key) == ["matched", "unmatched"]) // wishlist keys have their own line
        let plain = try #require(try decode(SyncRunList.self, "sync_runs").runs.last)
        #expect(plain.wishlistLine == nil)
    }

    @Test func wishlistLineVariants() throws {
        func run(_ summary: String, status: String = "completed", platform: String = "steam") throws -> SyncRun {
            try APIClient.decode(SyncRun.self, from: Data(#"{"id":1,"platform":"\#(platform)","status":"\#(status)","summary":\#(summary)}"#.utf8))
        }
        #expect(try run(#"{"wishlist_items":0,"wishlist_added":0}"#).wishlistLine == "0 wishlisted on Steam, 0 added")
        #expect(try run(#"{"wishlist_items":3}"#).wishlistLine == "3 wishlisted on Steam, 0 added")
        #expect(try run(#"{"matched":2}"#).wishlistLine == nil) // the step did not finish
        #expect(try run(#"{"wishlist_items":3}"#, status: "failed").wishlistLine == nil)
        #expect(try run(#"{"wishlist_items":3}"#, platform: "gog").wishlistLine == nil)
    }

    @Test func bulkMove() throws {
        let result = try decode(BulkMoveResult.self, "bulk_move")
        #expect(result.columnId == 2)
        #expect(result.previous.count == 2)
        #expect(result.previous.map(\.beforeCardId) == [15, 28])
        #expect(result.previous.map(\.position) == [2048, 3072])
        #expect(result.cards?.count == 2)
        let last = try APIClient.decode(BulkMoveResult.self, from: Data(#"{"ok":true,"column_id":3,"previous":[{"card_id":1,"column_id":1,"position":1,"before_card_id":null}]}"#.utf8))
        #expect(last.previous[0].beforeCardId == nil)
        #expect(last.cards == nil)
    }

    @Test func timeToBeatIsOptionalEverywhere() throws {
        let old = try APIClient.decode(GameSummary.self, from: Data(#"{"igdb_id":1,"name":"Old"}"#.utf8))
        #expect(old.timeToBeat == nil)
        #expect(old.beatHours == nil)
        #expect(!old.isShort)
        let known = try APIClient.decode(GameSummary.self, from: Data(#"{"igdb_id":1,"name":"N","time_to_beat":{"hastily":6.5,"normally":null,"completely":null,"count":null}}"#.utf8))
        #expect(known.beatHours == 6.5)
        #expect(known.isShort)
    }
}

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
