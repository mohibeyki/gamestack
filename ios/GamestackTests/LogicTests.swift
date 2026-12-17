import Foundation
import Testing
@testable import Gamestack

struct ServerURLTests {
    @Test func normalize() {
        #expect(ServerURL.normalize("192.168.1.10:8080")?.absoluteString == "http://192.168.1.10:8080")
        #expect(ServerURL.normalize("  http://nas.local:8080/  ")?.absoluteString == "http://nas.local:8080")
        #expect(ServerURL.normalize("https://games.example.ts.net///")?.absoluteString == "https://games.example.ts.net")
        #expect(ServerURL.normalize("https://nas/gamestack/?x=1#top")?.absoluteString == "https://nas/gamestack")
        #expect(ServerURL.normalize("") == nil)
        #expect(ServerURL.normalize("not a url") == nil)
        #expect(ServerURL.normalize("ftp://host") == nil)
        #expect(ServerURL.normalize("http://") == nil)
        #expect(ServerURL.normalize("gamestack.biook.me")?.absoluteString == "https://gamestack.biook.me")
    }

    @Test func plainHTTPIsForLocalDevelopmentOnly() throws {
        #expect(try ServerURL.validate("https://gamestack.biook.me", allowsLocalHTTP: false) == ServerURL.production)
        #expect(try ServerURL.validate("http://192.168.1.10:8080", allowsLocalHTTP: true).scheme == "http")
        #expect(try ServerURL.validate("localhost:8765", allowsLocalHTTP: true).scheme == "http")
        #expect(throws: APIError.httpsRequired) { try ServerURL.validate("http://192.168.1.10:8080", allowsLocalHTTP: false) }
        #expect(throws: APIError.httpsRequired) { try ServerURL.validate("http://example.com", allowsLocalHTTP: true) }
        #expect(throws: APIError.httpsRequired) { try ServerURL.validate("http://172.32.0.1", allowsLocalHTTP: true) }
        #expect(throws: APIError.invalidURL) { try ServerURL.validate("ftp://host") }
        #expect(ServerURL.isLocalNetwork("172.20.1.1") && ServerURL.isLocalNetwork("nas.local") && !ServerURL.isLocalNetwork("10.example.com"))
    }

    @Test func imageUrlsAreHttpsAndLarge() {
        #expect(ServerURL.image("//images.igdb.com/igdb/image/upload/t_thumb/co1.jpg")?.absoluteString
                == "https://images.igdb.com/igdb/image/upload/t_cover_big/co1.jpg")
        #expect(ServerURL.image("http://images.igdb.com/x/t_cover_big/a.jpg")?.scheme == "https")
        #expect(ServerURL.image("https://image.api.playstation.com/a.png", large: false)?.absoluteString == "https://image.api.playstation.com/a.png")
        #expect(ServerURL.image(nil) == nil)
        #expect(ServerURL.image("  ") == nil)
    }

    @Test func sessionHeaderAndEncodedIds() throws {
        let client = APIClient(baseURL: URL(string: "http://h:1/base")!, sessionToken: "tok")
        let request = try client.makeRequest("GET", "/api/v1/board")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
        #expect(request.value(forHTTPHeaderField: "X-Gamestack-Profile") == nil)
        #expect(request.url?.absoluteString == "http://h:1/base/api/v1/board")
        let item = UnmatchedItem(store: .psn, itemId: "concept:12/3 x", title: "x")
        #expect(client.itemPath(item, "match") == "/api/v1/sync/psn/items/concept:12%2F3%20x/match")
        let anonymous = try APIClient(baseURL: URL(string: "http://h:1")!).makeRequest("GET", "/api/v1/board")
        #expect(anonymous.value(forHTTPHeaderField: "Authorization") == nil)
        let login = try client.nativeLoginURL(provider: "steam")
        #expect(login.absoluteString == "http://h:1/base/api/auth/steam/login?native=1")
    }
}

private func card(
    id: Int, name: String, stores: [StoreSource] = [], rating: Int? = nil, release: String? = nil, dlc: [GameSummary] = []
) -> Card {
    Card(id: id, igdbId: id * 10, position: id, notes: "", userRating: rating, finishDate: nil,
         game: GameSummary(igdbId: id * 10, name: name, releaseDate: release), stores: stores, dlc: dlc)
}

