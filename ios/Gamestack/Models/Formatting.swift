import Foundation

enum Format {
    static func hours(_ hours: Double) -> String {
        hours == 0 ? "" : hours < 10 ? String(format: "%.1fh", hours) : "\(Int(hours.rounded()))h"
    }

    /// Stats-style playtime: "4.5 h" / "1,234 h".
    static func playtime(minutes: Int) -> String {
        let hours = Double(minutes) / 60
        return hours < 10 ? String(format: "%.1f h", hours) : "\(Int(hours.rounded()).formatted()) h"
    }

    /// "Steam", "Steam and GOG", "Steam, PlayStation and GOG".
    static func joinList(_ items: [String]) -> String {
        items.count < 2 ? items.joined() : items.dropLast().joined(separator: ", ") + " and " + items[items.count - 1]
    }

    /// "~12 h main · 20 h complete" from IGDB's time to beat, or nil when there is no figure. The main figure is
    /// the main story, else the rushed run; the full time is left out when it adds nothing.
    static func timeToBeat(_ t: TimeToBeat?) -> String? {
        guard let t else { return nil }
        // Non-breaking spaces keep "120 h" from wrapping between the number and the unit.
        func h(_ v: Double) -> String { v < 10 ? String(format: "%g\u{00A0}h", (v * 10).rounded() / 10) : "\(Int(v.rounded()))\u{00A0}h" }
        let main = t.normally ?? t.hastily
        switch (main, t.completely) {
        case let (main?, full?) where abs(full - main) >= 0.5: return "~\(h(main)) main · \(h(full)) complete"
        case let (main?, _): return "~\(h(main)) main"
        case let (nil, full?): return "~\(h(full)) complete"
        default: return nil
        }
    }

    /// "2026-03" -> "Mar".
    static func monthLabel(_ month: String) -> String {
        let parts = month.split(separator: "-")
        guard parts.count == 2, let m = Int(parts[1]), (1...12).contains(m) else { return month }
        return Calendar.current.shortMonthSymbols[m - 1]
    }

    static let storeNames = ["steam": "Steam", "psn": "PlayStation", "gog": "GOG"]

    /// "Updating from Steam and GOG…" for the sync indicator, or nil when nothing is syncing.
    static func syncingMessage(_ syncing: [String]?) -> String? {
        let names = (syncing ?? []).map { storeNames[$0] ?? $0 }
        return names.isEmpty ? nil : "Updating from \(joinList(names))…"
    }
}

enum DateParsing {
    /// Parses the server's ISO strings without formatters (they are slow to build and this runs for every card):
    /// - `2024-03-05`: a calendar day, read in `timeZone` (the local one by default) so it is not shown a day
    ///   early west of UTC;
    /// - `2024-03-05T10:20:30`, with optional fractional seconds: an instant, UTC when no zone is given;
    /// - the same with `Z` or an offset such as `+00:00` / `-0500`.
    static func date(_ text: String?, timeZone: TimeZone = .current) -> Date? {
        guard let text, !text.isEmpty else { return nil }
        let u = Array(text.utf8)
        var i = 0
        func digits(_ count: Int) -> Int? {
            guard i + count <= u.count else { return nil }
            var value = 0
            for k in i..<i + count {
                guard (48...57).contains(u[k]) else { return nil }
                value = value * 10 + Int(u[k] - 48)
            }
            i += count
            return value
        }
        func skip(_ c: Character) -> Bool {
            guard i < u.count, u[i] == c.asciiValue else { return false }
            i += 1
            return true
        }
        guard let year = digits(4), skip("-"), let month = digits(2), skip("-"), let day = digits(2),
              (1...12).contains(month), (1...31).contains(day) else { return nil }
        if i == u.count {
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = timeZone
            return calendar.date(from: DateComponents(year: year, month: month, day: day))
        }
        guard skip("T") || skip(" "), let hour = digits(2), skip(":"), let minute = digits(2),
              hour < 24, minute < 60 else { return nil }
        var second = 0
        var fraction = 0.0
        if skip(":") {
            guard let s = digits(2), s < 61 else { return nil }
            second = s
            if skip(".") || skip(",") {
                var scale = 0.1
                var any = false
                while i < u.count, (48...57).contains(u[i]) {
                    fraction += Double(u[i] - 48) * scale
                    scale /= 10
                    i += 1
                    any = true
                }
                guard any else { return nil }
            }
        }
        var offset = 0 // seconds east of UTC
        if i < u.count {
            if skip("Z") || skip("z") {
                offset = 0
            } else if u[i] == UInt8(ascii: "+") || u[i] == UInt8(ascii: "-") {
                let sign = u[i] == UInt8(ascii: "-") ? -1 : 1
                i += 1
                guard let oh = digits(2) else { return nil }
                _ = skip(":")
                let om = digits(2) ?? 0
                offset = sign * (oh * 3600 + om * 60)
            }
            guard i == u.count else { return nil }
        }
        let days = daysFromCivil(year: year, month: month, day: day)
        let seconds = Double(days * 86400 + hour * 3600 + minute * 60 + second - offset) + fraction
        return Date(timeIntervalSince1970: seconds)
    }

    /// Days since 1970-01-01 of a proleptic Gregorian date.
    private static func daysFromCivil(year: Int, month: Int, day: Int) -> Int {
        let y = month <= 2 ? year - 1 : year
        let era = (y >= 0 ? y : y - 399) / 400
        let yoe = y - era * 400
        let doy = (153 * (month + (month > 2 ? -3 : 9)) + 2) / 5 + day - 1
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146097 + doe - 719468
    }

    /// `yyyy-MM-dd` for a date picked in `timeZone`, the format the server stores finish dates in.
    static func dayString(_ date: Date, timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 1970, c.month ?? 1, c.day ?? 1)
    }
}

/// Why the PlayStation sign-in needs attention, or nil when it is fine (or was never connected).
enum ConnectionNotice {
    static let reauthDays = 7

    static func psn(_ psn: IntegrationStatuses.PSN?, now: Date = .now) -> String? {
        guard let psn else { return nil }
        if psn.needsReconnect == true { return "Your PlayStation sign-in has expired." }
        guard psn.configured, let expires = DateParsing.date(psn.expiresAt) else { return nil }
        let days = Int((expires.timeIntervalSince(now) / 86400).rounded(.up))
        if days > reauthDays { return nil }
        return days <= 0 ? "Your PlayStation sign-in has expired." : "Your PlayStation sign-in expires in \(days) day\(days == 1 ? "" : "s")."
    }

    static func gog(_ gog: IntegrationStatuses.GOG?) -> String? {
        gog?.needsReconnect == true ? "Your GOG sign-in has expired." : nil
    }
}
