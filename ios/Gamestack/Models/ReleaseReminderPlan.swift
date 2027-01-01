import Foundation

struct ReleaseReminder: Equatable, Sendable {
    let id: String
    let fireAt: DateComponents
    let title: String
    let body: String
    var igdbId: Int?
}

enum ReleaseReminderPlan {
    static let hour = 10
    static let limit = 50
    static let maxSinglesPerDay = 3

    static func wishlist(in board: Board) -> [Card] {
        LibraryLogic.entries(in: board, columnId: nil).filter(\.isWishlist).map(\.card)
    }

    static func releases(shown: Upcoming?, everywhere: Upcoming?) -> [Int: Upcoming.Game] {
        let games = [everywhere, shown].flatMap { $0?.groups.flatMap(\.games) ?? [] }
        return Dictionary(games.map { ($0.igdbId, $0) }, uniquingKeysWith: { _, shown in shown })
    }

    static func reminders(board: Board, releases: [Int: Upcoming.Game], now: Date, timeZone: TimeZone = .current) -> [ReleaseReminder] {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        var days: [String: [Card]] = [:]
        for card in wishlist(in: board) {
            guard let release = releases[card.igdbId], release.datePrecision == "day", let day = release.releaseDate else { continue }
            days[day, default: []].append(card)
        }
        let planned = days.keys.sorted().flatMap { day -> [ReleaseReminder] in
            guard let date = DateParsing.date(day, timeZone: timeZone) else { return [] }
            var fireAt = calendar.dateComponents([.year, .month, .day], from: date)
            fireAt.hour = hour
            fireAt.minute = 0
            guard let moment = calendar.date(from: fireAt), moment > now else { return [] }
            fireAt.calendar = Calendar(identifier: .gregorian)
            return reminders(for: days[day] ?? [], on: day, at: fireAt)
        }
        return Array(planned.prefix(limit))
    }

    private static func reminders(for cards: [Card], on day: String, at fireAt: DateComponents) -> [ReleaseReminder] {
        let cards = cards.sorted { $0.game.name.localizedStandardCompare($1.game.name) == .orderedAscending }
        guard cards.count > maxSinglesPerDay else {
            return cards.map {
                ReleaseReminder(id: "release-\($0.igdbId)", fireAt: fireAt, title: $0.game.name,
                                body: "Out today. It's on your wishlist.", igdbId: $0.igdbId)
            }
        }
        let names = cards.prefix(maxSinglesPerDay).map(\.game.name).joined(separator: ", ")
        return [ReleaseReminder(id: "release-day-\(day)", fireAt: fireAt, title: "\(cards.count) games out today",
                                body: "\(names) and \(cards.count - maxSinglesPerDay) more are on your wishlist.")]
    }
}
