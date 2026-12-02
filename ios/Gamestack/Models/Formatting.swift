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

    static let storeNames = ["steam": "Steam", "psn": "PlayStation", "gog": "GOG", "nintendo": "Nintendo", "xbox": "Xbox"]

    /// "Updating from Steam and GOG…" for the sync indicator, or nil when nothing is syncing.
    static func syncingMessage(_ syncing: [String]?) -> String? {
        let names = (syncing ?? []).map { storeNames[$0] ?? $0 }
        return names.isEmpty ? nil : "Updating from \(joinList(names))…"
    }
}

enum DateParsing {
    private static let withFraction = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
    private static let plain = Date.ISO8601FormatStyle()

    /// Parses the server's ISO strings:
    /// - `2024-03-05`: a calendar day, read in `timeZone` (the local one by default) so it is not shown a day
    ///   early west of UTC;
    /// - `2024-03-05T10:20:30` (or with a space), with optional fractional seconds: an instant, UTC when no
    ///   zone is given;
    /// - the same with `Z` or an offset such as `+00:00`.
    static func date(_ text: String?, timeZone: TimeZone = .current) -> Date? {
        guard var text, !text.isEmpty else { return nil }
        if text.count == 10 { return try? Date.ISO8601FormatStyle(timeZone: timeZone).year().month().day().parse(text) }
        text = text.replacingOccurrences(of: " ", with: "T")
        if text.count >= 19, !text.dropFirst(19).contains(where: { "Z+-".contains($0) }) { text += "Z" }
        return (try? withFraction.parse(text)) ?? (try? plain.parse(text))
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

    static func nintendo(_ nintendo: IntegrationStatuses.Nintendo?) -> String? {
        nintendo?.needsReconnect == true ? "Your Nintendo sign-in has expired." : nil
    }

    static func gog(_ gog: IntegrationStatuses.GOG?) -> String? {
        gog?.needsReconnect == true ? "Your GOG sign-in has expired." : nil
    }

    static func xbox(_ xbox: IntegrationStatuses.Xbox?) -> String? {
        xbox?.needsReconnect == true ? "Your Xbox sign-in has expired." : nil
    }
}
