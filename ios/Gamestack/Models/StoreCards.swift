import Foundation

enum StoreConnectionState: Equatable {
    case connected, disconnected, reconnect, unlinked, unavailable

    var label: String {
        switch self {
        case .connected: "Connected"
        case .disconnected, .unlinked: "Not connected"
        case .reconnect: "Sign-in expired — reconnect"
        case .unavailable: "Not set up"
        }
    }
}

/// What a store card shows and offers, from the server's statuses (the same rules as `cardState` in the web's `sync.tsx`).
struct StoreCardInfo: Equatable {
    var state: StoreConnectionState
    var identity: String?
    var warning: String?
    /// Steam and Xbox are linked through sign-in, so they have no connection sheet.
    var noConfigure = false

    var isConnected: Bool { state == .connected }
}

enum StoreCardLogic {
    typealias Store = UnmatchedItem.Store

    static let blurbs: [Store: String] = [
        .steam: "Owned games, playtime, and last-played data.",
        .psn: "Owned and played games, playtime and trophies, PS3 to PS5 (unofficial API).",
        .gog: "Owned games and titles (unofficial API; no playtime).",
        .nintendo: "Switch playtime and last played, from the Parental Controls app (unofficial API; no owned list).",
        .xbox: "Played games, playtime and achievements, Xbox 360 to Series X|S (no owned list).",
    ]

    static func card(_ store: Store, statuses: IntegrationStatuses?, user: AuthUser?, now: Date = .now) -> StoreCardInfo {
        let accounts = user != nil
        let service = statuses?.service
        switch store {
        case .steam:
            let steam = statuses?.steam
            if let service, !service.steam.configured { return StoreCardInfo(state: .unavailable, warning: service.steam.message) }
            guard accounts else {
                return StoreCardInfo(state: steam?.configured == true ? .connected : .disconnected, identity: steam?.steamIdHint.map { "SteamID \($0)" })
            }
            guard steam?.linked == true else { return StoreCardInfo(state: .unlinked, identity: "Link Steam on the Account page") }
            let name = (user?.providers["steam"] ?? nil)?.name ?? "your Steam account"
            return StoreCardInfo(state: steam?.configured == true ? .connected : .disconnected, identity: "Linked as \(name)", noConfigure: true)
        case .xbox:
            let xbox = statuses?.xbox
            if let xboxService = service?.xbox, !xboxService.configured { return StoreCardInfo(state: .unavailable, warning: xboxService.message) }
            guard accounts else { return StoreCardInfo(state: .unavailable, warning: "Xbox needs sign-in, which this server has turned off.") }
            let name = xbox?.gamertag ?? (user?.providers["xbox"] ?? nil)?.name ?? "your Xbox account"
            let identity = "Linked as \(name)"
            if xbox?.needsReconnect == true { return StoreCardInfo(state: .reconnect, identity: identity, noConfigure: true) }
            return xbox?.configured == true ? StoreCardInfo(state: .connected, identity: identity, noConfigure: true) : StoreCardInfo(state: .unlinked)
        case .psn:
            let psn = statuses?.psn
            return connection(psn?.configured, psn?.needsReconnect, identity: psn?.onlineId,
                              warning: psn?.configured == true && psn?.needsReconnect != true ? expiryHint(psn?.expiresAt, now: now) : nil)
        case .gog:
            return connection(statuses?.gog?.configured, statuses?.gog?.needsReconnect, identity: statuses?.gog?.username)
        case .nintendo:
            return connection(statuses?.nintendo?.configured, statuses?.nintendo?.needsReconnect, identity: statuses?.nintendo?.nickname)
        }
    }

    enum Action: Hashable {
        case sync
        case link(String)
        case configure(String)
    }

