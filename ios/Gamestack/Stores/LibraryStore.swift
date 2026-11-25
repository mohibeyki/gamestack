import Foundation
import Observation
import UIKit

/// The profile's board, shared by every window: loading (with an on-disk copy for instant and offline
/// launches), the single poller, and the edits that change a card. Per-window state (search, filters, sort,
/// destination) lives in `WindowState` and the views.
@Observable @MainActor
final class LibraryStore {
    enum Phase: Equatable { case idle, loading, loaded, failed }

    /// How a load was asked for. Only the board is re-read in the background; the rest (integrations, the
    /// achievements probe) is fetched on the first and manual loads.
    enum LoadMode { case manual, background }

    private let app: AppModel
    private let cacheDirectory: URL

    private(set) var board: Board? { didSet { boardVersion &+= 1 } }
    private(set) var boardVersion = 0
    private(set) var phase: Phase = .idle
    /// Why the first load failed (set with `phase == .failed`).
    private(set) var loadError: Error?
    private(set) var integrations: IntegrationStatuses?
    /// False once the server answers 404 for the achievements endpoints (an older server): the UI hides them.
    private(set) var achievementsSupported = true
    /// Set while the board on screen could not be refreshed because the server is unreachable.
    private(set) var offlineSince: Date?
    /// When the board on screen was last read from the server (or saved copy).
    private(set) var updatedAt: Date?
    /// Shown in an alert when an action (move, save) fails.
    var actionError: String?
    /// A short message with an optional Undo, shown over the library for a few seconds.
    private(set) var toast: Toast?
    private var toastTask: Task<Void, Never>?

    struct Toast: Identifiable {
        let id = UUID()
        let message: String
        var undo: (@MainActor () async -> Void)?
    }

    // Loading
    private var generation = 0
    /// The background load in flight and the generation it claimed; a newer generation makes it stale (its result is dropped), so a caller then starts a fresh one.
    private var backgroundLoad: (generation: Int, task: Task<Void, Never>)?
    private var probedKey: String?
    private var pollTask: Task<Void, Never>?

    // Memoized queries, keyed on what a window shows; dropped whenever the board changes.
    @ObservationIgnored private let queries = QueryCache()

    init(app: AppModel, cacheDirectory: URL = BoardCache.defaultDirectory) {
        self.app = app
        self.cacheDirectory = cacheDirectory
    }

    var syncing: [String] { board?.syncing ?? [] }
    var columns: [Column] { board?.columns ?? [] }
    var isOffline: Bool { offlineSince != nil }

    func column(_ id: Int?) -> Column? { id.flatMap { id in columns.first { $0.id == id } } }

    // MARK: queries

    /// The cards a window shows for a status, after search, filters and sort. Memoized.
    func entries(columnId: Int?, search: String, filters: Set<FilterKey>, sort: SortKey) -> [Entry] {
        guard let board else { return [] }
        queries.sync(version: boardVersion)
        let key = QueryCache.Key(columnId: columnId, search: search, filters: filters, sort: sort)
        if let hit = queries.entries[key] { return hit }
        let base = LibraryLogic.entries(in: board, columnId: columnId)
        let result = LibraryLogic.sort(LibraryLogic.filter(base, search: search, filters: filters), by: sort)
        queries.entries[key] = result
        return result
    }

    /// Counts per status after search and filters (the sidebar). Memoized.
    func counts(search: String, filters: Set<FilterKey>) -> LibraryCounts {
        guard let board else { return LibraryCounts() }
        queries.sync(version: boardVersion)
        let key = QueryCache.CountKey(search: search, filters: filters)
        if let hit = queries.counts[key] { return hit }
        let result = LibraryLogic.counts(in: board, search: search, filters: filters)
        queries.counts[key] = result
        return result
    }

    func card(igdbId: Int) -> Entry? {
        for column in columns {
            if let card = column.cards.first(where: { $0.igdbId == igdbId }) { return Entry(card: card, column: column) }
        }
        return nil
    }

    private func card(id: Int) -> Card? {
        for column in columns {
            if let card = column.cards.first(where: { $0.id == id }) { return card }
        }
        return nil
    }

    /// Puts a board in place without a server (previews, tests).
    func install(_ board: Board) {
        self.board = board
        phase = .loaded
    }

    // MARK: loading

