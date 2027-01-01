import Foundation
import Observation

@Observable @MainActor
final class ReleaseReminders {
    private static let enabledKey = "releaseReminders"
    private static let datesLifetime: TimeInterval = 15 * 60

    private struct Dates {
        let source: String
        let wishlist: Set<Int>
        let fetched: Date
        let shown: Upcoming
        var everywhere: Upcoming?
    }

    private let app: AppModel
    private let library: LibraryStore
    private let center: any ReminderCenter
    private let defaults: UserDefaults

    private(set) var enabled: Bool
    private(set) var permission = ReminderPermission.notAsked

    @ObservationIgnored private var dates: Dates?
    @ObservationIgnored private var latestRequest = 0
    @ObservationIgnored private var work: Task<Void, Never>?

    init(app: AppModel, library: LibraryStore, center: any ReminderCenter = SystemReminderCenter(), defaults: UserDefaults = .standard) {
        self.app = app
        self.library = library
        self.center = center
        self.defaults = defaults
        enabled = defaults.bool(forKey: Self.enabledKey)
    }

    var isOn: Bool { enabled && permission == .allowed }

    private var source: String { BoardCache.key(server: app.serverURL, user: app.userId) }

    func refreshPermission() async {
        permission = await center.permission()
    }

    func setEnabled(_ on: Bool) async {
        guard on else {
            save(false)
            await clear().value
            return
        }
        await refreshPermission()
        if permission == .notAsked { permission = await center.requestPermission() ? .allowed : .denied }
        save(permission == .allowed)
        await replan().value
    }

    func upcomingLoaded(_ upcoming: Upcoming) {
        guard let board = library.board else { return }
        dates = Dates(source: source, wishlist: Set(ReleaseReminderPlan.wishlist(in: board).map(\.igdbId)), fetched: .now, shown: upcoming)
        replan()
    }

    @discardableResult
    func replan() -> Task<Void, Never> {
        latestRequest += 1
        let request = latestRequest
        return enqueue { await $0.plan(request) }
    }

    @discardableResult
    func clear() -> Task<Void, Never> {
        latestRequest += 1
        dates = nil
        return enqueue { await $0.center.removeAll() }
    }

    private func enqueue(_ step: @escaping @MainActor (ReleaseReminders) async -> Void) -> Task<Void, Never> {
        let previous = work
        let next = Task {
            await previous?.value
            await step(self)
        }
        work = next
        return next
    }

    private func plan(_ request: Int) async {
        guard request == latestRequest, enabled else { return }
        await refreshPermission()
        guard permission == .allowed, let board = library.board, let releases = await releases(for: board),
              request == latestRequest else { return }
        await center.replacePending(with: ReleaseReminderPlan.reminders(board: board, releases: releases, now: .now))
    }

    private func releases(for board: Board) async -> [Int: Upcoming.Game]? {
        let cards = ReleaseReminderPlan.wishlist(in: board)
        guard !cards.isEmpty else { return [:] }
        guard let api = app.api else { return nil }
        let source = source
        let wishlist = Set(cards.map(\.igdbId))
        var current = dates.flatMap { $0.source == source ? $0 : nil }
        do {
            if current.map({ !wishlist.isSubset(of: $0.wishlist) || $0.fetched.timeIntervalSinceNow < -Self.datesLifetime }) ?? true {
                current = Dates(source: source, wishlist: wishlist, fetched: .now, shown: try await api.upcoming())
            }
            if let shown = current?.shown, current?.everywhere == nil {
                let listed = ReleaseReminderPlan.releases(shown: shown, everywhere: nil)
                let today = DateParsing.dayString(.now)
                if cards.contains(where: { listed[$0.igdbId] == nil && ($0.game.releaseDate ?? "") >= today }) {
                    current?.everywhere = try await api.upcoming(platforms: shown.platforms.available.map(\.key))
                }
            }
            guard source == self.source else { return nil }
            dates = current
        } catch {
            app.handle(error)
        }
        return current.map { ReleaseReminderPlan.releases(shown: $0.shown, everywhere: $0.everywhere) }
    }

    private func save(_ on: Bool) {
        enabled = on
        defaults.set(on, forKey: Self.enabledKey)
    }
}
