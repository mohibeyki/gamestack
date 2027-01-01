import Foundation
import Observation
import UIKit

@Observable @MainActor
final class LibraryStore {
    enum Phase: Equatable { case idle, loading, loaded, failed }

    enum LoadMode { case manual, background }

    private let app: AppModel
    private let cacheDirectory: URL
    private let widgetFeed = UpNextWidgetFeed()

    private(set) var board: Board? {
        didSet {
            boardVersion &+= 1
            refreshHomeLists()
            if board != nil { widgetFeed.update(queue: upNext.map(\.card)) }
        }
    }
    private(set) var upNext: [Entry] = []
    private(set) var outNow: [Entry] = []
    private(set) var onSale: [Entry] = []
    private(set) var savingUpNext = false
    @ObservationIgnored private var outNowIds: [Int] = []
    @ObservationIgnored private var onSaleIds: [Int] = []
    private(set) var playNext: [PlayNext.Option] = []
    private(set) var playNextVersion = 0
    @ObservationIgnored private var playNextAnswer: [PlayNext.Option] = []
    private(set) var boardVersion = 0
    private(set) var phase: Phase = .idle
    private(set) var loadError: Error?
    private(set) var integrations: IntegrationStatuses?
    private(set) var offlineSince: Date?
    private(set) var updatedAt: Date?
    var actionError: String?
    private(set) var toast: Toast?
    private var toastTask: Task<Void, Never>?

    struct Toast: Identifiable {
        let id = UUID()
        let message: String
        var undo: (@MainActor () async -> Void)?
    }

    private var generation = 0
    private var pollTask: Task<Void, Never>?

    @ObservationIgnored private let queries = QueryCache()

    init(app: AppModel, cacheDirectory: URL = BoardCache.defaultDirectory) {
        self.app = app
        self.cacheDirectory = cacheDirectory
    }

    var syncing: [String] { board?.syncing ?? [] }
    var columns: [Column] { board?.columns ?? [] }
    var isOffline: Bool { offlineSince != nil }

    func column(_ id: Int?) -> Column? { id.flatMap { id in columns.first { $0.id == id } } }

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

    func counts(search: String, filters: Set<FilterKey>) -> LibraryCounts {
        guard let board else { return LibraryCounts() }
        queries.sync(version: boardVersion)
        let key = QueryCache.CountKey(search: search, filters: filters)
        if let hit = queries.counts[key] { return hit }
        let result = LibraryLogic.counts(in: board, search: search, filters: filters)
        queries.counts[key] = result
        return result
    }

    func hiddenEntries(search: String, filters: Set<FilterKey>, sort: SortKey) -> [Entry] {
        guard let board else { return [] }
        queries.sync(version: boardVersion)
        let key = QueryCache.Key(columnId: nil, search: search, filters: filters, sort: sort, hidden: true)
        if let hit = queries.entries[key] { return hit }
        let result = LibraryLogic.sort(LibraryLogic.filter(LibraryLogic.hiddenEntries(in: board), search: search, filters: filters), by: sort)
        queries.entries[key] = result
        return result
    }

    var hasHidden: Bool { board?.hidden?.isEmpty == false }

    func hiddenCount(columnId: Int) -> Int { board?.hidden?.count { $0.columnId == columnId } ?? 0 }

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

    func install(_ board: Board) {
        self.board = board
        phase = .loaded
    }

    func load(_ mode: LoadMode = .manual) async {
        generation += 1
        let g = generation
        await Task { await self.run(mode, generation: g) }.value
    }