private func store(_ platform: String, minutes: Int? = nil, last: String? = nil, progress: Int? = nil, perfect: Bool = false, platinum: Bool = false) -> StoreSource {
    StoreSource(platform: platform, appId: "1", playtimeForever: minutes, lastPlayedAt: last, trophyProgress: progress,
                platinum: platinum, perfect: perfect)
}

private func board(_ cards: [Card]) -> Board {
    Board(columns: [Column(id: 1, name: "Owned", position: 1, cards: cards)], syncing: nil)
}

struct LibraryLogicTests {
    let cards = [
        card(id: 1, name: "Zelda", stores: [store("Steam", minutes: 600, last: "2026-01-02T00:00:00")], rating: 5, release: "2017-03-03"),
        card(id: 2, name: "alpha", stores: [store("GOG")], release: "2020-01-01"),
        card(id: 3, name: "Brawl", stores: [store("Steam", minutes: 0)], rating: 2),
        card(id: 4, name: "Celeste", stores: [store("PlayStation", minutes: 60, progress: 100, perfect: true, platinum: true)],
             dlc: [GameSummary(igdbId: 1, name: "DLC")]),
        card(id: 5, name: "Dusk"),
    ]

    private func names(_ entries: [Entry]) -> [String] { entries.map(\.card.game.name) }