    /// The buttons a card shows: Sync now when connected, and the one that connects, reconnects or configures.
    static func actions(_ store: Store, _ info: StoreCardInfo) -> [Action] {
        var actions: [Action] = []
        if info.isConnected { actions.append(.sync) }
        if info.state == .unlinked { actions.append(.link("Link \(store.label)")) }
        if info.state == .reconnect && info.noConfigure { actions.append(.link("Reconnect")) }
        if info.state == .disconnected && !info.noConfigure || info.state == .reconnect && !info.noConfigure || info.isConnected && !info.noConfigure {
            actions.append(.configure(info.state == .reconnect ? "Reconnect" : info.state == .disconnected ? "Connect" : "Configure"))
        }
        return actions
    }

    private static func connection(_ configured: Bool?, _ needsReconnect: Bool?, identity: String?, warning: String? = nil) -> StoreCardInfo {
        let state: StoreConnectionState = needsReconnect == true ? .reconnect : configured == true ? .connected : .disconnected
        return StoreCardInfo(state: state, identity: identity.map { "Signed in as \($0)" }, warning: warning)
    }

    /// "Sign-in expires in 3 days" within two weeks of the end, "Sign-in has expired" after it.
    static func expiryHint(_ expiresAt: String?, now: Date = .now) -> String? {
        guard let expires = DateParsing.date(expiresAt) else { return nil }
        let days = Int((expires.timeIntervalSince(now) / 86400).rounded(.up))
        if days > 14 { return nil }
        return days <= 0 ? "Sign-in has expired" : "Sign-in expires in \(days) day\(days == 1 ? "" : "s")"
    }

    /// The server's own IGDB message blocks Sync now, as on the web.
    static func canSync(_ statuses: IntegrationStatuses?) -> Bool { statuses?.service?.igdb.configured != false }

    /// "just now", "5 minutes ago", "2 hours ago", then days, weeks, months and years.
    static func syncedAgo(_ date: Date, now: Date = .now) -> String {
        let minutes = Int(now.timeIntervalSince(date) / 60)
        if minutes < 1 { return "just now" }
        if minutes < 60 { return "\(minutes) \(minutes == 1 ? "minute" : "minutes") ago" }
        let hours = minutes / 60
        if hours < 24 { return "\(hours) \(hours == 1 ? "hour" : "hours") ago" }
        let days = hours / 24
        if days == 1 { return "yesterday" }
        if days < 14 { return "\(days) days ago" }
        if days < 60 { return "\(days / 7) weeks ago" }
        if days < 730 { return "\(days / 30) months ago" }
        return "\(days / 365) years ago"
    }

    /// The newest run that ended, which the card reports.
    static func lastRun(of store: Store, in runs: [SyncRun]) -> SyncRun? {
        runs.first { $0.platform == store.rawValue && ($0.status == "completed" || $0.status == "failed") }
    }

    /// "Synced 2 hours ago · 31 in your library", "Last sync failed" or "Not synced yet".
    static func syncLine(lastRun: SyncRun?, count: Int, now: Date = .now) -> String {
        var line = "Not synced yet"
        if lastRun?.status == "failed" { line = "Last sync failed" }
        else if let lastRun, let date = DateParsing.date(lastRun.finishedAt ?? lastRun.startedAt) { line = "Synced \(syncedAgo(date, now: now))" }
        return count > 0 ? "\(line) · \(count) in your library" : line
    }

    static func needsMatchLabel(_ count: Int) -> String { "\(count) \(count == 1 ? "needs" : "need") a match" }

    private static let sourceLabels = [
        "purchased": "Purchased list", "played": "Played list", "trophies": "Trophy list", "achievements": "Achievements",
        "wishlist": "Wishlist", "title details": "Xbox playtime and achievements",
    ]

    /// The run's note, the Steam wishlist line and the sources a sync had to skip.
    static func runNotes(_ run: SyncRun) -> [(text: String, isWarning: Bool)] {
        var notes: [(String, Bool)] = []
        if case .string(let note)? = run.summary["note"] { notes.append((note, false)) }
        if let line = run.wishlistLine { notes.append((line, false)) }
        for skipped in run.skippedSources { notes.append(("\(sourceLabels[skipped.source] ?? skipped.source) unavailable: \(skipped.error)", true)) }
        return notes
    }
}