    private func run(_ mode: LoadMode, generation g: Int) async {
        guard let api = app.api else { return }
        let server = app.serverURL
        let key = BoardCache.key(server: server, user: app.userId, session: Debug.sessionToken)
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
                await loadWishlistSections(api)
                await loadPlayNext(api)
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

    func move(cardId: Int, toColumn columnId: Int, before: Int? = nil) async {
        guard let api = app.api, before != cardId else { return }
        let origin = columns.first { $0.cards.contains { $0.id == cardId } }
        if before == nil, origin?.id == columnId { return }
        let name = card(id: cardId)?.game.name
        let previous = origin.flatMap { origin in
            origin.cards.firstIndex { $0.id == cardId }.map { index in
                BulkMoveResult.Previous(cardId: cardId, columnId: origin.id, position: index,
                                        beforeCardId: origin.cards.indices.contains(index + 1) ? origin.cards[index + 1].id : nil)
            }
        }
        do {
            let result = try await api.moveCard(id: cardId, toColumn: columnId, before: before)
            if let card = result.card, let board, board.hidden?.contains(where: { $0.id == cardId }) != true {
                self.board = LibraryLogic.relocate(board, card: card, toColumn: columnId, before: before)
            } else {
                await load(.background)
            }
            if let previous, let name, previous.columnId != columnId {
                let stamped = result.finishDateSet ?? []
                showToast("Moved \(name) to \(column(columnId)?.name ?? "the new status")") { [weak self] in await self?.undoMoves([[previous]], clearingFinishDatesOf: stamped) }
            }
        } catch {
            app.handle(error)
            actionError = error.userMessage
        }
    }

    private func refreshHomeLists() {
        guard let board else {
            upNext = []
            outNow = []
            onSale = []
            playNext = []
            return
        }
        let entries = LibraryLogic.entries(in: board, columnId: nil)
        upNext = entries.filter { $0.card.upNextPosition != nil }.sorted { ($0.card.upNextPosition ?? 0) < ($1.card.upNextPosition ?? 0) }
        let byId = Dictionary(entries.map { ($0.card.id, $0) }, uniquingKeysWith: { first, _ in first })
        outNow = outNowIds.compactMap { byId[$0] }.filter(\.isWishlist)
        onSale = onSaleIds.compactMap { byId[$0] }.filter(\.isWishlist)
        playNext = Array(playNextAnswer.filter { option in byId[option.cardId].map(option.fits) ?? false }.prefix(PlayNext.homeLimit))
    }

    func refreshWishlistSections() async {
        guard let api = app.api else { return }
        await loadWishlistSections(api)
    }

    func refreshPlayNext() async {
        guard let api = app.api else { return }
        await loadPlayNext(api)
    }

    private func loadPlayNext(_ api: APIClient) async {
        playNextAnswer = (try? await api.playNext(PlayNext.Query()).options) ?? playNextAnswer
        refreshHomeLists()
    }

    func snooze(_ card: Card) async {
        await setSnoozed(card, true)
    }

    private func setSnoozed(_ card: Card, _ snoozed: Bool) async {
        guard let api = app.api else { return }
        do {
            if snoozed { try await api.snooze(cardId: card.id) } else { try await api.unsnooze(cardId: card.id) }
        } catch {
            app.handle(error)
            actionError = error.userMessage
            return
        }
        playNextVersion += 1
        if snoozed {
            showToast("\(card.game.name) is set aside for 30 days") { [weak self] in
                self?.dismissToast()
                await self?.setSnoozed(card, false)
            }
        }
        await loadPlayNext(api)
    }

    private func loadWishlistSections(_ api: APIClient) async {
        outNowIds = (try? await api.outNow().cards.map(\.id)) ?? outNowIds
        onSaleIds = (try? await api.onSale().cards.map(\.id)) ?? onSaleIds
        refreshHomeLists()
    }

    nonisolated static let upNextLimit = 5

    func setUpNext(_ ids: [Int]) async { await saveUpNext { _ in ids } }

    struct UpNextFull: LocalizedError {
        var errorDescription: String? { "Up Next is full (\(LibraryStore.upNextLimit) games)" }
    }

    func toggleUpNext(_ card: Card) async {
        await saveUpNext { api in
            let current = try await api.upNext().cards.map(\.id)
            guard card.upNextPosition == nil else { return current.filter { $0 != card.id } }
            return try LibraryStore.queue(card.id, after: current)
        }
    }

    func addToUpNext(_ card: Card) async {
        var before: [Int] = []
        let saved = await saveUpNext { api in
            before = try await api.upNext().cards.map(\.id)
            return try LibraryStore.queue(card.id, after: before)
        }
        guard saved else { return }
        showToast("Added \(card.game.name) to Up Next") { [weak self] in
            self?.dismissToast()
            await self?.setUpNext(before)
        }
    }

    private nonisolated static func queue(_ cardId: Int, after current: [Int]) throws -> [Int] {
        let others = current.filter { $0 != cardId }
        guard others.count < upNextLimit else { throw UpNextFull() }
        return others + [cardId]
    }

    @discardableResult
    private func saveUpNext(_ chooseIds: (APIClient) async throws -> [Int]) async -> Bool {
        guard let api = app.api, !savingUpNext else { return false }
        savingUpNext = true
        defer { savingUpNext = false }
        let ids: [Int]
        do { ids = try await chooseIds(api) } catch is CancellationError { return false } catch {
            app.handle(error)
            actionError = error.userMessage
            return false
        }
        if var board {
            for c in board.columns.indices {
                for i in board.columns[c].cards.indices {
                    board.columns[c].cards[i].upNextPosition = ids.firstIndex(of: board.columns[c].cards[i].id).map { $0 + 1 }
                }
            }
            self.board = board
        }
        var saved = true
        do {
            try await api.setUpNext(ids: ids)
        } catch {
            app.handle(error)
            actionError = error.userMessage
            saved = false
        }
        await load(.background)
        return saved
    }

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

    func showToast(_ message: String, undo: (@MainActor () async -> Void)? = nil) {
        let toast = Toast(message: message, undo: undo)
        self.toast = toast
        toastTask?.cancel()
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
                    _ = try await api.moveCard(id: item.cardId, toColumn: item.columnId, before: before, stampFinish: false)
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
        if stop == nil {
            for ids in stampedIds.filter(restored.contains).chunked(into: APIClient.bulkLimit) {
                do { try await api.clearFinishDates(ids: ids) } catch { datesKept += ids.count }
            }
        }
        var problems: [String] = []
        if failed > 0 {
            problems.append("\(failed) of \(total) \(total == 1 ? "game" : "games") couldn't be put back." + ((stop as? APIError).map { " \($0.userMessage)" } ?? ""))
        }
        if datesKept > 0 { problems.append("\(datesKept) finish \(datesKept == 1 ? "date" : "dates") couldn't be cleared.") }
        if !problems.isEmpty { actionError = problems.joined(separator: " ") }
        await load(.background)
    }

    struct RemovedCard: Hashable, Sendable {
        let cardId: Int
        let igdbId: Int
        let columnId: Int
        let index: Int
        let beforeCardId: Int?
    }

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

    func undoRemove(_ items: [RemovedCard]) async {
        guard let api = app.api else { return }
        dismissToast()
        await load(.background)
        var newIds: [Int: Int] = [:]
        var failed = 0
        var stop: Error?
        let order = items.sorted { lhs, rhs in
            lhs.columnId == rhs.columnId ? lhs.index > rhs.index : lhs.columnId < rhs.columnId
        }
        for item in order {
            if stop != nil { failed += 1; continue }
            do {
                var restoredColumn = true
                let added: AddGameResponse
                do { added = try await api.addGame(igdbId: item.igdbId, columnId: item.columnId, restore: true) }
                catch APIError.server(400, _) {
                    restoredColumn = false
                    added = try await api.addGame(igdbId: item.igdbId, columnId: nil, restore: true)
                }
                guard let newId = added.cardId else { failed += 1; continue }
                newIds[item.cardId] = newId
                guard restoredColumn else { continue }
                let follower = item.beforeCardId.map { newIds[$0] ?? $0 }
                if let follower { try await moveUnlessFollowerIsGone(newId, in: item.columnId, before: follower, api: api) }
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

    private var editChain: Task<Void, Never>?

    func setRating(cardId: Int, _ rating: Int?) { edit(cardId, rating: .some(rating)) }
    @discardableResult
    func setFinishDate(cardId: Int, _ day: String?) -> Task<Void, Never>? { edit(cardId, finishDate: .some(day)) }
    func setTarget(cardId: Int, _ target: String?) { edit(cardId, target: .some(target)) }
    func setTargetPrice(cardId: Int, _ cents: Int?) {
        guard let current = card(id: cardId), current.targetPriceCents != cents else { return }
        edit(cardId, targetPriceCents: .some(cents))
    }

    private func moveUnlessFollowerIsGone(_ cardId: Int, in columnId: Int, before follower: Int, api: APIClient) async throws {
        do { _ = try await api.moveCard(id: cardId, toColumn: columnId, before: follower, stampFinish: false) }
        catch APIError.server(400, _) {}
    }

    @discardableResult
    private func edit(_ id: Int, rating: Int?? = nil, finishDate: String?? = nil, target: String?? = nil, targetPriceCents: Int?? = nil) -> Task<Void, Never>? {
        guard let api = app.api, let current = card(id: id) else { return nil }
        let before = (rating: current.userRating, finishDate: current.finishDate, target: current.target, targetPriceCents: current.targetPriceCents)
        modify(id) {
            if let rating { $0.userRating = rating }
            if let finishDate { $0.finishDate = finishDate }
            if let target { $0.target = target }
            if let targetPriceCents { $0.targetPriceCents = targetPriceCents }
        }
        let previous = editChain
        let task = Task { [weak self] in
            await previous?.value
            do {
                let saved = try await api.updateCard(id: id, userRating: rating, finishDate: finishDate, target: target, targetPriceCents: targetPriceCents)
                if targetPriceCents != nil, let self {
                    modify(id) { $0.price = saved.price }
                    await loadWishlistSections(api)
                }
            } catch is CancellationError {
            } catch {
                guard let self else { return }
                app.handle(error)
                modify(id) {
                    if let rating, $0.userRating == rating { $0.userRating = before.rating }
                    if let finishDate, $0.finishDate == finishDate { $0.finishDate = before.finishDate }
                    if let target, $0.target == target { $0.target = before.target }
                    if let targetPriceCents, $0.targetPriceCents == targetPriceCents { $0.targetPriceCents = before.targetPriceCents }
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

    func apply(_ update: CardUpdateResult) {
        modify(update.id) { $0.notes = update.notes }
    }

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
        guard column.cards.isEmpty, hiddenCount(columnId: column.id) == 0 else {
            actionError = "Move the games out of \(column.name), hidden ones too, before deleting it."
            return
        }
        await manage { try await $0.deleteColumn(id: column.id) }
    }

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

    private(set) var dismissedNotices: Set<String> = []

    func dismissNotice(_ key: String) { dismissedNotices.insert(key) }

    func reset() {
        editChain?.cancel()
        editChain = nil
        board = nil
        playNextAnswer = []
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
    var isConnectionFailure: Bool {
        guard let api = self as? APIError else { return false }
        return api.isUnreachable || api == .insecureConnection
    }
}

private final class QueryCache {
    struct Key: Hashable { let columnId: Int?; let search: String; let filters: Set<FilterKey>; let sort: SortKey; var hidden = false }
    struct CountKey: Hashable { let search: String; let filters: Set<FilterKey> }

    var version = -1
    var entries: [Key: [Entry]] = [:]
    var counts: [CountKey: LibraryCounts] = [:]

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
