import Foundation

// Codable models matching the backend's JSON (backend/app/main.py). Decoded with `.convertFromSnakeCase`.

struct AuthProviders: Codable, Sendable {
    let auth: String
    var providers: [String]
    var signup: String?

    var needsSignIn: Bool { auth == "accounts" }
}

struct LinkedProvider: Codable, Hashable, Sendable {
    let id: String
    let name: String
    var avatarUrl: String?
    var linkedAt: String?
}

/// A store connection that is not a sign-in method (`user.connections` of `/api/auth/me`).
struct StoreConnection: Codable, Hashable, Sendable {
    var onlineId: String?
    var username: String?
    var nickname: String?
    var gamertag: String?
    var avatarUrl: String?
    var linkedAt: String?
    var expiresAt: String?
    var needsReconnect: Bool?

    var accountName: String? { onlineId ?? username ?? nickname ?? gamertag }
}

struct AuthUser: Codable, Hashable, Identifiable, Sendable {
    struct Connections: Codable, Hashable, Sendable {
        var psn: StoreConnection?
        var gog: StoreConnection?
        var nintendo: StoreConnection?
        var xbox: StoreConnection?
    }
    let id: Int
    let displayName: String
    var avatarUrl: String?
    var isAdmin: Bool
    var providers: [String: LinkedProvider?]
    var connections: Connections?

    var linkedProviders: [(name: String, account: LinkedProvider)] {
        providers.compactMap { name, account in account.map { (name, $0) } }.sorted { $0.name < $1.name }
    }
}

struct AuthMe: Codable, Sendable {
    let auth: String
    var user: AuthUser?
}

struct NativeSession: Codable, Sendable { let token: String }

/// IGDB time to beat in hours (docs/API.md); each figure can be missing.
struct TimeToBeat: Codable, Hashable, Sendable {
    var hastily: Double?
    var normally: Double?
    var completely: Double?
    var count: Int?
}

struct GameSummary: Codable, Hashable, Identifiable, Sendable {
    let igdbId: Int
    let name: String
    var slug: String?
    var coverUrl: String?
    var aggregatedRating: Double?
    var releaseDate: String?
    /// Absent on older servers, null when IGDB has no figure.
    var timeToBeat: TimeToBeat?
    var id: Int { igdbId }
}

/// One store's entry for a game. Every store shares the same keys; extras are optional.
struct StoreSource: Codable, Hashable, Identifiable, Sendable {
    let platform: String
    let appId: String
    var title: String?
    var playtimeForever: Int?
    var lastPlayedAt: String?
    var platforms: [String]?
    var imageUrl: String?
    var trophyProgress: Int?
    var platinum: Bool?
    var psPlus: Bool?
    var owned: Bool?
    var lastTrophyAt: String?
    var achievementsEarned: Int?
    var achievementsTotal: Int?
    var perfect: Bool?

    var id: String { "\(platform):\(appId)" }
}

struct Card: Codable, Hashable, Identifiable, Sendable {
    let id: Int
    let igdbId: Int
    var position: Int
    var notes: String
    var userRating: Int?
    var finishDate: String?
    /// "beat", "complete", "endless" or nil (no target).
    var target: String?
    var game: GameSummary
    var stores: [StoreSource]
    /// Any of the game's achievement lists is platinum, complete or mastered (server-computed); nil on an older server.
    var platinum: Bool?
    /// A store said the game has no achievements and none has a list: it counts as platinumed.
    var noAchievements: Bool?
    var hidden: Bool?
    /// 1-based place in the Up Next queue, nil when not pinned.
    var upNextPosition: Int?
    /// The best achievement list's percent, nil without any.
    var achievementPercent: Int?
    var dlc: [GameSummary]
}

/// A hidden card keeps its status (`columnId`) but is in no column's list.
struct HiddenCard: Codable, Hashable, Identifiable, Sendable {
    let card: Card
    let columnId: Int
    var id: Int { card.id }

    private enum Key: String, CodingKey { case columnId }

    init(card: Card, columnId: Int) {
        self.card = card
        self.columnId = columnId
    }

    init(from decoder: Decoder) throws {
        card = try Card(from: decoder)
        columnId = try decoder.container(keyedBy: Key.self).decode(Int.self, forKey: .columnId)
    }

