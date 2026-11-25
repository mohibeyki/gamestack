import Foundation

// Pure library logic, mirroring frontend/src/library.tsx so the app and web UI agree.

enum SortKey: String, CaseIterable, Identifiable, Sendable {
    case manual, title, played, recent, release, rating, beat
    var id: String { rawValue }
    var label: String {
        switch self {
        case .manual: "My order"
        case .title: "Title A–Z"
        case .played: "Most played"
        case .recent: "Recently played"
        case .release: "Newest release"
        case .rating: "My rating"
        case .beat: "Shortest to beat"
        }
    }
}

enum FilterKey: String, CaseIterable, Identifiable, Sendable {
    case short, unplayed, steam, psn, gog, platinum, rated, dlc
    var id: String { rawValue }
    var label: String {
        switch self {
        case .short: "Short (< \(Int(TimeToBeat.shortHours)) h)"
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
        case .short: card.game.isShort // unknown time to beat is not short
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

/// A card with the status it lives in (the "All" view mixes statuses). Holds the id and name only, not the
/// whole column with all its cards.
struct Entry: Hashable, Identifiable, Sendable {
    let card: Card
    let columnId: Int
    let columnName: String
    var id: Int { card.id }

    init(card: Card, columnId: Int, columnName: String) {
        self.card = card
        self.columnId = columnId
        self.columnName = columnName
    }

    init(card: Card, column: Column) { self.init(card: card, columnId: column.id, columnName: column.name) }
}

extension TimeToBeat {
    /// "Short" games take less than this many hours to beat.
    static let shortHours = 10.0

    /// The one estimate used for sorting, filtering and picking: the main story, else the rushed run, else everything.
    var estimate: Double? { normally ?? hastily ?? completely }
}

extension GameSummary {
    var beatHours: Double? { timeToBeat?.estimate }
    var isShort: Bool { beatHours.map { $0 < TimeToBeat.shortHours } ?? false }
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

struct LibraryCounts: Equatable, Sendable {
    var all = 0
    var byColumn: [Int: Int] = [:]
}

enum LibraryLogic {
    /// Games worth suggesting for "what should I play next": the Playlist, else Owned, without the ones already
    /// done (every trophy or achievement earned). Also says which list they came from.
    static func pickCandidates(in columns: [Column]) -> (cards: [Card], source: String) {
        func named(_ name: String) -> Column? { columns.first { $0.name.trimmingCharacters(in: .whitespaces).lowercased() == name } }
        let playlist = named("playlist")
        let usePlaylist = !(playlist?.cards.isEmpty ?? true)
        let pool = usePlaylist ? playlist!.cards : (named("owned")?.cards ?? [])
        return (pool.filter { !$0.isCompleted }, usePlaylist ? "Playlist" : "Owned games")
    }

    /// A random card from `pool` other than `avoid` (unless it is the only one).
    static func pick(from pool: [Card], avoiding avoid: Int? = nil, using generator: inout some RandomNumberGenerator) -> Card? {
        let others = pool.count > 1 ? pool.filter { $0.id != avoid } : pool
        return others.randomElement(using: &generator)
    }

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

    /// Sorts without re-deriving a key per comparison: keys (parsed dates, summed hours) are computed once per
    /// entry, then a stable sort keeps ties in the user's order.
    static func sort(_ entries: [Entry], by key: SortKey) -> [Entry] {
        switch key {
        case .manual: return entries
        case .title:
            return entries.sorted { $0.card.game.name.localizedStandardCompare($1.card.game.name) == .orderedAscending }
        case .played: return decorated(entries, key: { $0.card.hoursPlayed ?? -1 }) // unknown last
        case .recent: return decorated(entries, key: { $0.card.lastPlayed })
        case .release: return decorated(entries, key: { $0.card.game.releaseDate ?? "" })
        case .rating: return decorated(entries, key: { $0.card.userRating ?? -1 })
        case .beat:
            // Ascending, unknown last, ties by title.
            return entries.sorted { a, b in
                let (x, y) = (a.card.game.beatHours ?? .infinity, b.card.game.beatHours ?? .infinity)
                if x != y { return x < y }
                return a.card.game.name.localizedStandardCompare(b.card.game.name) == .orderedAscending
            }
        }
    }

    /// Descending, stable sort on a key computed once per entry.
    private static func decorated<K: Comparable>(_ entries: [Entry], key: (Entry) -> K) -> [Entry] {
        entries.enumerated()
            .map { (offset: $0.offset, key: key($0.element), entry: $0.element) }
            .sorted { $0.key != $1.key ? $0.key > $1.key : $0.offset < $1.offset }
            .map(\.entry)
    }

    /// Where a moved card lands: the server's answer applied to a local board, so no reload is needed.
    /// `before` is the card it was dropped in front of (nil: end of the status). The other cards keep their
    /// relative order, which is all the board relies on.
    static func relocate(_ board: Board, card: Card, toColumn columnId: Int, before: Int?) -> Board {
        var board = board
        for c in board.columns.indices { board.columns[c].cards.removeAll { $0.id == card.id } }
        guard let target = board.columns.firstIndex(where: { $0.id == columnId }) else { return board }
        let index = before.flatMap { id in board.columns[target].cards.firstIndex { $0.id == id } } ?? board.columns[target].cards.endIndex
        board.columns[target].cards.insert(card, at: index)
        return board
    }

    /// Appends `cards` (the server's copies) to the end of a status in the order given, in one pass over the board.
    static func relocate(_ board: Board, cards: [Card], toColumn columnId: Int) -> Board {
        var board = board
        guard let target = board.columns.firstIndex(where: { $0.id == columnId }) else { return board }
        let ids = Set(cards.map(\.id))
        for c in board.columns.indices { board.columns[c].cards.removeAll { ids.contains($0.id) } }
        board.columns[target].cards.append(contentsOf: cards)
        return board
    }

    /// Counts per column after search and filters, plus the total for "All", so the tabs show where a match lives.
    static func counts(in board: Board, search: String, filters: Set<FilterKey>) -> LibraryCounts {
        var byColumn: [Int: Int] = [:]
        for column in board.columns {
            let entries = column.cards.map { Entry(card: $0, column: column) }
            byColumn[column.id] = filter(entries, search: search, filters: filters).count
        }
        return LibraryCounts(all: byColumn.values.reduce(0, +), byColumn: byColumn)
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
