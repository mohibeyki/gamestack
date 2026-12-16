import Foundation
import Observation
import UIKit

/// The signed-in user's board, shared by every window: loading (with an on-disk copy for instant and offline
/// launches), the single poller, and the edits that change a card. Per-window state (search, filters, sort,
/// destination) lives in `WindowState` and the views.
@Observable @MainActor
final class LibraryStore {
    enum Phase: Equatable { case idle, loading, loaded, failed }

    /// How a load was asked for. Only the board is re-read in the background; the integrations are
    /// fetched on the first and manual loads.
    enum LoadMode { case manual, background }

    private let app: AppModel
    private let cacheDirectory: URL
    private let widgetFeed = UpNextWidgetFeed()

    private(set) var board: Board? {
        didSet {
            boardVersion &+= 1
            if let board { widgetFeed.update(queue: Self.upNextCards(in: board)) }
        }
    }
    private(set) var boardVersion = 0
    private(set) var phase: Phase = .idle
    /// Why the first load failed (set with `phase == .failed`).
    private(set) var loadError: Error?
    private(set) var integrations: IntegrationStatuses?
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
    /// Counts the loads started; only the newest may apply its result.
    private var generation = 0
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

    /// Hidden games after search, filters and sort. Memoized.
    func hiddenEntries(search: String, filters: Set<FilterKey>, sort: SortKey) -> [Entry] {
        guard let board else { return [] }
        queries.sync(version: boardVersion)
        let key = QueryCache.Key(columnId: nil, search: search, filters: filters, sort: sort, hidden: true)
        if let hit = queries.entries[key] { return hit }
        let result = LibraryLogic.sort(LibraryLogic.filter(LibraryLogic.hiddenEntries(in: board), search: search, filters: filters), by: sort)
        queries.entries[key] = result
        return result
    }

    /// The Library lists a Hidden entry while any game is hidden (whatever the search says).
    var hasHidden: Bool { board?.hidden?.isEmpty == false }

    func card(igdbId: Int) -> Entry? {
        board.flatMap { board in
            LibraryLogic.entries(in: board, columnId: nil).first { $0.card.igdbId == igdbId }
                ?? LibraryLogic.hiddenEntries(in: board).first { $0.card.igdbId == igdbId }
        }
    }

    private func card(id: Int) -> Card? {
        board.flatMap { board in
            board.columns.lazy.flatMap(\.cards).first { $0.id == id } ?? board.hidden?.first { $0.id == id }?.card
        }
    }

    /// Puts a board in place without a server (previews, tests).
    func install(_ board: Board) {
        self.board = board
        phase = .loaded
    }

    // MARK: loading

    /// Loads the board. A result is applied only if its load is the newest one started and the board has not
    /// changed since the fetch began (a move, an edit, a reset), so an older answer never brings back old state.
    /// The work runs in its own task, so cancelling a pull-to-refresh does not abort the request.
    func load(_ mode: LoadMode = .manual) async {
        generation += 1
        let g = generation
        await Task { await self.run(mode, generation: g) }.value
    }

    private func run(_ mode: LoadMode, generation g: Int) async {
        guard let api = app.api else { return }
        let server = app.serverURL
        let key = BoardCache.key(server: server, user: app.userId)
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
        let version = boardVersion
        let isCurrent = { g == self.generation && version == self.boardVersion }
        do {
            let data = try await api.boardData()
            let fresh = try await Task.detached { try APIClient.decode(Board.self, from: data) }.value
            guard isCurrent() else { return }
            board = fresh
            phase = .loaded
            offlineSince = nil
            updatedAt = .now
            let directory = cacheDirectory
            Task.detached(priority: .utility) { BoardCache.save(data, key: key, in: directory) }
            if mode != .background {
                await loadOutNow(api)
                // Integrations only drive a banner; failing to read them must not hide the library.
                integrations = try? await api.integrations()
            }
        } catch is CancellationError {
            return
        } catch {
            guard isCurrent() else { return }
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
            // A hidden card is in no column's list, so it must not be put into one.
            if let card = result.card, let board, board.hidden?.contains(where: { $0.id == cardId }) != true {
                self.board = LibraryLogic.relocate(board, card: card, toColumn: columnId, before: before)
            } else {
                await load(.background)
            }
        } catch {
            app.handle(error)
            actionError = error.userMessage
        }
    }

    // MARK: Out now

    private var outNowIds: [Int] = []

