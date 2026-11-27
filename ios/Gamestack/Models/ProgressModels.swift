import Foundation

// MARK: Completion, goals and badges (docs/API.md)

/// `GET /completion`.
struct Completion: Codable, Sendable {
    struct Trophy: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let gameName: String
        var coverUrl: String?
        let store: String
        let gameKey: String
        /// "platinum" (platinum or complete) or "mastered".
        let kind: String
        var earnedAt: String?
        let total: Int
        var rarestRarity: Double?
        var id: String { "\(store):\(gameKey)" }
    }

    struct Totals: Codable, Sendable {
        struct Year: Codable, Hashable, Identifiable, Sendable { let year: Int; let count: Int; var id: Int { year } }
        let platinum: Int
        let mastered: Int
        let byYear: [Year]
    }

    struct Next: Codable, Hashable, Identifiable, Sendable {
        let id: String
        let name: String
        var rarity: Double?
        let hidden: Bool
    }

    struct AlmostThere: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let gameName: String
        var coverUrl: String?
        let store: String
        let gameKey: String
        let earned: Int
        let total: Int
        let percent: Int
        let remaining: Int
        let next: [Next]
        var id: Int { igdbId }
    }

    struct QuickWin: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let gameName: String
        var coverUrl: String?
        let mainHours: Double
        let playedHours: Double
        let remainingHours: Double
        var id: Int { igdbId }
    }

    struct MaybeFinished: Codable, Hashable, Identifiable, Sendable {
        let cardId: Int
        let igdbId: Int
        let gameName: String
        var coverUrl: String?
        let mainHours: Double
        let playedHours: Double
        var id: Int { cardId }
    }

    struct BurndownMonth: Codable, Hashable, Identifiable, Sendable {
        /// "2026-01".
        let month: String
        let added: Int
        let finished: Int
        let backlog: Int
        var id: String { month }
    }

    struct Target: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let gameName: String
        var coverUrl: String?
        /// "beat" or "complete".
        let target: String
        let met: Bool
        /// 0 to 100, nil when unknown.
        var progress: Int?
        var id: Int { igdbId }
    }

    struct GoneCold: Codable, Hashable, Identifiable, Sendable {
        let igdbId: Int
        let gameName: String
        var coverUrl: String?
        let playedHours: Double
        let lastPlayed: String
        let daysAgo: Int
        var id: Int { igdbId }
    }

    struct Pace: Codable, Sendable {
        let finishedLast12Months: Int
        let perMonth: Double
        let backlog: Int
        /// Nil when nothing was finished in the last year.
        var monthsToClear: Int?
    }

    let trophyCase: [Trophy]
    let totals: Totals
    let almostThere: [AlmostThere]
    let quickWins: [QuickWin]
    let maybeFinished: [MaybeFinished]
    let targets: [Target]
    let goneCold: [GoneCold]
    let pace: Pace
    let burndown: [BurndownMonth]
}

/// `GET /goals` and `PUT /goals`.
struct Goals: Codable, Sendable {
    struct Goal: Codable, Hashable, Sendable {
        var goal: Int?
        let done: Int
        var expectedByNow: Double?
        var onTrack: Bool?
    }

    let year: Int
    let finished: Goal
    let platinums: Goal
}

/// `GET /badges`. (Named `BadgeList` because `Badge` is the small pill view.)
struct BadgeList: Codable, Sendable {
    struct Earned: Codable, Hashable, Sendable {
        let tier: Int
        let threshold: Int
        var earnedAt: String?
    }

    struct Entry: Codable, Hashable, Identifiable, Sendable {
        let id: String
        let name: String
        let description: String
        let tiers: [Int]
        let value: Int
        /// Tiers reached; 0 = locked.
        let tier: Int
        /// The next threshold, nil at the top tier.
        var next: Int?
        let earned: [Earned]
    }

    struct Milestone: Codable, Hashable, Identifiable, Sendable {
        let badgeId: String
        let name: String
        let tier: Int
        let threshold: Int
        var earnedAt: String?
        var id: String { "\(badgeId):\(tier)" }
    }

    let badges: [Entry]
    let milestones: [Milestone]
}
