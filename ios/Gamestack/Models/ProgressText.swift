import Foundation

enum ProgressText {
    static func goalStatus(_ goal: Goals.Goal) -> String? {
        guard goal.goal != nil, let onTrack = goal.onTrack else { return nil }
        if onTrack { return "On track" }
        let gap = Int((goal.expectedByNow ?? 0).rounded(.down)) - goal.done
        return "Behind by \(max(gap, 1))"
    }

    static func pace(_ pace: Completion.Pace) -> String {
        let backlog = "\(pace.backlog) game\(pace.backlog == 1 ? "" : "s")"
        guard let months = pace.monthsToClear else {
            return "You haven't finished a game in the last 12 months, so there is no pace to measure yet. Your backlog is \(backlog)."
        }
        let finished = "\(pace.finishedLast12Months) game\(pace.finishedLast12Months == 1 ? "" : "s")"
        let rate = pace.perMonth.formatted(.number.precision(.fractionLength(0...1)))
        return "You finished \(finished) in the last 12 months (\(rate) a month). At that pace your backlog of \(backlog) takes about \(months) month\(months == 1 ? "" : "s") to clear."
    }

    static func burndownVerdict(_ rows: [Completion.BurndownMonth]) -> String {
        guard let first = rows.first, let last = rows.last, rows.count >= 2 else { return "Backlog flat this year" }
        let change = last.backlog - first.backlog
        return change < 0 ? "Backlog down \(-change) this year" : change > 0 ? "Backlog up \(change) this year" : "Backlog flat this year"
    }

    static func burndownSummary(_ rows: [Completion.BurndownMonth]) -> String {
        guard let first = rows.first, let last = rows.last else { return "No burndown data" }
        let added = rows.reduce(0) { $0 + $1.added }, finished = rows.reduce(0) { $0 + $1.finished }
        return "Backlog by month, \(first.month) to \(last.month): \(first.backlog) to \(last.backlog) games. \(added) added, \(finished) finished. \(burndownVerdict(rows))."
    }

    static let noAchievements = "No achievements: counts as platinum"

    static func targetLabel(_ target: String?) -> String? {
        switch target {
        case "beat": "Beat it"
        case "complete": "100% it"
        case "endless": "Endless"
        default: nil
        }
    }

    static func goneCold(_ game: Completion.GoneCold) -> String {
        "Last played \(game.daysAgo) day\(game.daysAgo == 1 ? "" : "s") ago · \(Format.playtime(minutes: Int((game.playedHours * 60).rounded()))) played"
    }

    static let tierNames = ["Bronze", "Silver", "Gold", "Platinum", "Diamond"]
    static func tierName(_ tier: Int) -> String? {
        tier >= 1 ? tierNames[min(tier, tierNames.count) - 1] : nil
    }

    static func completionLabel(_ completion: String?) -> String? {
        switch completion {
        case "platinum": "Platinum"
        case "complete": "Complete"
        case "mastered": "100%"
        default: nil
        }
    }
}