    @Test func unknownPlaytimeIsNotUnplayed() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        // Only the Steam game with 0 minutes is unplayed; GOG (nil) and no-store games are unknown.
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.unplayed])) == ["Brawl"])
        #expect(cards[1].hoursPlayed == nil)
        #expect(cards[4].hoursPlayed == nil)
    }

    @Test func storeAndFlagFilters() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.steam])) == ["Zelda", "Brawl"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.gog])) == ["alpha"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.psn, .platinum])) == ["Celeste"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.rated])) == ["Zelda", "Brawl"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.dlc])) == ["Celeste"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.steam, .rated, .unplayed])) == ["Brawl"])
    }

    @Test func searchIgnoresCase() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        #expect(names(LibraryLogic.filter(all, search: "  ZEL ", filters: [])) == ["Zelda"])
        #expect(LibraryLogic.filter(all, search: "nothing", filters: []).isEmpty)
    }

    @Test func sorts() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        #expect(names(LibraryLogic.sort(all, by: .manual)) == ["Zelda", "alpha", "Brawl", "Celeste", "Dusk"])
        #expect(names(LibraryLogic.sort(all, by: .title)) == ["alpha", "Brawl", "Celeste", "Dusk", "Zelda"])
        // Most played: 10h, 1h, 0h, then unknown last in their own order.
        #expect(names(LibraryLogic.sort(all, by: .played)) == ["Zelda", "Celeste", "Brawl", "alpha", "Dusk"])
        #expect(names(LibraryLogic.sort(all, by: .recent)).first == "Zelda")
        #expect(names(LibraryLogic.sort(all, by: .release)).prefix(2) == ["alpha", "Zelda"])
        #expect(names(LibraryLogic.sort(all, by: .rating)).prefix(2) == ["Zelda", "Brawl"])
    }

    @Test func countsFollowFilters() {
        let b = Board(columns: [
            Column(id: 1, name: "Owned", position: 1, cards: Array(cards.prefix(3))),
            Column(id: 2, name: "Done", position: 2, cards: Array(cards.suffix(2))),
        ], syncing: nil)
        let none = LibraryLogic.counts(in: b, search: "", filters: [])
        #expect(none.all == 5)
        #expect(none.byColumn == [1: 3, 2: 2])
        let steam = LibraryLogic.counts(in: b, search: "", filters: [.steam])
        #expect(steam.all == 2)
        #expect(steam.byColumn == [1: 2, 2: 0])
    }

    @Test func columnScopedEntries() {
        let b = Board(columns: [
            Column(id: 1, name: "A", position: 1, cards: [cards[0]]),
            Column(id: 2, name: "B", position: 2, cards: [cards[1]]),
        ], syncing: nil)
        #expect(LibraryLogic.entries(in: b, columnId: 2).map(\.card.id) == [2])
        #expect(LibraryLogic.entries(in: b, columnId: nil).map(\.columnName) == ["A", "B"])
    }

    @Test func playtimeAndProgressHelpers() {
        #expect(cards[0].hoursPlayed == 10)
        #expect(cards[3].trophyProgress == 100)
        #expect(cards[3].hasPlatinum)
        #expect(cards[3].isCompleted)
        #expect(cards[0].storeLabel == "Steam")
        #expect(card(id: 9, name: "x", stores: [store("Steam"), store("PlayStation")]).storeLabel == "Steam + PS")
        #expect(cards[4].storeLabel == "Library")
        #expect(Format.hours(0) == "")
        #expect(Format.hours(2.54) == "2.5h")
        #expect(Format.hours(12.6) == "13h")
        #expect(Format.playtime(minutes: 90) == "1.5 h")
        #expect(Format.playtime(minutes: 60 * 1234) == "1,234 h")
    }

    @Test func timeToBeatText() {
        #expect(Format.timeToBeat(nil) == nil)
        #expect(Format.timeToBeat(TimeToBeat(hastily: 8.5, normally: 12.0, completely: 20.3, count: 14)) == "~12\u{00A0}h main · 20\u{00A0}h complete")
        #expect(Format.timeToBeat(TimeToBeat(hastily: 8.5, normally: nil, completely: nil)) == "~8.5\u{00A0}h main")
        #expect(Format.timeToBeat(TimeToBeat(hastily: nil, normally: nil, completely: 30)) == "~30\u{00A0}h complete")
        #expect(Format.timeToBeat(TimeToBeat(hastily: nil, normally: 5, completely: 5.2)) == "~5\u{00A0}h main")
        #expect(Format.timeToBeat(TimeToBeat()) == nil)
    }

    @Test func recentSortPutsUnknownLastAndKeepsTies() {
        func entry(_ id: Int, _ last: String?) -> Entry {
            let store = StoreSource(platform: "Steam", appId: "1", lastPlayedAt: last)
            let card = Card(id: id, igdbId: id, position: id, notes: "", userRating: nil, finishDate: nil,
                            game: GameSummary(igdbId: id, name: "G\(id)"), stores: [store], dlc: [])
            return Entry(card: card, columnId: 1, columnName: "A")
        }
        let sorted = LibraryLogic.sort([entry(1, nil), entry(2, "2026-01-01T00:00:00+00:00"), entry(3, "2026-02-01T00:00:00Z"), entry(4, nil)], by: .recent)
        #expect(sorted.map(\.id) == [3, 2, 1, 4])
    }

    @Test func recentSortOrdersPlayedByDateThenTitleAndUnplayedByBoardOrder() {
        func entry(_ id: Int, _ name: String, _ last: String?) -> Entry {
            let store = StoreSource(platform: "Steam", appId: "1", lastPlayedAt: last)
            let card = Card(id: id, igdbId: id, position: id, notes: "", userRating: nil, finishDate: nil,
                            game: GameSummary(igdbId: id, name: name), stores: [store], dlc: [])
            return Entry(card: card, columnId: 1, columnName: "A")
        }
        let board = [entry(1, "Zed", nil), entry(2, "Beta", "2026-01-01T00:00:00Z"), entry(3, "Alpha", "2026-01-01T00:00:00+00:00"),
                     entry(4, "Aaa", nil), entry(5, "New", "2026-02-01T00:00:00Z")]
        #expect(LibraryLogic.sort(board, by: .recent).map(\.id) == [5, 3, 2, 1, 4])
        #expect(LibraryLogic.sort(board, by: .manual).map(\.id) == [1, 2, 3, 4, 5])
    }

    @Test func recentIsTheDefaultSortAndListedFirst() {
        #expect(SortKey.standard == .recent)
        #expect(SortKey.allCases.first == .recent)
        #expect(SortKey.allCases.contains(.manual))
    }

    @Test func syncingMessage() {
        #expect(Format.syncingMessage(nil) == nil)
        #expect(Format.syncingMessage([]) == nil)
        #expect(Format.syncingMessage(["steam"]) == "Updating from Steam…")
        #expect(Format.syncingMessage(["steam", "psn", "gog"]) == "Updating from Steam, PlayStation and GOG…")
    }

    @Test func coverFallsBackToStoreArtwork() {
        var c = card(id: 1, name: "x", stores: [StoreSource(platform: "GOG", appId: "1", imageUrl: "https://images.gog-statics.com/a.jpg")])
        #expect(c.coverURL?.absoluteString == "https://images.gog-statics.com/a.jpg")
        c.game.coverUrl = "//images.igdb.com/igdb/image/upload/t_thumb/co.jpg"
        #expect(c.coverURL?.absoluteString == "https://images.igdb.com/igdb/image/upload/t_cover_big/co.jpg")
    }

    @Test func dragPayloadRoundTrips() {
        #expect(DragPayload.cardId(DragPayload.text(cardId: 42)) == 42)
        #expect(DragPayload.cardId("hello") == nil)
    }
}