    /// The Wishlist games released in the last two weeks, newest first, as read when the board last loaded.
    var outNow: [Entry] {
        let entries = Dictionary(LibraryLogic.entries(in: board ?? Board(columns: [], syncing: nil), columnId: nil).map { ($0.card.id, $0) },
                                 uniquingKeysWith: { first, _ in first })
        return outNowIds.compactMap { entries[$0] }
    }

    private func loadOutNow(_ api: APIClient) async {
        outNowIds = (try? await api.outNow().cards.map(\.id)) ?? outNowIds
    }

    // MARK: Up Next

    static let upNextLimit = 5

    /// The pinned games, in queue order.
    var upNext: [Entry] {
        LibraryLogic.entries(in: board ?? Board(columns: [], syncing: nil), columnId: nil)
            .filter { $0.card.upNextPosition != nil }
            .sorted { ($0.card.upNextPosition ?? 0) < ($1.card.upNextPosition ?? 0) }
    }

    private static func upNextCards(in board: Board) -> [Card] {
        board.columns.flatMap(\.cards)
            .filter { $0.upNextPosition != nil }
            .sorted { ($0.upNextPosition ?? 0) < ($1.upNextPosition ?? 0) }
    }

    /// Shows `ids` as the queue at once, then sends it; the board is read again afterwards (which also undoes the change when the server refused it).
    func setUpNext(_ ids: [Int]) async {
        guard let api = app.api else { return }
        if var board {
            for c in board.columns.indices {
                for i in board.columns[c].cards.indices {
                    board.columns[c].cards[i].upNextPosition = ids.firstIndex(of: board.columns[c].cards[i].id).map { $0 + 1 }
                }
            }
            self.board = board
        }
        do {
            try await api.setUpNext(ids: ids)
        } catch {
            app.handle(error)
            actionError = error.userMessage
        }
        await load(.background)
    }

    func toggleUpNext(_ card: Card) async {
        let ids = upNext.map(\.id).filter { $0 != card.id }
        await setUpNext(card.upNextPosition == nil ? ids + [card.id] : ids)
    }

    // MARK: hiding