    func encode(to encoder: Encoder) throws {
        try card.encode(to: encoder)
        var container = encoder.container(keyedBy: Key.self)
        try container.encode(columnId, forKey: .columnId)
    }
}

struct Column: Codable, Hashable, Identifiable, Sendable {
    let id: Int
    var name: String
    var position: Int
    var cards: [Card]
}

struct Board: Codable, Sendable {
    var columns: [Column]
    var hidden: [HiddenCard]?
    /// Stores (steam, psn, gog, nintendo, xbox) with a sync queued or running right now.
    var syncing: [String]?
}

// MARK: Game detail

struct CardDetail: Codable, Hashable, Sendable {
    let id: Int
    var notes: String
    var userRating: Int?
    var finishDate: String?
    var target: String?
    var columnId: Int?
    var hidden: Bool?
}

/// The few IGDB fields the detail screen shows; everything else in `igdb_data` is ignored.
struct IGDBData: Codable, Hashable, Sendable {
    struct Named: Codable, Hashable, Sendable { var name: String? }
    struct Company: Codable, Hashable, Sendable {
        var developer: Bool?
        var publisher: Bool?
        var company: Named?
    }
    var summary: String?
    var genres: [Named]?
    var platforms: [Named]?
    var involvedCompanies: [Company]?

    var genreNames: [String] { (genres ?? []).compactMap(\.name) }
    var developerNames: [String] {
        (involvedCompanies ?? []).filter { $0.developer == true }.compactMap { $0.company?.name }
    }
}

struct GameDetail: Codable, Sendable {
    var game: GameSummary
    var igdbData: IGDBData?
    var card: CardDetail?
    var stores: [StoreSource]
    var dlc: [GameSummary]
}

/// `PATCH /cards/{id}/move`. `card` (the moved card in board shape) is absent on older servers.
struct MoveResult: Codable, Sendable {
    var cardId: Int?
    var columnId: Int?
    var position: Int?
    var card: Card?
}

struct CardUpdateResult: Codable, Sendable {
    let id: Int
    var notes: String
    var userRating: Int?
    var finishDate: String?
}

// MARK: IGDB search / add

struct IGDBSearchResult: Codable, Hashable, Identifiable, Sendable {
    let igdbId: Int
    let name: String
    var slug: String?
    var coverUrl: String?
    var aggregatedRating: Double?
    var releaseDate: String?
    var id: Int { igdbId }
}

struct IGDBSearchResponse: Codable, Sendable { let results: [IGDBSearchResult] }

struct AddGameResponse: Codable, Sendable {
    struct Column: Codable, Sendable {
        let id: Int
        let name: String
    }
    var game: GameSummary
    var cardId: Int?
    var column: Column?
    var isDlc: Bool
}

// MARK: Stats

struct Stats: Codable, Sendable {
    struct ColumnCount: Codable, Hashable, Identifiable, Sendable { let id: Int; let name: String; let count: Int }
    struct Playtime: Codable, Sendable {
        let totalMinutes: Int
        let steamMinutes: Int
        let playstationMinutes: Int
        var nintendoMinutes: Int?
        var xboxMinutes: Int?
        let playedGames: Int
    }
    struct StoreCounts: Codable, Sendable { let steam: Int; let playstation: Int; let gog: Int; var nintendo: Int?; var xbox: Int? }
    struct Star: Codable, Hashable, Identifiable, Sendable { let stars: Int; let count: Int; var id: Int { stars } }
    struct Ratings: Codable, Sendable {
        let average: Double?
        let rated: Int
        let unrated: Int
        let distribution: [Star]
    }
    struct Year: Codable, Hashable, Identifiable, Sendable { let year: Int; let count: Int; var id: Int { year } }
    struct Top: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let name: String
        var coverUrl: String?
        let minutes: Int
        var id: Int { igdbId }
    }
    let gameCount: Int
    let columnCounts: [ColumnCount]
    let playtime: Playtime
    let storeCounts: StoreCounts
    let finishedCount: Int
    let perfectCount: Int
    let ratings: Ratings
    let finishedByYear: [Year]
    let topPlayed: [Top]
    var achievements: AchievementStats?
    /// Absent on servers without time to beat.
    var backlog: Backlog?

    /// Games and minutes per store as the web lists them: Steam, PlayStation and GOG always, Nintendo and Xbox once they have any.
    var storeGames: [(name: String, count: Int)] {
        [("Steam", storeCounts.steam), ("PlayStation", storeCounts.playstation), ("GOG", storeCounts.gog),
         ("Nintendo", storeCounts.nintendo ?? 0), ("Xbox", storeCounts.xbox ?? 0)].filter { $0.1 > 0 || ["Steam", "PlayStation", "GOG"].contains($0.0) }.map { (name: $0.0, count: $0.1) }
    }

    var storeMinutes: [(name: String, minutes: Int)] {
        [("Steam", playtime.steamMinutes), ("PlayStation", playtime.playstationMinutes),
         ("Nintendo", playtime.nintendoMinutes ?? 0), ("Xbox", playtime.xboxMinutes ?? 0)].filter { $0.1 > 0 || ["Steam", "PlayStation"].contains($0.0) }.map { (name: $0.0, minutes: $0.1) }
    }

    /// Estimated hours to beat everything not yet finished (docs/API.md).
    struct Backlog: Codable, Hashable, Sendable {
        let hours: Double
        let games: Int
        let unknown: Int
    }
}