struct NoticeTests {
    private let now = DateParsing.date("2026-01-10T00:00:00Z")!

    @Test func psnExpiry() {
        func psn(_ expires: String?, configured: Bool = true, reconnect: Bool = false) -> IntegrationStatuses.PSN {
            .init(configured: configured, onlineId: nil, expiresAt: expires, needsReconnect: reconnect)
        }
        #expect(ConnectionNotice.psn(nil, now: now) == nil)
        #expect(ConnectionNotice.psn(psn("2026-03-10T00:00:00+00:00"), now: now) == nil)
        #expect(ConnectionNotice.psn(psn("2026-01-13T00:00:00+00:00"), now: now) == "Your PlayStation sign-in expires in 3 days.")
        #expect(ConnectionNotice.psn(psn("2026-01-11T00:00:00+00:00"), now: now) == "Your PlayStation sign-in expires in 1 day.")
        #expect(ConnectionNotice.psn(psn(nil, reconnect: true), now: now) == "Your PlayStation sign-in has expired.")
        #expect(ConnectionNotice.psn(psn(nil, configured: false), now: now) == nil)
    }
}

struct ActivityLogicTests {
    private func days(_ minutes: [Int]) -> [Activity.Day] {
        minutes.enumerated().map { Activity.Day(date: String(format: "2026-01-%02d", $0.offset + 1), minutes: $0.element) }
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
        // Capped at the chart's width.
        let capped = ActivityLogic.weeklyBuckets(days(Array(repeating: 60, count: 182)))
        #expect(capped.count == ActivityLogic.chartWeeks)
        #expect(capped.allSatisfy { $0.minutes == 420 })
        #expect(ActivityLogic.weeklyBuckets(days(Array(repeating: 60, count: 366))).count == ActivityLogic.chartWeeks)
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
    }

    @Test func shortestToBeatSortsUnknownLastAndTiesByTitle() {
        let entries = [entry(1, "Zed", long), entry(2, "Unknown", nil), entry(3, "Beta", short), entry(4, "Alpha", short),
                       entry(5, "Fallback", TimeToBeat(hastily: nil, normally: nil, completely: 15))]
        let sorted = LibraryLogic.sort(entries, by: .beat).map(\.card.game.name)
        #expect(sorted == ["Alpha", "Beta", "Fallback", "Zed", "Unknown"])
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
}

struct BulkEditLogicTests {
    @Test func olderServersAreRecognised() {
        // 405: the path exists for other methods; bare 404: no such route. A card that is really missing says so.
        #expect(APIClient.unsupportedIfMissing(APIError.server(status: 405, message: "Method Not Allowed")) as? APIError == .unsupported)
        #expect(APIClient.unsupportedIfMissing(APIError.notFound("Not Found")) as? APIError == .unsupported)
        #expect(APIClient.unsupportedIfMissing(APIError.notFound("Card not found")) as? APIError == .notFound("Card not found"))
        #expect(APIClient.unsupportedIfMissing(APIError.server(status: 500, message: "boom")) as? APIError == .server(status: 500, message: "boom"))
        #expect(APIError.unsupported.userMessage.contains("server"))
    }
}

struct AchievementLogicTests {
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

struct ProgressTextTests {
    private func goal(_ goal: Int?, done: Int, expected: Double?, onTrack: Bool?) -> Goals.Goal {
        Goals.Goal(goal: goal, done: done, expectedByNow: expected, onTrack: onTrack)
    }

    @Test func goalStatus() {
        #expect(ProgressText.goalStatus(goal(12, done: 7, expected: 11.0, onTrack: false)) == "Behind by 4")
        #expect(ProgressText.goalStatus(goal(12, done: 7, expected: 7.9, onTrack: true)) == "On track")
        #expect(ProgressText.goalStatus(goal(nil, done: 2, expected: nil, onTrack: nil)) == nil)
    }

