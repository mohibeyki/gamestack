import Foundation
import Observation

/// The profile's board plus the search and filter state that the sidebar counts depend on.
@Observable @MainActor
final class LibraryStore {
    enum Phase: Equatable { case idle, loading, loaded, failed(String, unreachable: Bool) }

    private let app: AppModel
    private(set) var board: Board?
    private(set) var phase: Phase = .idle
    private(set) var integrations: IntegrationStatuses?
    /// False once the server answers 404 for the achievements endpoints (an older server): the UI hides them.
    private(set) var achievementsSupported = true
    var search = ""
    var filters: Set<FilterKey> = []
    /// Shown in an alert when an action (move, save) fails.
    var actionError: String?

    init(app: AppModel) { self.app = app }

    var syncing: [String] { board?.syncing ?? [] }
    var columns: [Column] { board?.columns ?? [] }

    func column(_ id: Int?) -> Column? { id.flatMap { id in columns.first { $0.id == id } } }

    var counts: (all: Int, byColumn: [Int: Int]) {
        guard let board else { return (0, [:]) }
        return LibraryLogic.counts(in: board, search: search, filters: filters)
    }

    /// Loads the board. A background reload (polling, pull to refresh) keeps what is on screen on failure.
    func load(background: Bool = false) async {
        guard let api = app.api else { return }
        if board == nil && !background { phase = .loading }
        do {
            board = try await api.board()
            phase = .loaded
            // Integrations only drive a banner; failing to read them must not hide the library.
            integrations = try? await api.integrations()
            do { achievementsSupported = try await api.recentAchievements(limit: 1) != nil } catch {}
        } catch is CancellationError {
            return
        } catch {
            app.handle(error)
            if board == nil || !background {
                if board == nil { phase = .failed(error.userMessage, unreachable: (error as? APIError)?.isUnreachable ?? false) }
                else { actionError = error.userMessage }
            }
        }
    }

    /// While a store is syncing, re-read the board every few seconds so the pill clears and new games appear.
    func pollWhileSyncing() async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(4))
            if Task.isCancelled { return }
            if !syncing.isEmpty { await load(background: true) }
        }
    }

    func move(cardId: Int, to column: Column) async {
        guard let api = app.api else { return }
        guard let origin = board?.columns.first(where: { $0.cards.contains { $0.id == cardId } }), origin.id != column.id else { return }
        do {
            try await api.moveCard(id: cardId, toColumn: column.id)
            await load(background: true)
        } catch {
            app.handle(error)
            actionError = error.userMessage
        }
    }

    /// Reflects an edit made on the detail screen without refetching the board.
    func apply(_ update: CardUpdateResult) {
        guard var board else { return }
        for c in board.columns.indices {
            if let i = board.columns[c].cards.firstIndex(where: { $0.id == update.id }) {
                board.columns[c].cards[i].notes = update.notes
                board.columns[c].cards[i].userRating = update.userRating
                board.columns[c].cards[i].finishDate = update.finishDate
            }
        }
        self.board = board
    }

    func card(igdbId: Int) -> Entry? {
        for column in columns {
            if let card = column.cards.first(where: { $0.igdbId == igdbId }) { return Entry(card: card, column: column) }
        }
        return nil
    }

    func reset() {
        board = nil
        phase = .idle
        integrations = nil
        search = ""
        filters = []
    }
}