// MARK: Integrations and sync

struct IntegrationStatuses: Codable, Sendable {
    struct ServiceStatus: Codable, Sendable { let configured: Bool; var message: String? }
    struct Service: Codable, Sendable { let igdb: ServiceStatus; let steam: ServiceStatus; var xbox: ServiceStatus? }
    struct Steam: Codable, Sendable {
        let configured: Bool
        var steamIdHint: String?
        var linked: Bool?
        /// Absent on older servers, where the wishlist is not imported at all.
        var importWishlist: Bool?
    }
    struct PSN: Codable, Sendable {
        let configured: Bool
        var onlineId: String?
        var expiresAt: String?
        var needsReconnect: Bool?
    }
    struct GOG: Codable, Sendable {
        let configured: Bool
        var username: String?
        var needsReconnect: Bool?
        var loginUrl: String?
    }
    struct Nintendo: Codable, Sendable {
        let configured: Bool
        var nickname: String?
        var needsReconnect: Bool?
    }
    struct Xbox: Codable, Sendable {
        let configured: Bool
        var gamertag: String?
        var needsReconnect: Bool?
    }
    var service: Service?
    var steam: Steam
    let psn: PSN
    var gog: GOG?
    var nintendo: Nintendo?
    var xbox: Xbox?
}

/// A JSON value, for the free-form `summary` of a sync run.
enum JSONValue: Codable, Hashable, Sendable {
    case number(Double)
    case string(String)
    case bool(Bool)
    case array([JSONValue])
    case object([String: JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .bool(v) }
        else if let v = try? c.decode(Double.self) { self = .number(v) }
        else if let v = try? c.decode(String.self) { self = .string(v) }
        else if let v = try? c.decode([JSONValue].self) { self = .array(v) }
        else if let v = try? c.decode([String: JSONValue].self) { self = .object(v) }
        else { throw DecodingError.dataCorruptedError(in: c, debugDescription: "Unsupported JSON value") }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .number(let v): try c.encode(v)
        case .string(let v): try c.encode(v)
        case .bool(let v): try c.encode(v)
        case .array(let v): try c.encode(v)
        case .object(let v): try c.encode(v)
        case .null: try c.encodeNil()
        }
    }
}

struct SyncRun: Codable, Hashable, Identifiable, Sendable {
    let id: Int
    let platform: String
    let status: String
    var startedAt: String?
    var finishedAt: String?
    var summary: [String: JSONValue]
    var errorMessage: String?
    var progress: Progress?

    struct Progress: Codable, Hashable, Sendable {
        var stage: String?
        var done: Int?
        var total: Int?
    }

    var isActive: Bool { status == "queued" || status == "running" }

    /// Numeric counters from the summary, in key order (for display, e.g. "matched 12").
    var counters: [(key: String, value: Int)] {
        summary.compactMap { key, value in
            // The wishlist figures have a line of their own (`wishlistLine`).
            if case .number(let n) = value, !key.hasPrefix("wishlist_") { return (key, Int(n)) }
            return nil
        }.sorted { $0.key < $1.key }
    }

    private func number(_ key: String) -> Int? {
        if case .number(let n)? = summary[key] { return Int(n) } else { return nil }
    }