    @Test func paceSentence() {
        let pace = Completion.Pace(finishedLast12Months: 6, perMonth: 0.5, backlog: 40, monthsToClear: 80)
        #expect(ProgressText.pace(pace) == "You finished 6 games in the last 12 months (0.5 a month). At that pace your backlog of 40 games takes about 80 months to clear.")
        let idle = Completion.Pace(finishedLast12Months: 0, perMonth: 0, backlog: 1, monthsToClear: nil)
        #expect(ProgressText.pace(idle) == "You haven't finished a game in the last 12 months, so there is no pace to measure yet. Your backlog is 1 game.")
    }

    @Test func targetAndGoneColdText() throws {
        #expect(ProgressText.targetLabel("beat") == "Beat it")
        #expect(ProgressText.targetLabel("complete") == "100% it")
        #expect(ProgressText.targetLabel(nil) == nil)
        let cold = try #require(try decode(Completion.self, "completion").goneCold.first)
        #expect(ProgressText.goneCold(cold) == "Last played 85 days ago · 3.5 h played")
    }

    @Test func burndownVerdictText() throws {
        func rows(_ backlogs: [Int]) -> [Completion.BurndownMonth] {
            backlogs.enumerated().map { .init(month: "2026-\(String(format: "%02d", $0.offset + 1))", added: 0, finished: 0, backlog: $0.element) }
        }
        #expect(ProgressText.burndownVerdict(try decode(Completion.self, "completion").burndown) == "Backlog down 2 this year")
        #expect(ProgressText.burndownVerdict(rows([10, 12, 15])) == "Backlog up 5 this year")
        #expect(ProgressText.burndownVerdict(rows([10, 3, 10])) == "Backlog flat this year")
        #expect(ProgressText.burndownVerdict(rows([10])) == "Backlog flat this year")
        #expect(ProgressText.burndownVerdict([]) == "Backlog flat this year")
    }

    @Test func tierAndCompletionLabels() {
        #expect(ProgressText.tierName(0) == nil)
        #expect(ProgressText.tierName(3) == "Gold")
        #expect(ProgressText.tierName(9) == "Diamond")
        #expect(ProgressText.completionLabel("mastered") == "100%")
        #expect(ProgressText.completionLabel(nil) == nil)
    }
}

struct HomeLogicTests {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    private func entry(_ id: Int, column: String, daysAgo: Double?, target: String? = nil) -> Entry {
        let last = daysAgo.map { ISO8601DateFormatter().string(from: Date(timeIntervalSince1970: 1_800_000_000 - $0 * 86400)) }
        var card = card(id: id, name: "G\(id)", stores: [store("Steam", last: last)])
        card.target = target
        return Entry(card: card, columnId: id, columnName: column)
    }

    @Test func playingStatusAndRecentGamesShowNewestFirstWithoutTheWishlist() {
        let rows = HomeLogic.nowPlaying([
            entry(1, column: "Owned", daysAgo: 20),
            entry(2, column: "Owned", daysAgo: 3),
            entry(3, column: "Wishlist", daysAgo: 1),
            entry(4, column: "Now playing", daysAgo: 30),
            entry(5, column: "Finished", daysAgo: 1),
            entry(6, column: "Playing", daysAgo: nil),
        ], now: now)
        #expect(rows.map(\.id) == [5, 2, 4, 6])
        #expect(rows.map(\.pinned) == [false, false, true, true])
    }

    @Test func endlessGamesGoToTheirOwnSection() {
        let rows = HomeLogic.nowPlaying([entry(1, column: "Owned", daysAgo: 1, target: "endless"), entry(2, column: "Owned", daysAgo: 2)], now: now)
        let split = HomeLogic.splitEndless(rows)
        #expect(split.main.map(\.id) == [2])
        #expect(split.endless.map(\.id) == [1])
    }

    @Test func playingStatusNames() {
        #expect(["Playing", " now Playing ", "Currently playing"].allSatisfy(HomeLogic.isPlayingStatus))
        #expect(!HomeLogic.isPlayingStatus("Playlist"))
    }

    @Test func destinationsSurviveStorage() {
        for destination in [Destination.home, .library(columnId: nil), .library(columnId: 4), .hidden, .together, .sync, .settings] {
            #expect(Destination(stored: destination.stored) == destination)
        }
        #expect(AppTab(.hidden) == .library)
        #expect(AppTab(.stats) == .settings && AppTab(.achievements) == .settings && AppTab(.progress) == .settings && AppTab(.account) == .settings)
        #expect(AppTab(.together) == .together)
        #expect(AppTab.allCases.map(\.rawValue) == ["home", "library", "upcoming", "together", "settings"])
    }
}