    /// Hides or unhides cards (a hidden game keeps its status), 500 per request, and offers an Undo that does the
    /// reverse. Returns how many changed.
    @discardableResult
    func setHidden(_ cards: [Card], _ hidden: Bool) async -> Int {
        guard let api = app.api, !cards.isEmpty else { return 0 }
        var done = 0
        for chunk in cards.map(\.id).chunked(into: APIClient.bulkLimit) {
            do {
                try await api.setHidden(ids: chunk, hidden)
                done += chunk.count
            } catch {
                app.handle(error)
                actionError = error.userMessage
                break
            }
        }
        await load(.background)
        guard done > 0 else { return 0 }
        let changed = Array(cards.prefix(done))
        let what = changed.count == 1 ? changed[0].game.name : "\(changed.count) games"
        showToast("\(hidden ? "Hid" : "Unhid") \(what)") { [weak self] in
            self?.dismissToast()
            await self?.setHidden(changed, !hidden)
        }
        return done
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
        var stampedIds: [Int] = []
        var moved = 0
        var failure: Error?
        for chunk in cardIds.chunked(into: APIClient.bulkLimit) {
            do {
                let result = try await api.moveCards(ids: chunk, toColumn: columnId)
                batches.append(result.previous)
                stampedIds += result.finishDateSet ?? []
                moved += chunk.count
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
            let done = batches, stamped = stampedIds
            showToast("Moved \(moved) \(moved == 1 ? "game" : "games") to \(targetName)") { [weak self] in await self?.undoMoves(done, clearingFinishDatesOf: stamped) }
        }
        return moved
    }

    /// Puts moved cards back, newest request first. Within one, highest old position first (docs/API.md), so the card
    /// that followed another is already back when the other is put before it; a follower that is not (back) in that
    /// status means "at the end". The board is reloaded first, so followers are checked against the server's current
    /// state. A card that cannot be put back (its follower vanished meanwhile: 400; the card itself is gone: 404) does
    /// not stop the others; the count that failed is reported.
    /// It also clears the finish dates the moves set, so the cards count as unfinished again.
    func undoMoves(_ batches: [[BulkMoveResult.Previous]], clearingFinishDatesOf stampedIds: [Int] = []) async {
        guard let api = app.api else { return }
        dismissToast()
        await load(.background)
        var restored: Set<Int> = []
        var total = 0, failed = 0
        var stop: Error?
        for batch in batches.reversed() {
            for item in batch.sorted(by: { $0.position > $1.position }) {
                total += 1
                if stop != nil { failed += 1; continue }
                let before = item.beforeCardId.flatMap { follower in
                    restored.contains(follower) || column(item.columnId)?.cards.contains { $0.id == follower } == true ? follower : nil
                }
                do {
                    _ = try await api.moveCard(id: item.cardId, toColumn: item.columnId, before: before)
                    restored.insert(item.cardId)
                } catch {
                    failed += 1
                    if error is CancellationError || error.isConnectionFailure || (error as? APIError)?.isSignInRequired == true || (error as? APIError) == .unsupported {
                        stop = error
                        app.handle(error)
                    }
                }
            }
        }
        var datesKept = 0
        for id in stampedIds where stop == nil {
            do { _ = try await api.updateCard(id: id, finishDate: .some(nil)) } catch { datesKept += 1 }
        }
        if datesKept > 0 { actionError = "\(datesKept) finish \(datesKept == 1 ? "date" : "dates") couldn't be cleared." }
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
                if error.isConnectionFailure || (error as? APIError)?.isSignInRequired == true || (error as? APIError) == .unsupported { stop = error; app.handle(error) }
            }
        }
        if failed > 0 {
            actionError = "\(failed) of \(items.count) \(items.count == 1 ? "game" : "games") couldn't be added back." + ((stop as? APIError).map { " \($0.userMessage)" } ?? "")
        }
        await load(.background)
    }

    // MARK: editing cards

    /// The last rating or finish-date request; the next one waits for it, so they reach the server in order.
    private var editChain: Task<Void, Never>?

    func setRating(cardId: Int, _ rating: Int?) { edit(cardId, rating: .some(rating)) }
    /// The returned task ends when the request has been sent (or failed), for callers that reload afterwards.
    @discardableResult
    func setFinishDate(cardId: Int, _ day: String?) -> Task<Void, Never>? { edit(cardId, finishDate: .some(day)) }
    func setTarget(cardId: Int, _ target: String?) { edit(cardId, target: .some(target)) }

    /// Changes the card on the board right away and sends the change after any earlier one. A failure puts this
    /// call's own previous values back, unless a newer edit has changed them since, and reports the error.
    @discardableResult
    private func edit(_ id: Int, rating: Int?? = nil, finishDate: String?? = nil, target: String?? = nil) -> Task<Void, Never>? {
        guard let api = app.api, let current = card(id: id) else { return nil }
        let before = (rating: current.userRating, finishDate: current.finishDate, target: current.target)
        modify(id) {
            if let rating { $0.userRating = rating }
            if let finishDate { $0.finishDate = finishDate }
            if let target { $0.target = target }
        }
        let previous = editChain
        let task = Task { [weak self] in
            await previous?.value
            do {
                _ = try await api.updateCard(id: id, userRating: rating, finishDate: finishDate, target: target)
            } catch is CancellationError {
            } catch {
                guard let self else { return }
                app.handle(error)
                modify(id) {
                    if let rating, $0.userRating == rating { $0.userRating = before.rating }
                    if let finishDate, $0.finishDate == finishDate { $0.finishDate = before.finishDate }
                    if let target, $0.target == target { $0.target = before.target }
                }
                actionError = error.userMessage
            }
        }
        editChain = task
        return task
    }

    private func modify(_ id: Int, _ change: (inout Card) -> Void) {
        guard var board else { return }
        for c in board.columns.indices {
            if let i = board.columns[c].cards.firstIndex(where: { $0.id == id }) { change(&board.columns[c].cards[i]) }
        }
        if let i = board.hidden?.firstIndex(where: { $0.id == id }), let hidden = board.hidden?[i] {
            var card = hidden.card
            change(&card)
            board.hidden?[i] = HiddenCard(card: card, columnId: hidden.columnId)
        }
        self.board = board
    }

    /// Reflects a saved note on the board.
    func apply(_ update: CardUpdateResult) {
        modify(update.id) { $0.notes = update.notes }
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
        await load(.background)
    }

    // MARK: reconnect notices

    /// The reconnect notices (by store key) the user closed; they come back on the next launch, as on the web.
    private(set) var dismissedNotices: Set<String> = []

    func dismissNotice(_ key: String) { dismissedNotices.insert(key) }

    // MARK: reset

    func reset() {
        editChain?.cancel()
        editChain = nil
        board = nil
        widgetFeed.clear()
        phase = .idle
        integrations = nil
        offlineSince = nil
        updatedAt = nil
        dismissedNotices = []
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
    struct Key: Hashable { let columnId: Int?; let search: String; let filters: Set<FilterKey>; let sort: SortKey; var hidden = false }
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
