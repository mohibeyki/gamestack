import Foundation

enum SortKey: String, CaseIterable, Identifiable, Sendable {
    case recent, manual, title, played, release, rating, beat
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
    case short, unplayed, steam, psn, gog, nintendo, xbox, platinum, rated, dlc
    var id: String { rawValue }
    var label: String {
        switch self {
        case .short: "Short (< \(Int(TimeToBeat.shortHours)) h)"
        case .unplayed: "Unplayed"
        case .steam: "Steam"
        case .psn: "PlayStation"
        case .gog: "GOG"
        case .nintendo: "Nintendo"
        case .xbox: "Xbox"
        case .platinum: "Platinum / 100%"
        case .rated: "Rated"
        case .dlc: "Has DLC"
        }
    }

    func matches(_ card: Card) -> Bool {
        switch self {
        case .short: card.game.isShort
        case .unplayed: card.hoursPlayed == 0
        case .steam: card.hasStore("Steam")
        case .psn: card.hasStore("PlayStation")
        case .gog: card.hasStore("GOG")
        case .nintendo: card.hasStore("Nintendo")
        case .xbox: card.hasStore("Xbox")
        case .platinum: card.isCompleted
        case .rated: card.userRating != nil
        case .dlc: !card.dlc.isEmpty
        }
    }
}

struct Entry: Hashable, Identifiable, Sendable {
    let card: Card
    let columnId: Int
    let columnName: String
    var id: Int { card.id }
    var isWishlist: Bool { columnName.lowercased() == "wishlist" }

    init(card: Card, columnId: Int, columnName: String) {
        self.card = card
        self.columnId = columnId
        self.columnName = columnName
    }

    init(card: Card, column: Column) { self.init(card: card, columnId: column.id, columnName: column.name) }
}

extension TimeToBeat {
    static let shortHours = 10.0

    var estimate: Double? { normally ?? hastily ?? completely }
}

extension GameSummary {
    var beatHours: Double? { timeToBeat?.estimate }
    var isShort: Bool { beatHours.map { $0 < TimeToBeat.shortHours } ?? false }
}

extension Card {
    func hasStore(_ platform: String) -> Bool { stores.contains { $0.platform == platform } }

    var psnStores: [StoreSource] { stores.filter { $0.platform == "PlayStation" } }

    var isCompleted: Bool { stores.contains { $0.perfect == true } || noAchievements == true }
    var hasPlatinum: Bool { psnStores.contains { $0.platinum == true } }
    var showsCompletionMark: Bool { platinum ?? (hasPlatinum || isCompleted) }
    var hasPSPlus: Bool { psnStores.contains { $0.psPlus == true } }

    var trophyProgress: Int? { stores.compactMap(\.trophyProgress).max() }

    var hoursPlayed: Double? {
        let known = stores.compactMap(\.playtimeForever)
        return known.isEmpty ? nil : Double(known.reduce(0, +)) / 60
    }

    var lastPlayed: Date {
        stores.compactMap { DateParsing.date($0.lastPlayedAt) }.max() ?? .distantPast
    }

    var coverURL: URL? {
        ServerURL.image(game.coverUrl) ?? stores.lazy.compactMap { ServerURL.image($0.imageUrl, large: false) }.first
    }

    var distinctStores: [String] { ["Steam", "PlayStation", "Xbox", "GOG", "Nintendo"].filter(hasStore) }

    var storeLabel: String {
        let names = distinctStores
        if names.count > 1 { return names.map { $0 == "PlayStation" ? "PS" : $0 }.joined(separator: " + ") }
        return names.first ?? (stores.isEmpty ? "Library" : "Store")
    }
}

struct LibraryCounts: Equatable, Sendable {
    var all = 0
    var byColumn: [Int: Int] = [:]
    var hidden = 0
}

struct HomeEntry: Hashable, Identifiable, Sendable {
    let entry: Entry
    let pinned: Bool
    var id: Int { entry.id }
}

enum HomeLogic {
    static let nowPlayingDays = 14

    static func isPlayingStatus(_ name: String) -> Bool {
        name.trimmingCharacters(in: .whitespaces).wholeMatch(of: /(?i)(now |currently )?playing/) != nil
    }