    /// "12 wishlisted on Steam, 7 added · 2 not matched to IGDB", present only when the wishlist step finished.
    var wishlistLine: String? {
        guard platform == "steam", status == "completed", let items = number("wishlist_items") else { return nil }
        var line = "\(items) wishlisted on Steam, \(number("wishlist_added") ?? 0) added"
        if let unmatched = number("wishlist_unmatched"), unmatched > 0 { line += " · \(unmatched) not matched to IGDB" }
        return line
    }

    var skippedSources: [(source: String, error: String)] {
        guard case .array(let items)? = summary["skipped_sources"] else { return [] }
        return items.compactMap { item in
            guard case .object(let o) = item, case .string(let s)? = o["source"], case .string(let e)? = o["error"]
            else { return nil }
            return (s, e)
        }
    }
}

/// What a person picked as the IGDB game: a search result, or typed text (an IGDB ID or an igdb.com link).
enum MatchRef: Sendable, Equatable {
    case id(Int)
    case text(String)

    var body: [String: Any?] {
        switch self {
        case .id(let id): ["igdb_id": id]
        case .text(let text): ["igdb_ref": text]
        }
    }
}

struct ChangedMatch: Codable, Sendable {
    let game: GameSummary
    var cardId: Int?
}

struct SyncRunList: Codable, Sendable { let runs: [SyncRun] }
struct SyncStarted: Codable, Sendable { let id: Int; let status: String }
struct SyncStep: Codable, Sendable { let runs: [SyncRun]; var advanced: Int?; let pending: Bool }

enum SyncStart: Sendable {
    case started(SyncStarted)
    case alreadyRunning
}

/// An unmatched store title, in one shape for the Sync screen.
struct UnmatchedItem: Hashable, Identifiable, Sendable {
    enum Store: String, CaseIterable, Identifiable, Sendable {
        var id: String { rawValue }
        case steam, psn, gog, nintendo, xbox
        var label: String {
            switch self { case .steam: "Steam"; case .psn: "PlayStation"; case .gog: "GOG"; case .nintendo: "Nintendo"; case .xbox: "Xbox" }
        }
    }
    let store: Store
    let itemId: String
    let title: String
    var imageUrl: String?
    var playtimeMinutes: Int?
    var id: String { "\(store.rawValue):\(itemId)" }
}

struct SteamUnmatchedResponse: Codable, Sendable {
    struct Item: Codable, Sendable {
        let appId: String
        let title: String
        var playtimeForever: Int?
    }
    let items: [Item]
}

struct PSNUnmatchedResponse: Codable, Sendable {
    struct Item: Codable, Sendable {
        let titleId: String
        let title: String
        var imageUrl: String?
        var playtimeForever: Int?
    }
    let items: [Item]
}

struct GOGUnmatchedResponse: Codable, Sendable {
    struct Item: Codable, Sendable {
        let productId: String
        let title: String
        var imageUrl: String?
    }
    let items: [Item]
}

struct NintendoUnmatchedResponse: Codable, Sendable {
    struct Item: Codable, Sendable {
        let titleId: String
        let title: String
        var imageUrl: String?
        var playtimeForever: Int?
    }
    let items: [Item]
}

struct XboxUnmatchedResponse: Codable, Sendable {
    struct Item: Codable, Sendable {
        let titleId: String
        let title: String
        var imageUrl: String?
        var playtimeForever: Int?
    }
    let items: [Item]
}

struct CandidatesResponse: Codable, Sendable { let candidates: [GameSummary] }
struct HealthResponse: Codable, Sendable { let ok: Bool; var version: String? }

// MARK: Achievements (docs/API.md)

enum TrophyType: String, Codable, CaseIterable, Sendable {
    case platinum, gold, silver, bronze
    var label: String { rawValue.capitalized }
}

struct Achievement: Codable, Hashable, Identifiable, Sendable {
    let id: String
    let name: String
    var description: String?
    var iconUrl: String?
    /// Steam only: a grey icon for locked achievements. PlayStation uses `iconUrl` for both states.
    var iconLockedUrl: String?
    let hidden: Bool
    let earned: Bool
    var earnedAt: String?
    /// Percent of players who earned it, or nil when unknown.
    var rarity: Double?
    var trophyType: TrophyType?
    var group: String?
}

