import Foundation

// Codable models matching the backend's JSON (backend/app/main.py). Decoded with `.convertFromSnakeCase`.

struct Profile: Codable, Hashable, Identifiable, Sendable {
    let id: Int
    var name: String
}

struct ProfileList: Codable, Sendable { let profiles: [Profile] }

struct GameSummary: Codable, Hashable, Identifiable, Sendable {
    let igdbId: Int
    let name: String
    var slug: String?
    var coverUrl: String?
    var aggregatedRating: Double?
    var releaseDate: String?
    var id: Int { igdbId }
}

/// One store's entry for a game. Steam, PlayStation and GOG share the same keys; extras are optional.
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
    var game: GameSummary
    var stores: [StoreSource]
    var dlc: [GameSummary]
}

struct Column: Codable, Hashable, Identifiable, Sendable {
    let id: Int
    var name: String
    var position: Int
    var cards: [Card]
}

struct Board: Codable, Sendable {
    var columns: [Column]
    /// Stores (steam, psn, gog) with a sync queued or running right now.
    var syncing: [String]?
}

// MARK: Game detail

struct CardDetail: Codable, Hashable, Sendable {
    let id: Int
    var notes: String
    var userRating: Int?
    var finishDate: String?
    var columnId: Int?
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
    var platformNames: [String] { (platforms ?? []).compactMap(\.name) }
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
    var game: GameSummary
    var cardId: Int?
    var isDlc: Bool
}

// MARK: Stats

struct Stats: Codable, Sendable {
    struct ColumnCount: Codable, Hashable, Identifiable, Sendable { let id: Int; let name: String; let count: Int }
    struct Playtime: Codable, Sendable {
        let totalMinutes: Int
        let steamMinutes: Int
        let playstationMinutes: Int
        let playedGames: Int
    }
    struct StoreCounts: Codable, Sendable { let steam: Int; let playstation: Int; let gog: Int }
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
}

// MARK: Integrations and sync

struct IntegrationStatuses: Codable, Sendable {
    struct IGDB: Codable, Sendable { let configured: Bool; var shared: Bool? }
    struct Steam: Codable, Sendable { let configured: Bool; var steamIdHint: String?; var sharedKey: Bool? }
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
    let igdb: IGDB
    let steam: Steam
    let psn: PSN
    var gog: GOG?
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

    var isActive: Bool { status == "queued" || status == "running" }

    /// Numeric counters from the summary, in key order (for display, e.g. "matched 12").
    var counters: [(key: String, value: Int)] {
        summary.compactMap { key, value in
            if case .number(let n) = value { return (key, Int(n)) }
            return nil
        }.sorted { $0.key < $1.key }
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

struct SyncRunList: Codable, Sendable { let runs: [SyncRun] }
struct SyncStarted: Codable, Sendable { let id: Int; let status: String }

/// An unmatched Steam, PlayStation or GOG title, in one shape for the Sync screen.
struct UnmatchedItem: Hashable, Identifiable, Sendable {
    enum Store: String, CaseIterable, Sendable {
        case steam, psn, gog
        var label: String {
            switch self { case .steam: "Steam"; case .psn: "PlayStation"; case .gog: "GOG" }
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

struct CandidatesResponse: Codable, Sendable { let candidates: [GameSummary] }
struct HealthResponse: Codable, Sendable { let ok: Bool }

// MARK: Achievements (stub)

/// A single achievement or trophy. The per-game achievements endpoint is being added to the backend; this
/// model is deliberately lenient (everything optional) and the UI hides the section when the endpoint is
/// missing (404) or returns nothing. See `AchievementsProviding`.
struct Achievement: Codable, Hashable, Sendable {
    var id: String?
    var name: String?
    var description: String?
    var earned: Bool?
    var earnedAt: String?
    var iconUrl: String?
    var platform: String?

}

protocol AchievementsProviding: Sendable {
    /// Achievements for a game, or nil when the server does not offer the endpoint (404).
    func achievements(igdbId: Int) async throws -> [Achievement]?
}