    /// Loads the board. Concurrent calls never overwrite newer state with older: each load takes a generation
    /// number and its result is dropped if anything newer (another load, a move) happened meanwhile. The work
    /// runs in its own task, so cancelling a pull-to-refresh does not abort the request.
    func load(_ mode: LoadMode = .manual) async {
        if mode == .background {
            if let running = backgroundLoad, running.generation == generation { await running.task.value; return }
            generation += 1
            let g = generation
            let task = Task { await self.run(.background, generation: g) }
            backgroundLoad = (g, task)
            await task.value
            if backgroundLoad?.generation == g { backgroundLoad = nil }
        } else {
            generation += 1
            let g = generation
            await Task { await self.run(mode, generation: g) }.value
        }
    }

    private func run(_ mode: LoadMode, generation g: Int) async {
        guard let api = app.api, let server = app.serverURL, let profile = app.profileId else { return }
        let key = BoardCache.key(server: server, profile: profile)
        if board == nil {
            let directory = cacheDirectory
            if let saved = await Task.detached(operation: { BoardCache.load(key: key, in: directory) }).value, g == generation, board == nil {
                board = saved.board
                updatedAt = saved.updated
                phase = .loaded
            } else if mode != .background {
                phase = .loading
            }
        }
        do {
            let data = try await api.boardData()
            let fresh = try await Task.detached { try APIClient.decode(Board.self, from: data) }.value
            guard g == generation else { return }
            board = fresh
            phase = .loaded
            offlineSince = nil
            updatedAt = .now
            let directory = cacheDirectory
            Task.detached(priority: .utility) { BoardCache.save(data, key: key, in: directory) }
            if mode != .background {
                // Integrations only drive a banner; failing to read them must not hide the library.
                integrations = try? await api.integrations()
                await probeAchievements(api, key: key)
            }
        } catch is CancellationError {
            return
        } catch {
            guard g == generation else { return }
            app.handle(error)
            if board == nil {
                loadError = error
                phase = .failed
            } else if error.isConnectionFailure {
                offlineSince = offlineSince ?? updatedAt ?? .now
            } else if mode != .background {
                actionError = error.userMessage
            }
        }
    }

    /// Whether the server has the achievements endpoints; asked once per server and profile.
    private func probeAchievements(_ api: APIClient, key: String) async {
        guard probedKey != key else { return }
        do {
            achievementsSupported = try await api.recentAchievements(limit: 1) != nil
            probedKey = key
        } catch {}
    }