/// The sync indicator's wording, from the runs that are queued or running (the web's `syncactivity.tsx`).
enum SyncProgress {
    static func storeName(_ run: SyncRun) -> String { Format.storeNames[run.platform] ?? run.platform }

    /// "Waiting to start", "Working" or the stage, followed by "12/40" when the total is known.
    static func stageText(_ run: SyncRun) -> String {
        let progress = run.progress
        let counts = (progress?.total ?? 0) > 0 ? "\(progress?.done ?? 0)/\(progress?.total ?? 0)" : ""
        return [progress?.stage ?? (run.status == "queued" ? "Waiting to start" : "Working"), counts].filter { !$0.isEmpty }.joined(separator: " ")
    }

    static func text(_ run: SyncRun) -> String { "\(storeName(run)): \(stageText(run))" }

    static func current(_ running: [SyncRun]) -> SyncRun? { running.first { $0.status == "running" } ?? running.first }

    /// "Xbox sync +1": the run in front, and how many more wait.
    static func label(_ running: [SyncRun]) -> String? {
        guard let current = current(running) else { return nil }
        let waiting = running.count - 1
        return "\(storeName(current)) sync" + (waiting > 0 ? " +\(waiting)" : "")
    }

    static func count(_ run: SyncRun) -> (done: Int, total: Int)? {
        guard let total = run.progress?.total, total > 0 else { return nil }
        return (min(run.progress?.done ?? 0, total), total)
    }

    static func spoken(_ running: [SyncRun]) -> String { running.map(text).joined(separator: "; ") }
}

enum AccountLogic {
    static let signInProviders = ["discord", "steam", "xbox"]

    /// The last sign-in method cannot be unlinked.
    static func canUnlink(_ user: AuthUser) -> Bool { user.linkedProviders.filter { signInProviders.contains($0.name) }.count > 1 }

    static func linkedOn(_ iso: String?) -> String? {
        DateParsing.date(iso).map { $0.formatted(date: .numeric, time: .omitted) }
    }

    /// "Cartoon · linked 12/2/2026", or "Not linked".
    static func providerLine(_ linked: LinkedProvider?) -> String {
        guard let linked else { return "Not linked" }
        return [linked.name, linkedOn(linked.linkedAt).map { "linked \($0)" }].compactMap { $0 }.joined(separator: " · ")
    }

    struct ConnectionRow: Equatable {
        var connected: Bool
        var needsReconnect: Bool
        var summary: String
        var hint: String?
    }

    /// One "Connected accounts" row: PlayStation, GOG or Nintendo.
    static func connection(_ store: UnmatchedItem.Store, statuses: IntegrationStatuses?, user: AuthUser?, now: Date = .now) -> ConnectionRow {
        let saved: StoreConnection?
        let live: (configured: Bool, needsReconnect: Bool, name: String?)
        switch store {
        case .psn:
            saved = user?.connections?.psn
            live = (statuses?.psn.configured == true, statuses?.psn.needsReconnect == true, statuses?.psn.onlineId)
        case .gog:
            saved = user?.connections?.gog
            live = (statuses?.gog?.configured == true, statuses?.gog?.needsReconnect == true, statuses?.gog?.username)
        default:
            saved = user?.connections?.nintendo
            live = (statuses?.nintendo?.configured == true, statuses?.nintendo?.needsReconnect == true, statuses?.nintendo?.nickname)
        }
        let verb = user == nil ? "Connected as" : "Linked as"
        let name = live.name ?? saved?.accountName ?? "your \(store.label) account"
        let since = user != nil ? linkedOn(saved?.linkedAt).map { " · linked \($0)" } ?? "" : ""
        let connected = live.configured || live.needsReconnect
        let summary = live.needsReconnect ? "Sign-in expired. Reconnect to keep syncing." : connected ? "\(verb) \(name)\(since)" : "Not connected"
        let hint = store == .psn && live.configured ? StoreCardLogic.expiryHint(statuses?.psn.expiresAt, now: now) : nil
        return ConnectionRow(connected: connected, needsReconnect: live.needsReconnect, summary: summary, hint: hint)
    }
}
