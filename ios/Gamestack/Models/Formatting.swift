import Foundation

enum Format {
    static func hours(_ hours: Double) -> String {
        hours == 0 ? "" : hours < 10 ? String(format: "%.1fh", hours) : "\(Int(hours.rounded()))h"
    }

    static func playtime(minutes: Int) -> String {
        let hours = Double(minutes) / 60
        return hours < 10 ? String(format: "%.1f h", hours) : "\(Int(hours.rounded()).formatted()) h"
    }

    static func joinList(_ items: [String]) -> String {
        items.count < 2 ? items.joined() : items.dropLast().joined(separator: ", ") + " and " + items[items.count - 1]
    }

    static func timeToBeat(_ t: TimeToBeat?) -> String? {
        guard let t else { return nil }
        func h(_ v: Double) -> String { v < 10 ? String(format: "%g\u{00A0}h", (v * 10).rounded() / 10) : "\(Int(v.rounded()))\u{00A0}h" }
        let main = t.normally ?? t.hastily
        switch (main, t.completely) {
        case let (main?, full?) where abs(full - main) >= 0.5: return "~\(h(main)) main · \(h(full)) complete"
        case let (main?, _): return "~\(h(main)) main"
        case let (nil, full?): return "~\(h(full)) complete"
        default: return nil
        }
    }

    static func monthLabel(_ month: String) -> String {
        let parts = month.split(separator: "-")
        guard parts.count == 2, let m = Int(parts[1]), (1...12).contains(m) else { return month }
        return Calendar.current.shortMonthSymbols[m - 1]
    }

    static let storeNames = ["steam": "Steam", "psn": "PlayStation", "gog": "GOG", "nintendo": "Nintendo", "xbox": "Xbox"]

    static func syncingMessage(_ syncing: [String]?) -> String? {
        let names = (syncing ?? []).map { storeNames[$0] ?? $0 }
        return names.isEmpty ? nil : "Updating from \(joinList(names))…"
    }
}

enum PriceText {
    static func cents(_ text: String) -> Int? {
        var digits = text.trimmingCharacters(in: .whitespaces)
        if digits.wholeMatch(of: /\d{1,3}(,\d{3})+(\.\d*)?/) != nil {
            digits.removeAll { $0 == "," }
        } else {
            digits = digits.replacingOccurrences(of: ",", with: ".")
        }
        guard digits.wholeMatch(of: /\d*\.?\d*/) != nil, let number = Decimal(string: digits, locale: Locale(identifier: "en_US_POSIX")),
              number > 0, number <= 1_000_000 else { return nil }
        return NSDecimalNumber(decimal: number * 100).rounding(accordingToBehavior: nil).intValue
    }

    static func field(_ cents: Int?) -> String {
        cents.map { String(format: "%d.%02d", $0 / 100, $0 % 100) } ?? ""
    }

    static func discount(_ percent: Int) -> String { "-\(percent)%" }

    static func shortDay(_ iso: String?, timeZone: TimeZone = .current) -> String? {
        DateParsing.date(iso).map { date in
            var style = Date.FormatStyle.dateTime.month(.abbreviated).day().locale(Locale(identifier: "en_US"))
            style.timeZone = timeZone
            return date.formatted(style)
        }
    }

    static func summary(_ price: SteamPrice, timeZone: TimeZone = .current) -> String {
        [price.final, price.original.map { "was \($0)" }, shortDay(price.endsAt, timeZone: timeZone).map { "ends \($0)" }]
            .compactMap { $0 }.joined(separator: ", ")
    }
}

enum DateParsing {
    private static let withFraction = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
    private static let plain = Date.ISO8601FormatStyle()

    static func date(_ text: String?, timeZone: TimeZone = .current) -> Date? {
        guard var text, !text.isEmpty else { return nil }
        if text.count == 10 { return try? Date.ISO8601FormatStyle(timeZone: timeZone).year().month().day().parse(text) }
        text = text.replacingOccurrences(of: " ", with: "T")
        if text.count >= 19, !text.dropFirst(19).contains(where: { "Z+-".contains($0) }) { text += "Z" }
        return (try? withFraction.parse(text)) ?? (try? plain.parse(text))
    }

    static func dayString(_ date: Date, timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 1970, c.month ?? 1, c.day ?? 1)
    }
}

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