    static func nowPlaying(_ entries: [Entry], now: Date = .now) -> [HomeEntry] {
        let since = now.addingTimeInterval(-Double(nowPlayingDays) * 86400)
        let rows = entries.compactMap { entry -> (home: HomeEntry, recent: Bool)? in
            let played = entry.card.lastPlayed
            let pinned = isPlayingStatus(entry.columnName)
            let recent = played >= since && played != .distantPast && !entry.isWishlist
            return pinned || recent ? (HomeEntry(entry: entry, pinned: pinned), recent) : nil
        }
        return rows.sorted { a, b in
            if a.recent != b.recent { return a.recent }
            let (x, y) = (a.home.entry.card, b.home.entry.card)
            return x.lastPlayed != y.lastPlayed ? x.lastPlayed > y.lastPlayed : x.id > y.id
        }.map(\.home)
    }

    static func splitEndless(_ rows: [HomeEntry]) -> (main: [HomeEntry], endless: [HomeEntry]) {
        (rows.filter { $0.entry.card.target != "endless" }, rows.filter { $0.entry.card.target == "endless" })
    }
}

enum LibraryLogic {
    static func pickCandidates(in columns: [Column]) -> (cards: [Card], source: String) {
        func named(_ name: String) -> Column? { columns.first { $0.name.trimmingCharacters(in: .whitespaces).lowercased() == name } }
        let playlist = named("playlist")
        let usePlaylist = !(playlist?.cards.isEmpty ?? true)
        let pool = usePlaylist ? playlist!.cards : (named("owned")?.cards ?? [])
        return (pool.filter { !$0.isCompleted && $0.target != "endless" }, usePlaylist ? "Playlist" : "Owned games")
    }

    static func pick(from pool: [Card], avoiding avoid: Int? = nil, using generator: inout some RandomNumberGenerator) -> Card? {
        let others = pool.count > 1 ? pool.filter { $0.id != avoid } : pool
        return others.randomElement(using: &generator)
    }

    static func entries(in board: Board, columnId: Int?) -> [Entry] {
        board.columns
            .filter { columnId == nil || $0.id == columnId }
            .flatMap { column in column.cards.map { Entry(card: $0, column: column) } }
    }

    static func hiddenEntries(in board: Board) -> [Entry] {
        (board.hidden ?? []).compactMap { hidden in
            board.columns.first { $0.id == hidden.columnId }.map { column in
                var card = hidden.card
                card.hidden = true
                return Entry(card: card, column: column)
            }
        }
    }

    static func filter(_ entries: [Entry], search: String, filters: Set<FilterKey>) -> [Entry] {
        let needle = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return entries.filter { entry in
            (needle.isEmpty || entry.card.game.name.localizedCaseInsensitiveContains(needle))
                && filters.allSatisfy { $0.matches(entry.card) }
        }
    }

    static func sort(_ entries: [Entry], by key: SortKey) -> [Entry] {
        switch key {
        case .manual: return entries
        case .title:
            return entries.sorted { $0.card.game.name.localizedStandardCompare($1.card.game.name) == .orderedAscending }
        case .played: return decorated(entries, key: { $0.card.hoursPlayed ?? -1 })
        case .recent:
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
            return entries.sorted { a, b in
                let (x, y) = (a.card.game.beatHours ?? .infinity, b.card.game.beatHours ?? .infinity)
                if x != y { return x < y }
                return a.card.game.name.localizedStandardCompare(b.card.game.name) == .orderedAscending
            }
        }
    }

    private static func decorated<K: Comparable>(_ entries: [Entry], key: (Entry) -> K) -> [Entry] {
        entries.enumerated()
            .map { (offset: $0.offset, key: key($0.element), entry: $0.element) }
            .sorted { $0.key != $1.key ? $0.key > $1.key : $0.offset < $1.offset }
            .map(\.entry)
    }

    static func relocate(_ board: Board, card: Card, toColumn columnId: Int, before: Int?) -> Board {
        var board = board
        for c in board.columns.indices { board.columns[c].cards.removeAll { $0.id == card.id } }
        guard let target = board.columns.firstIndex(where: { $0.id == columnId }) else { return board }
        let index = before.flatMap { id in board.columns[target].cards.firstIndex { $0.id == id } } ?? board.columns[target].cards.endIndex
        board.columns[target].cards.insert(card, at: index)
        return board
    }

    static func counts(in board: Board, search: String, filters: Set<FilterKey>) -> LibraryCounts {
        var byColumn: [Int: Int] = [:]
        for column in board.columns {
            let entries = column.cards.map { Entry(card: $0, column: column) }
            byColumn[column.id] = filter(entries, search: search, filters: filters).count
        }
        return LibraryCounts(all: byColumn.values.reduce(0, +), byColumn: byColumn,
                             hidden: filter(hiddenEntries(in: board), search: search, filters: filters).count)
    }
}
