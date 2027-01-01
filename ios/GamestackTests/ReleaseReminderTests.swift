import Foundation
import Testing
@testable import Gamestack

private let utc = TimeZone(identifier: "UTC")!
private let now = DateParsing.date("2027-03-01T12:00:00Z")!

private func card(_ id: Int, name: String? = nil) -> Card {
    Card(id: id, igdbId: id, position: id, notes: "", userRating: nil, finishDate: nil,
         game: GameSummary(igdbId: id, name: name ?? "G\(id)"), stores: [], dlc: [])
}

private func board(wishlist: [Card], owned: [Card] = [], hidden: [Card] = []) -> Board {
    Board(columns: [Column(id: 1, name: "Wishlist", position: 0, cards: wishlist),
                    Column(id: 2, name: "Owned", position: 1, cards: owned)],
          hidden: hidden.map { HiddenCard(card: $0, columnId: 1) })
}

private func release(_ id: Int, _ day: String?, _ precision: String = "day") -> Upcoming.Game {
    Upcoming.Game(igdbId: id, title: "G\(id)", releaseDate: day, datePrecision: precision, dateLabel: "", released: false, platforms: [])
}

private func upcoming(_ games: [Upcoming.Game]) -> Upcoming {
    Upcoming(today: "2027-03-01", count: games.count, groups: [.init(key: "g", label: "G", games: games)],
             platforms: .init(available: [], selected: [], fromStores: false))
}

private func plan(_ board: Board, _ releases: [Upcoming.Game], at moment: Date = now, in zone: TimeZone = utc) -> [ReleaseReminder] {
    ReleaseReminderPlan.reminders(board: board, releases: ReleaseReminderPlan.releases(shown: upcoming(releases), everywhere: nil),
                                  now: moment, timeZone: zone)
}

struct ReleaseReminderPlanTests {
    @Test func oneReminderAtTenOnTheReleaseDay() throws {
        let reminder = try #require(plan(board(wishlist: [card(1, name: "Hades II")]), [release(1, "2027-03-09")]).first)
        #expect(reminder.title == "Hades II")
        #expect(reminder.body == "Out today. It's on your wishlist.")
        #expect(reminder.igdbId == 1)
        #expect([reminder.fireAt.year, reminder.fireAt.month, reminder.fireAt.day, reminder.fireAt.hour, reminder.fireAt.minute] == [2027, 3, 9, 10, 0])
    }

    @Test func onlyExactDates() {
        let cards = (1...4).map { card($0) }
        let releases = [release(1, "2027-03-31", "month"), release(2, "2027-03-31", "quarter"), release(3, nil, "tba")]
        #expect(plan(board(wishlist: cards), releases).isEmpty)
    }

    @Test func pastDaysAndTodayAfterTenAreSkipped() {
        let library = board(wishlist: [card(1), card(2)])
        let releases = [release(1, "2027-02-28"), release(2, "2027-03-01")]
        #expect(plan(library, releases).isEmpty)
        #expect(plan(library, releases, at: DateParsing.date("2027-03-01T09:59:00Z")!).map(\.igdbId) == [2])
        #expect(plan(library, releases, at: DateParsing.date("2027-03-01T10:00:00Z")!).isEmpty)
    }

    @Test func upToThreeOnADayAreSeparateAndMoreAreOneSummary() throws {
        let cards = (1...4).map { card($0) }
        let releases = (1...4).map { release($0, "2027-03-09") }
        #expect(plan(board(wishlist: Array(cards.prefix(3))), releases).map(\.igdbId) == [1, 2, 3])
        let summary = plan(board(wishlist: cards), releases)
        #expect(summary.count == 1)
        #expect(summary.first?.title == "4 games out today")
        #expect(summary.first?.body == "G1, G2, G3 and 1 more are on your wishlist.")
        #expect(summary.first?.igdbId == nil)
    }

    @Test func keepsTheNearestFifty() {
        let ids = Array(1...60)
        let releases = ids.map { id in release(id, DateParsing.dayString(now.addingTimeInterval(Double(61 - id) * 86400), timeZone: utc)) }
        let planned = plan(board(wishlist: ids.map { card($0) }), releases)
        #expect(planned.count == 50)
        #expect(planned.first?.igdbId == 60)
        #expect(planned.last?.igdbId == 11)
    }

    @Test func hiddenAndMovedGamesHaveNone() {
        let library = board(wishlist: [card(1)], owned: [card(2)], hidden: [card(3)])
        let releases = (1...3).map { release($0, "2027-03-09") }
        #expect(plan(library, releases).map(\.igdbId) == [1])
    }

    @Test func followsTheTimeZone() throws {
        let tokyo = try #require(TimeZone(identifier: "Asia/Tokyo"))
        let la = try #require(TimeZone(identifier: "America/Los_Angeles"))
        let library = board(wishlist: [card(1)])
        let releases = [release(1, "2027-03-09")]
        let moment = try #require(DateParsing.date("2027-03-09T05:00:00Z"))
        #expect(plan(library, releases, at: moment, in: tokyo).isEmpty)
        let reminder = try #require(plan(library, releases, at: moment, in: la).first)
        #expect(reminder.fireAt.timeZone == nil)
        #expect(reminder.fireAt.hour == 10)
    }

    @Test func theShownDateWinsOverOtherPlatforms() {
        let releases = ReleaseReminderPlan.releases(shown: upcoming([release(1, "2027-06-30", "quarter")]),
                                                    everywhere: upcoming([release(1, "2027-03-09"), release(2, "2027-04-01")]))
        #expect(releases[1]?.datePrecision == "quarter")
        #expect(releases[2]?.releaseDate == "2027-04-01")
    }
}

private actor FakeReminderCenter: ReminderCenter {
    let answer: Bool
    private(set) var removedAll = 0

    init(answer: Bool) { self.answer = answer }

    func permission() -> ReminderPermission { .notAsked }
    func requestPermission() -> Bool { answer }
    func replacePending(with reminders: [ReleaseReminder]) {}
    func removeAll() { removedAll += 1 }
}

@MainActor
struct ReleaseReminderSwitchTests {
    private func make(allow: Bool, saved: Bool = false) throws -> (ReleaseReminders, FakeReminderCenter) {
        let defaults = try #require(UserDefaults(suiteName: "reminders-\(UUID().uuidString)"))
        defaults.set(saved, forKey: "releaseReminders")
        let app = AppModel(defaults: defaults)
        let center = FakeReminderCenter(answer: allow)
        return (ReleaseReminders(app: app, library: LibraryStore(app: app), center: center, defaults: defaults), center)
    }

    @Test func aDeniedPermissionLeavesTheSwitchOff() async throws {
        let (reminders, _) = try make(allow: false)
        await reminders.setEnabled(true)
        #expect(!reminders.isOn)
        #expect(reminders.permission == .denied)
    }

    @Test func aSavedSwitchWithoutPermissionShowsOff() async throws {
        let (reminders, _) = try make(allow: true, saved: true)
        await reminders.refreshPermission()
        #expect(reminders.enabled)
        #expect(!reminders.isOn)
    }

    @Test func turningOffRemovesEverything() async throws {
        let (reminders, center) = try make(allow: true)
        await reminders.setEnabled(false)
        #expect(await center.removedAll == 1)
    }
}
