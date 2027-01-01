import Foundation

struct PlayNext: Codable, Sendable {
    struct Status: Codable, Hashable, Sendable {
        let id: Int
        let name: String
    }

    struct Store: Codable, Hashable, Identifiable, Sendable {
        let key: String
        let name: String
        var id: String { key }
    }

    struct Option: Codable, Hashable, Identifiable, Sendable {
        let method: String
        let label: String
        let reason: String
        let details: String
        let cardId: Int
        let igdbId: Int
        let name: String
        var coverUrl: String?
        let status: String
        var stores: [String]
        var hoursPlayed: Double?
        var hoursToBeat: Double?
        let earlyAccess: Bool
        var id: Int { cardId }

        func fits(_ entry: Entry) -> Bool {
            entry.card.id == cardId && entry.card.hidden != true && entry.card.upNextPosition == nil && entry.columnName == status
        }
    }

    struct Query: Hashable, Sendable {
        var maxHours: Int?
        var store: String?
        var round = 0
    }

    static let timeLimits: [Int?] = [nil, 5, 10, 20]
    static let homeLimit = 3

    let round: Int
    let hasMore: Bool
    let stores: [Store]
    var playingStatus: Status?
    var skipStatus: Status?
    let options: [Option]

    static func keepHours(_ text: String) -> String {
        text.replacing(/(\d) h\b/) { "\($0.output.1)\u{00a0}h" }
    }
}