struct AchievementSummary: Codable, Hashable, Sendable {
    struct Count: Codable, Hashable, Sendable { let earned: Int; let total: Int }
    let total: Int
    let earned: Int
    let locked: Int
    let percent: Int
    /// PlayStation lists only: keyed by trophy type.
    var byType: [String: Count]?
}

/// One list of achievements: a Steam app or a PlayStation trophy list.
struct AchievementList: Codable, Hashable, Identifiable, Sendable {
    let store: String
    let itemKey: String
    let gameKey: String
    let title: String
    let summary: AchievementSummary
    let achievements: [Achievement]
    /// "complete", "platinum", "mastered" or nil.
    var completion: String?
    var groups: [Group]?
    var id: String { "\(store):\(gameKey)" }

    struct Group: Codable, Hashable, Identifiable, Sendable {
        let id: String
        let name: String
        var iconUrl: String?
        let earned: Int
        let total: Int
        let complete: Bool
    }
    var storeLabel: String { "\(AchievementText.storeLabel(store)) \(store == "psn" ? "trophies" : "achievements")" }
}

struct GameAchievements: Codable, Sendable {
    let igdbId: Int
    /// A store said the game has no achievements (and none has a list): it counts as platinumed.
    var noAchievements: Bool?
    let stores: [AchievementList]
}

/// An earned achievement across the library (`/achievements/recent`, `rarest` in stats).
struct Unlock: Codable, Hashable, Identifiable, Sendable {
    let igdbId: Int
    let gameName: String
    var coverUrl: String?
    let store: String
    let name: String
    var description: String?
    var iconUrl: String?
    var trophyType: TrophyType?
    var earnedAt: String?
    var rarity: Double?
    /// Trophy list id (PSN trophy ids repeat across lists); absent on older servers.
    var gameKey: String?
    let achievementId: String

    var id: String { "\(store):\(gameKey ?? ""):\(igdbId):\(achievementId)" }

    enum CodingKeys: String, CodingKey {
        case igdbId, gameName, coverUrl, store, name, description, iconUrl, trophyType, earnedAt, rarity, gameKey
        case achievementId = "id"
    }
}

struct RecentUnlocks: Codable, Sendable { let unlocks: [Unlock] }

struct AchievementStats: Codable, Sendable {
    struct Month: Codable, Hashable, Identifiable, Sendable { let month: String; let count: Int; var id: String { month } }
    let total: Int
    let unlocked: Int
    let byMonth: [Month]
    let rarest: [Unlock]
}

// MARK: Playtime history, year in review, upcoming (docs/API.md)

/// `GET /activity?days=N`: playtime gained per UTC day and per game.
struct Activity: Codable, Sendable {
    struct Day: Codable, Hashable, Sendable { let date: String; let minutes: Int }
    struct Game: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let title: String
        var coverUrl: String?
        let minutes: Int
        var lastActive: String?
        var id: Int { igdbId }
    }
    let days: Int
    let totalMinutes: Int
    let byDay: [Day]
    let games: [Game]
}

/// `GET /games/{igdb_id}/activity`.
struct GameActivity: Codable, Sendable {
    struct Point: Codable, Hashable, Identifiable, Sendable {
        let date: String
        let minutes: Int
        var id: String { date }
    }
    let igdbId: Int
    let playtimeHistory: [Point]
}

