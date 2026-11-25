import Foundation

// Pure library logic, mirroring frontend/src/library.tsx so the app and web UI agree.

enum SortKey: String, CaseIterable, Identifiable, Sendable {
    case manual, title, played, recent, release, rating
    var id: String { rawValue }
    var label: String {
        switch self {
        case .manual: "My order"
        case .title: "Title A–Z"
        case .played: "Most played"
        case .recent: "Recently played"
        case .release: "Newest release"
        case .rating: "My rating"
        }
    }
}

enum FilterKey: String, CaseIterable, Identifiable, Sendable {
    case unplayed, steam, psn, gog, platinum, rated, dlc
    var id: String { rawValue }
    var label: String {
        switch self {
        case .unplayed: "Unplayed"
        case .steam: "Steam"
        case .psn: "PlayStation"
        case .gog: "GOG"
        case .platinum: "Platinum / 100%"
        case .rated: "Rated"
        case .dlc: "Has DLC"
        }
    }

    func matches(_ card: Card) -> Bool {
        switch self {
        case .unplayed: card.hoursPlayed == 0 // unknown playtime is not unplayed
        case .steam: card.hasStore("Steam")
        case .psn: card.hasStore("PlayStation")
        case .gog: card.hasStore("GOG")
        case .platinum: card.isCompleted
        case .rated: card.userRating != nil
        case .dlc: !card.dlc.isEmpty
        }
    }
}

/// A card with the column it lives in (the "All" view mixes columns).
struct Entry: Hashable, Identifiable, Sendable {
    let card: Card
    let column: Column
    var id: Int { card.id }
}

extension Card {
    func hasStore(_ platform: String) -> Bool { stores.contains { $0.platform == platform } }

    var psnStores: [StoreSource] { stores.filter { $0.platform == "PlayStation" } }

    /// Every trophy or achievement earned, as the server computes it per store.
    var isCompleted: Bool { stores.contains { $0.perfect == true } }
    var hasPlatinum: Bool { psnStores.contains { $0.platinum == true } }
    var hasPSPlus: Bool { psnStores.contains { $0.psPlus == true } }

    var trophyProgress: Int? { stores.compactMap(\.trophyProgress).max() }

    /// Hours across stores, or nil when no store reports playtime (GOG never does; a trophy-only
    /// PlayStation title may not). That is unknown, not "unplayed".
    var hoursPlayed: Double? {
        let known = stores.compactMap(\.playtimeForever)
        return known.isEmpty ? nil : Double(known.reduce(0, +)) / 60
    }

    var lastPlayed: Date {
        stores.compactMap { DateParsing.date($0.lastPlayedAt) }.max() ?? .distantPast
    }

    /// The IGDB cover when there is one, else a store's artwork.
    var coverURL: URL? {
        ServerURL.image(game.coverUrl) ?? stores.lazy.compactMap { ServerURL.image($0.imageUrl, large: false) }.first
    }

    var storeLabel: String {
        let names = ["Steam", "PlayStation", "GOG"].filter(hasStore)
        if names.count > 1 { return names.map { $0 == "PlayStation" ? "PS" : $0 }.joined(separator: " + ") }
        return names.first ?? (stores.isEmpty ? "Library" : "Store")
    }
}

enum LibraryLogic {
    static func entries(in board: Board, columnId: Int?) -> [Entry] {
        board.columns
            .filter { columnId == nil || $0.id == columnId }
            .flatMap { column in column.cards.map { Entry(card: $0, column: column) } }
    }

    /// Search by title, then the active filters (all must match).
    static func filter(_ entries: [Entry], search: String, filters: Set<FilterKey>) -> [Entry] {
        let needle = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return entries.filter { entry in
            (needle.isEmpty || entry.card.game.name.localizedCaseInsensitiveContains(needle))
                && filters.allSatisfy { $0.matches(entry.card) }
        }
    }

    static func sort(_ entries: [Entry], by key: SortKey) -> [Entry] {
        switch key {
        case .manual: entries
        case .title: entries.sorted { $0.card.game.name.localizedStandardCompare($1.card.game.name) == .orderedAscending }
        case .played: entries.stableSorted { ($0.card.hoursPlayed ?? -1) > ($1.card.hoursPlayed ?? -1) } // unknown last
        case .recent: entries.stableSorted { $0.card.lastPlayed > $1.card.lastPlayed }
        case .release: entries.stableSorted { ($0.card.game.releaseDate ?? "") > ($1.card.game.releaseDate ?? "") }
        case .rating: entries.stableSorted { ($0.card.userRating ?? -1) > ($1.card.userRating ?? -1) }
        }
    }

    /// Counts per column after search and filters, plus the total for "All", so the tabs show where a match lives.
    static func counts(in board: Board, search: String, filters: Set<FilterKey>) -> (all: Int, byColumn: [Int: Int]) {
        var byColumn: [Int: Int] = [:]
        for column in board.columns {
            let entries = column.cards.map { Entry(card: $0, column: column) }
            byColumn[column.id] = filter(entries, search: search, filters: filters).count
        }
        return (byColumn.values.reduce(0, +), byColumn)
    }
}

extension Array {
    /// `sorted` is not guaranteed stable; ties must keep the user's order.
    func stableSorted(by areInIncreasingOrder: (Element, Element) -> Bool) -> [Element] {
        enumerated()
            .sorted { lhs, rhs in
                if areInIncreasingOrder(lhs.element, rhs.element) { return true }
                if areInIncreasingOrder(rhs.element, lhs.element) { return false }
                return lhs.offset < rhs.offset
            }
            .map(\.element)
    }
}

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

    static let storeNames = ["steam": "Steam", "psn": "PlayStation", "gog": "GOG"]

    /// "Updating from Steam and GOG…" for the sync indicator, or nil when nothing is syncing.
    static func syncingMessage(_ syncing: [String]?) -> String? {
        let names = (syncing ?? []).map { storeNames[$0] ?? $0 }
        return names.isEmpty ? nil : "Updating from \(joinList(names))…"
    }
}

enum DateParsing {
    /// Parses the server's ISO strings: `2024-03-05`, `2024-03-05T10:20:30`, with or without fractions or zone.
    static func date(_ text: String?) -> Date? {
        guard let text, !text.isEmpty else { return nil }
        let withZone = ISO8601DateFormatter()
        withZone.formatOptions = [.withInternetDateTime]
        let withFraction = ISO8601DateFormatter()
        withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = withZone.date(from: text) ?? withFraction.date(from: text) { return d }
        let naive = DateFormatter()
        naive.locale = Locale(identifier: "en_US_POSIX")
        naive.timeZone = TimeZone(identifier: "UTC")
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd"] {
            naive.dateFormat = format
            if let d = naive.date(from: text) { return d }
        }
        return nil
    }

    static func dayString(_ date: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: date)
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
