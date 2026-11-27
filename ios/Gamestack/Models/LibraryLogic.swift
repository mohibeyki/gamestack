import Foundation

// Pure library logic, mirroring frontend/src/library.tsx so the app and web UI agree.

enum SortKey: String, CaseIterable, Identifiable, Sendable {
    case recent, manual, title, played, release, rating, beat
    /// What a window sorts by until the owner picks something else.
    static let standard = SortKey.recent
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
    /// The cover's trophy mark: the server's `platinum`, or what the store rows say on an older server.
    var showsCompletionMark: Bool { platinum ?? (hasPlatinum || isCompleted) }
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
        case .recent:
            // Played games newest first (ties by title), then the unplayed ones in the order they came in.
            let never = Date.distantPast
            return entries.enumerated()
                .map { (offset: $0.offset, date: $0.element.card.lastPlayed, entry: $0.element) }
                .sorted { a, b in
                    if a.date == never || b.date == never { return a.date != never || (b.date == never && a.offset < b.offset) }
                    if a.date != b.date { return a.date > b.date }
                    let order = a.entry.card.game.name.localizedStandardCompare(b.entry.card.game.name)
                    return order != .orderedSame ? order == .orderedAscending : a.offset < b.offset
                }
                .map(\.entry)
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