/// `GET /review/{year}`. Most blocks are decoded leniently (optional) so a server that adds or lacks a field still works.
struct YearReview: Codable, Sendable {
    struct Cover: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let title: String
        var coverUrl: String?
        var id: Int { igdbId }
    }
    struct FinishedGame: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let title: String
        var coverUrl: String?
        var finishDate: String?
        var userRating: Int?
        var id: Int { igdbId }
    }
    struct Finished: Codable, Sendable { let count: Int; let games: [FinishedGame] }
    struct PerfectGame: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let title: String
        var coverUrl: String?
        var store: String?
        var kind: String?
        var earnedAt: String?
        var id: String { "\(store ?? ""):\(igdbId):\(earnedAt ?? "")" }
    }
    struct Perfect: Codable, Sendable { let count: Int; let platinums: Int; let games: [PerfectGame] }
    struct Achievements: Codable, Sendable {
        let unlocked: Int
        var rarest: ReviewUnlock?
    }
    /// An unlock as in `/achievements/recent`.
    struct ReviewUnlock: Codable, Hashable, Sendable {
        let igdbId: Int
        let gameName: String
        let name: String
        var rarity: Double?
        var coverUrl: String?
        var trophyType: TrophyType?
        var store: String?
    }
    struct TopGame: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let title: String
        var coverUrl: String?
        let minutes: Int
        var id: Int { igdbId }
    }
    struct Playtime: Codable, Sendable {
        /// False: no playtime history existed by the end of the year (totals are null).
        let available: Bool
        /// True: history began during the year, so the total misses what came before.
        var partial: Bool?
        var totalMinutes: Int?
        var topGames: [TopGame]
    }
    struct Added: Codable, Sendable { let count: Int; let games: [Cover] }
    struct Genre: Codable, Hashable, Identifiable, Sendable { let name: String; let count: Int; var id: String { name } }
    struct Month: Codable, Hashable, Identifiable, Sendable {
        let month: String
        let finished: Int
        let unlocks: Int
        var minutes: Int?
        var id: String { month }
    }

    let year: Int
    var years: [Int]
    var empty: Bool
    let finished: Finished
    let perfect: Perfect
    let achievements: Achievements
    let playtime: Playtime
    let added: Added
    let genres: [Genre]
    let byMonth: [Month]
}

/// `GET /out-now`: the Wishlist cards released in the last two weeks, newest first.
struct OutNowResponse: Codable, Sendable {
    let cards: [Card]
}

/// `GET /upcoming`.
struct Upcoming: Codable, Sendable {
    struct Game: Codable, Hashable, Identifiable, Sendable {
        struct Library: Codable, Hashable, Sendable {
            let cardId: Int
            let columnId: Int
            let status: String
        }
        let igdbId: Int
        let title: String
        var coverUrl: String?
        var releaseDate: String?
        var datePrecision: String?
        let dateLabel: String
        let released: Bool
        var platforms: [String]
        var library: Library?
        var id: Int { igdbId }
    }
    struct Group: Codable, Hashable, Identifiable, Sendable {
        let key: String
        let label: String
        let games: [Game]
        var id: String { key }
    }
    struct Platforms: Codable, Hashable, Sendable {
        struct Option: Codable, Hashable, Identifiable, Sendable {
            let key: String
            let label: String
            var id: String { key }
        }
        let available: [Option]
        let selected: [String]
        let fromStores: Bool
    }
    let today: String
    let count: Int
    let groups: [Group]
    let platforms: Platforms
}

/// `GET /people`: everyone on the server; the caller (`me`) comes first.
struct Person: Codable, Hashable, Identifiable, Sendable {
    let id: Int
    let name: String
    var avatarUrl: String?
    let me: Bool
}

/// `GET /together`: what the chosen people could play, best first.
struct Together: Codable, Sendable {
    struct Member: Codable, Hashable, Sendable {
        let id: Int
        let status: String
        var playtimeMinutes: Int?
        let finished: Bool
        var owned: Bool { status == "owned" }
    }
    struct Game: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let title: String
        var coverUrl: String?
        var platforms: [String]
        var multiplayer: Bool?
        let reason: String
        var people: [Member]
        var id: Int { igdbId }
    }
    let people: [Int]
    let games: [Game]
    let total: Int
}

/// The route Home pushes to open Play together on an iPhone.
struct TogetherRoute: Hashable {}

/// `POST /cards/move`: where each card was before (`beforeCardId` is the card that followed it, or nil when it was last).
struct BulkMoveResult: Codable, Sendable {
    struct Previous: Codable, Hashable, Sendable {
        let cardId: Int
        let columnId: Int
        let position: Int
        var beforeCardId: Int?
    }
    let columnId: Int
    let previous: [Previous]
    /// The cards whose empty finish date this move set; an Undo clears them.
    var finishDateSet: [Int]?
}

enum AuthCallback: Equatable {
    case signIn(code: String)
    case linkCode(String)
    case failed(code: String?)

    init(_ url: URL) {
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        if let code = value("code") { self = .signIn(code: code) }
        else if let code = value("link_code") { self = .linkCode(code) }
        else { self = .failed(code: value("error")) }
    }
}
