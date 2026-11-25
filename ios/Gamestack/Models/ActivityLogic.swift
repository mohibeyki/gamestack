import Foundation

/// Pure helpers for the playtime-activity sections (mirrors frontend/src/activity.tsx).
enum ActivityLogic {
    static let chartWeeks = 26

    struct Week: Hashable, Identifiable, Sendable {
        let start: String
        let minutes: Int
        var id: String { start }
    }

    /// Minutes in the last `n` days of the window (today included).
    static func lastDays(_ byDay: [Activity.Day], _ n: Int) -> Int {
        byDay.suffix(n).reduce(0) { $0 + $1.minutes }
    }

    /// Consecutive 7-day buckets ending today, oldest first; a partial week at the start of the data is left out.
    static func weeklyBuckets(_ byDay: [Activity.Day], weeks: Int = chartWeeks) -> [Week] {
        let count = min(weeks, byDay.count / 7)
        guard count > 0 else { return [] }
        return (1...count).reversed().map { i in
            let week = byDay[(byDay.count - i * 7)..<(byDay.count - (i - 1) * 7)]
            return Week(start: week.first!.date, minutes: week.reduce(0) { $0 + $1.minutes })
        }
    }

    /// "0 h", "4.5 h", "1,234 h".
    static func hours(minutes: Int) -> String { minutes <= 0 ? "0 h" : Format.playtime(minutes: minutes) }

    /// "Week of Nov 3: 4.5 h" from the bucket's first day.
    static func weekLabel(_ week: Week) -> String {
        let day = DateParsing.date(week.start)?.formatted(.dateTime.month(.abbreviated).day()) ?? week.start
        return "Week of \(day): \(hours(minutes: week.minutes))"
    }

    /// The backlog tile's note: "9 games not finished; 3 without an estimate".
    static func backlogNote(_ backlog: Stats.Backlog) -> String {
        let known = "To beat \(backlog.games) game\(backlog.games == 1 ? "" : "s") not finished"
        return backlog.unknown > 0 ? "\(known); \(backlog.unknown) without an estimate" : known
    }

    /// The first and last day of a playtime history for its caption: "2026-11-01 to 2026-11-10 · 1 h to 3 h".
    static func historyCaption(_ points: [GameActivity.Point]) -> String? {
        guard let first = points.first, let last = points.last else { return nil }
        func day(_ p: GameActivity.Point) -> String {
            DateParsing.date(p.date)?.formatted(date: .abbreviated, time: .omitted) ?? String(p.date.prefix(10))
        }
        return "\(day(first)) to \(day(last)) · \(hours(minutes: first.minutes)) to \(hours(minutes: last.minutes))"
    }
}