    /// Starts the one poller (idempotent): while a store is syncing, or the server was unreachable, re-read the
    /// board every few seconds so the pill clears, new games appear and the offline banner goes away.
    func startPolling() {
        guard pollTask == nil else { return }
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(4))
                guard let self, !Task.isCancelled else { return }
                if self.board != nil, !self.syncing.isEmpty || self.isOffline { await self.load(.background) }
            }
        }
    }

    // MARK: moving

    /// Moves a card to the end of a status, or in front of `before`. Calls the server even when the card is
    /// not on the loaded board (a game opened from search or achievements).
    func move(cardId: Int, toColumn columnId: Int, before: Int? = nil) async {
        guard let api = app.api, before != cardId else { return }
        if before == nil, let current = columns.first(where: { $0.cards.contains { $0.id == cardId } }), current.id == columnId { return }
        do {
            let result = try await api.moveCard(id: cardId, toColumn: columnId, before: before)
            generation += 1 // a load that started before this move would bring back the old order
            if let card = result.card, board != nil {
                board = LibraryLogic.relocate(board!, card: card, toColumn: columnId, before: before)
            } else {
                await load(.background)
            }
        } catch {
            app.handle(error)
            actionError = error.userMessage
        }
    }

    // MARK: bulk moves and removal

    func showToast(_ message: String, undo: (@MainActor () async -> Void)? = nil) {
        let toast = Toast(message: message, undo: undo)
        self.toast = toast
        toastTask?.cancel()
        // Spoken, because a toast appears and goes without moving VoiceOver's focus; with VoiceOver on it stays until dismissed.
        UIAccessibility.post(notification: .announcement, argument: undo == nil ? message : "\(message). Undo is available.")
        toastTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(12))
            while !Task.isCancelled, UIAccessibility.isVoiceOverRunning { try? await Task.sleep(for: .seconds(2)) }
            if !Task.isCancelled, self?.toast?.id == toast.id { self?.toast = nil }
        }
    }

    func dismissToast() {
        toastTask?.cancel()
        toast = nil
    }

    /// Moves cards to the end of a status, in the order given, 500 per request, and offers an Undo that puts each
    /// card back where it was. Returns how many moved.
    @discardableResult
    func moveMany(cardIds: [Int], toColumn columnId: Int) async -> Int {
        guard let api = app.api, !cardIds.isEmpty else { return 0 }
        let targetName = column(columnId)?.name ?? "the new status"
        var batches: [[BulkMoveResult.Previous]] = []
        var moved = 0
        var failure: Error?
        for chunk in cardIds.chunked(into: APIClient.bulkLimit) {
            do {
                let result = try await api.moveCards(ids: chunk, toColumn: columnId)
                batches.append(result.previous)
                moved += chunk.count
                generation += 1
                if let cards = result.cards, let current = board {
                    board = LibraryLogic.relocate(current, cards: cards, toColumn: columnId)
                }
            } catch {
                failure = error
                break
            }
        }
        if let failure {
            app.handle(failure)
            actionError = moved > 0 ? "\(failure.userMessage) (\(moved) of \(cardIds.count) games were moved.)" : failure.userMessage
        }
        if moved > 0 {
            await load(.background)
            let done = batches
            showToast("Moved \(moved) \(moved == 1 ? "game" : "games") to \(targetName)") { [weak self] in await self?.undoMoves(done) }
        }
        return moved
    }

    /// Puts moved cards back, newest request first. Within one, highest old position first (docs/API.md), so the card
    /// that followed another is already back when the other is put before it; a follower that is no longer in
    /// that status means "at the end". The board is reloaded first, so followers are checked against the server's
    /// current state. A card that cannot be put back (the follower vanished meanwhile: 400, retried at the end;
    /// the card itself is gone: 404) does not stop the others; the count that failed is reported.
    func undoMoves(_ batches: [[BulkMoveResult.Previous]]) async {
        guard let api = app.api else { return }
        dismissToast()
        await load(.background)
        var working = board
        var total = 0, failed = 0
        var stop: Error?
        for batch in batches.reversed() {
            for item in batch.sorted(by: { $0.position > $1.position }) {
                total += 1
                if stop != nil { failed += 1; continue }
                let before = item.beforeCardId.flatMap { id in
                    working?.columns.first { $0.id == item.columnId }?.cards.contains { $0.id == id } == true ? id : nil
                }
                do {
                    let result: MoveResult
                    do { result = try await api.moveCard(id: item.cardId, toColumn: item.columnId, before: before) }
                    catch APIError.server(400, _) where before != nil {
                        result = try await api.moveCard(id: item.cardId, toColumn: item.columnId, before: nil)
                        if let card = result.card, let w = working { working = LibraryLogic.relocate(w, card: card, toColumn: item.columnId, before: nil) }
                        continue
                    }
                    if let card = result.card, let w = working { working = LibraryLogic.relocate(w, card: card, toColumn: item.columnId, before: before) }
                } catch APIError.notFound {
                    failed += 1
                } catch APIError.server(400, _) {
                    failed += 1
                } catch is CancellationError {
                    stop = CancellationError(); failed += 1
                } catch {
                    stop = error; failed += 1
                    app.handle(error)
                }
            }
        }
        generation += 1
        if let working { board = working }
        if failed > 0 {
            actionError = "\(failed) of \(total) \(total == 1 ? "game" : "games") couldn't be put back." + ((stop as? APIError).map { " \($0.userMessage)" } ?? "")
        }
        await load(.background)
    }

    /// What `remove` remembers about a card, to add it back.
    struct RemovedCard: Hashable, Sendable {
        let cardId: Int
        let igdbId: Int
        let columnId: Int
        /// Its place in its status (0 is first).
        let index: Int
        /// The card that followed it in its status, or nil when it was last.
        let beforeCardId: Int?
    }

    /// "Remove from library": deletes cards (and, on the server, keeps syncs from adding them back). Returns whether
    /// every card was removed. A toast offers Undo, which adds the games again (`POST /games`) and puts them back in place.
    @discardableResult
    func remove(cardIds: [Int]) async -> Bool {
        guard let api = app.api, !cardIds.isEmpty else { return false }
        var memory: [Int: RemovedCard] = [:]
        for column in columns {
            for (index, card) in column.cards.enumerated() where cardIds.contains(card.id) {
                memory[card.id] = RemovedCard(cardId: card.id, igdbId: card.igdbId, columnId: column.id, index: index,
                                              beforeCardId: column.cards.indices.contains(index + 1) ? column.cards[index + 1].id : nil)
            }
        }
        var removed: [Int] = []
        var failure: Error?
        for chunk in cardIds.chunked(into: APIClient.bulkLimit) {
            do {
                if chunk.count == 1 { try await api.removeCard(id: chunk[0]) } else { try await api.removeCards(ids: chunk) }
                removed += chunk
            } catch {
                failure = error
                break
            }
        }
        if !removed.isEmpty, var board {
            let gone = Set(removed)
            for c in board.columns.indices { board.columns[c].cards.removeAll { gone.contains($0.id) } }
            generation += 1
            self.board = board
            let undoable = removed.compactMap { memory[$0] }
            let message = "Removed \(removed.count) \(removed.count == 1 ? "game" : "games") from your library"
            if undoable.isEmpty {
                showToast(message)
            } else {
                showToast(message) { [weak self] in await self?.undoRemove(undoable) }
            }
        }
        if let failure {
            app.handle(failure)
            actionError = failure.userMessage
            await load(.background)
        }
        return failure == nil
    }

    /// Adds removed games back, highest old position first (a card's follower is then back before it, so it can go in
    /// front of it). Each is added into its old status, or without one (the server's default) when that status is gone
    /// (400), then moved in front of its old follower. A game that fails does not stop the others.
    func undoRemove(_ items: [RemovedCard]) async {
        guard let api = app.api else { return }
        dismissToast()
        await load(.background)
        var newIds: [Int: Int] = [:] // old card id -> the card created now
        var failed = 0
        var stop: Error?
        // Followers come later in their status, so process from the last card back to the first.
        let order = items.sorted { lhs, rhs in
            lhs.columnId == rhs.columnId ? lhs.index > rhs.index : lhs.columnId < rhs.columnId
        }
        for item in order {
            if stop != nil { failed += 1; continue }
            do {
                var restoredColumn = true
                let added: AddGameResponse
                do { added = try await api.addGame(igdbId: item.igdbId, columnId: item.columnId) }
                catch APIError.server(400, _) {
                    restoredColumn = false
                    added = try await api.addGame(igdbId: item.igdbId, columnId: nil)
                }
                guard let newId = added.cardId else { failed += 1; continue }
                newIds[item.cardId] = newId
                guard restoredColumn else { continue } // the status is gone: the game is in the default one
                let follower = item.beforeCardId.map { newIds[$0] ?? $0 }
                if let follower {
                    do { _ = try await api.moveCard(id: newId, toColumn: item.columnId, before: follower) }
                    catch APIError.server(400, _) { /* the follower is gone: the end is fine */ }
                }
            } catch is CancellationError {
                stop = CancellationError(); failed += 1
            } catch {
                failed += 1
                if error.isConnectionFailure || (error as? APIError) == .profileRequired || (error as? APIError) == .unsupported { stop = error; app.handle(error) }
            }
        }
        generation += 1
        if failed > 0 {
            actionError = "\(failed) of \(items.count) \(items.count == 1 ? "game" : "games") couldn't be added back." + ((stop as? APIError).map { " \($0.userMessage)" } ?? "")
        }
        await load(.background)
    }

    // MARK: editing cards

    private struct PendingEdit {
        var token = UUID()
        var task: Task<Void, Never>?
        var sendsRating = false, rating: Int?
        var sendsFinish = false, finish: String?
        /// The server's values before the first unconfirmed edit, to go back to on failure.
        var before: (rating: Int?, finish: String?)
    }
    private var pending: [Int: PendingEdit] = [:]

    func setRating(cardId: Int, _ rating: Int?) { edit(cardId) { $0.sendsRating = true; $0.rating = rating } }
    func setFinishDate(cardId: Int, _ day: String?) { edit(cardId) { $0.sendsFinish = true; $0.finish = day } }

    /// Applies the change to the board right away and sends it; a newer edit of the same card cancels the
    /// previous request (and carries its fields), and a failure restores the values from before.
    private func edit(_ id: Int, _ change: (inout PendingEdit) -> Void) {
        guard let api = app.api, let current = card(id: id) else { return }
        var edit = pending[id] ?? PendingEdit(before: (current.userRating, current.finishDate))
        edit.task?.cancel()
        edit.token = UUID()
        change(&edit)
        modify(id) {
            if edit.sendsRating { $0.userRating = edit.rating }
            if edit.sendsFinish { $0.finishDate = edit.finish }
        }
        let token = edit.token
        let snapshot = edit
        edit.task = Task { [weak self] in
            do {
                let result = try await api.updateCard(
                    id: id,
                    userRating: snapshot.sendsRating ? .some(snapshot.rating) : nil,
                    finishDate: snapshot.sendsFinish ? .some(snapshot.finish) : nil)
                guard let self, self.pending[id]?.token == token else { return }
                self.pending[id] = nil
                self.apply(result)
            } catch is CancellationError {
            } catch {
                guard let self, self.pending[id]?.token == token else { return }
                self.pending[id] = nil
                self.app.handle(error)
                self.modify(id) {
                    if snapshot.sendsRating { $0.userRating = snapshot.before.rating }
                    if snapshot.sendsFinish { $0.finishDate = snapshot.before.finish }
                }
                self.actionError = error.userMessage
            }
        }
        pending[id] = edit
    }

    private func modify(_ id: Int, _ change: (inout Card) -> Void) {
        guard var board else { return }
        for c in board.columns.indices {
            if let i = board.columns[c].cards.firstIndex(where: { $0.id == id }) { change(&board.columns[c].cards[i]) }
        }
        self.board = board
    }

    /// Reflects a server answer for a card on the board. Rating and finish date are left alone while an
    /// edit of them is still on its way.
    func apply(_ update: CardUpdateResult) {
        let editing = pending[update.id] != nil
        modify(update.id) {
            $0.notes = update.notes
            if !editing {
                $0.userRating = update.userRating
                $0.finishDate = update.finishDate
            }
        }
    }

    /// Saves notes; false (and `actionError` set) when the server refused.
    func saveNotes(cardId: Int, _ text: String) async -> Bool {
        guard let api = app.api else { return false }
        do {
            apply(try await api.updateCard(id: cardId, notes: .some(text)))
            return true
        } catch is CancellationError {
            return false
        } catch {
            app.handle(error)
            actionError = error.userMessage
            return false
        }
    }

    // MARK: adding games and managing statuses

    func addGame(igdbId: Int, columnId: Int?) async throws -> AddGameResponse {
        guard let api = app.api else { throw APIError.invalidURL }
        do {
            let response = try await api.addGame(igdbId: igdbId, columnId: columnId)
            await load(.background)
            return response
        } catch {
            app.handle(error)
            throw error
        }
    }

    func createStatus(name: String) async { await manage { try await $0.createColumn(name: name) } }
    func renameStatus(id: Int, name: String) async { await manage { try await $0.renameColumn(id: id, name: name) } }

    func deleteStatus(_ column: Column) async {
        guard column.cards.isEmpty else {
            actionError = "Move the games out of \(column.name) before deleting it."
            return
        }
        await manage { try await $0.deleteColumn(id: column.id) }
    }

    /// Applies the new order to the board right away; the server's order replaces it on the reload that follows.
    func reorderStatuses(_ ids: [Int]) async {
        if var board {
            let byId = Dictionary(uniqueKeysWithValues: board.columns.map { ($0.id, $0) })
            board.columns = ids.compactMap { byId[$0] }
            self.board = board
        }
        await manage { try await $0.reorderColumns(ids: ids) }
    }

    private func manage(_ call: (APIClient) async throws -> Void) async {
        guard let api = app.api else { return }
        do { try await call(api) } catch {
            app.handle(error)
            actionError = error.userMessage
        }
        generation += 1
        await load(.background)
    }

    // MARK: reset

    func reset() {
        generation += 1
        for edit in pending.values { edit.task?.cancel() }
        pending = [:]
        board = nil
        phase = .idle
        integrations = nil
        offlineSince = nil
        updatedAt = nil
        probedKey = nil
        achievementsSupported = true
        dismissToast()
    }
}

extension Error {
    /// The server could not be talked to (offline, blocked by iOS, down), as opposed to answering with an error.
    var isConnectionFailure: Bool {
        guard let api = self as? APIError else { return false }
        return api.isUnreachable || api == .insecureConnection
    }
}

/// Memo tables for `LibraryStore`'s queries; a class so reads inside a view body can fill it.
private final class QueryCache {
    struct Key: Hashable { let columnId: Int?; let search: String; let filters: Set<FilterKey>; let sort: SortKey }
    struct CountKey: Hashable { let search: String; let filters: Set<FilterKey> }

    var version = -1
    var entries: [Key: [Entry]] = [:]
    var counts: [CountKey: LibraryCounts] = [:]

    /// Drops everything when the board changed, and keeps the tables small when windows type many searches.
    func sync(version: Int) {
        if self.version != version || entries.count > 24 || counts.count > 24 {
            entries = [:]
            counts = [:]
            self.version = version
        }
    }
}

extension Array {
    func chunked(into size: Int) -> [[Element]] {
        guard size > 0 else { return [self] }
        return stride(from: 0, to: count, by: size).map { Array(self[$0..<Swift.min($0 + size, count)]) }
    }
}
