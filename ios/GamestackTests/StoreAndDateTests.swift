import Foundation
import Testing
@testable import Gamestack

struct DateParsingTests {
    private func seconds(_ text: String) -> Double? { DateParsing.date(text)?.timeIntervalSince1970 }

    @Test func naiveIsUTCWithOrWithoutFraction() {
        #expect(seconds("2026-11-25T02:51:07") == 1_795_575_067)
        #expect(seconds("2026-11-25T02:51:07.037487") == 1_795_575_067.037487)
        #expect(seconds("2026-11-25 02:51:07") == 1_795_575_067)
    }

    @Test func zoneAndOffsetForms() {
        #expect(seconds("2026-11-25T02:51:07Z") == 1_795_575_067)
        #expect(seconds("2026-11-25T02:51:07+00:00") == 1_795_575_067)
        #expect(seconds("2026-11-25T02:51:07.037487+00:00") == 1_795_575_067.037487)
        #expect(seconds("2026-11-25T02:51:07.5Z") == 1_795_575_067.5)
        #expect(seconds("2026-11-25T04:51:07+02:00") == 1_795_575_067)
        #expect(seconds("2026-11-24T21:51:07-0500") == 1_795_575_067)
    }

    @Test func rejectsGarbage() {
        for bad in ["", "garbage", "2026-13-01", "2026-11-25T25:00:00", "2026-11-25T02:51:07+", "2026-11-25T02:51:07.Z", "2026-11-25x"] {
            #expect(DateParsing.date(bad) == nil, "\(bad)")
        }
        #expect(DateParsing.date(nil) == nil)
    }

    @Test func dateOnlyIsTheLocalDayWestOfUTC() throws {
        let la = try #require(TimeZone(identifier: "America/Los_Angeles"))
        let date = try #require(DateParsing.date("2024-03-05", timeZone: la))
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = la
        #expect(calendar.dateComponents([.year, .month, .day, .hour], from: date) == DateComponents(year: 2024, month: 3, day: 5, hour: 0))
        // Round trip through the finish-date picker's string.
        #expect(DateParsing.dayString(date, timeZone: la) == "2024-03-05")
        let tokyo = try #require(TimeZone(identifier: "Asia/Tokyo"))
        #expect(DateParsing.dayString(try #require(DateParsing.date("2024-03-05", timeZone: tokyo)), timeZone: tokyo) == "2024-03-05")
    }

    @Test func recentSortParsesOncePerCardAndKeepsTies() {
        func entry(_ id: Int, _ last: String?) -> Entry {
            let store = StoreSource(platform: "Steam", appId: "1", lastPlayedAt: last)
            let card = Card(id: id, igdbId: id, position: id, notes: "", userRating: nil, finishDate: nil,
                            game: GameSummary(igdbId: id, name: "G\(id)"), stores: [store], dlc: [])
            return Entry(card: card, columnId: 1, columnName: "A")
        }
        let sorted = LibraryLogic.sort([entry(1, nil), entry(2, "2026-01-01T00:00:00+00:00"), entry(3, "2026-02-01T00:00:00Z"), entry(4, nil)], by: .recent)
        #expect(sorted.map(\.id) == [3, 2, 1, 4])
    }
}

struct ImageURLTests {
    @Test func bigCoversGetTheSharperSizeOnlyWhenNeeded() throws {
        let url = try #require(URL(string: "https://images.igdb.com/igdb/image/upload/t_cover_big/co1.jpg"))
        #expect(ServerURL.sharper(url, pixelWidth: 200) == url)
        #expect(ServerURL.sharper(url, pixelWidth: 360).absoluteString.contains("/t_cover_big_2x/"))
        let other = try #require(URL(string: "https://image.api.playstation.com/a.png"))
        #expect(ServerURL.sharper(other, pixelWidth: 500) == other)
    }

    @Test func pixelBucketsRoundUp() {
        #expect(ServerURL.pixelBucket(1) == 64)
        #expect(ServerURL.pixelBucket(65) == 128)
        #expect(ServerURL.pixelBucket(128) == 128)
    }
}

struct DestinationTests {
    @Test func storedFormRoundTrips() {
        for d: Destination in [.library(columnId: nil), .library(columnId: 12), .stats, .achievements, .sync, .settings] {
            #expect(Destination(stored: d.stored) == d)
        }
        #expect(Destination(stored: "nonsense") == nil)
    }
}

struct BoardCacheTests {
    @Test func roundTripsPerServerAndProfile() throws {
        let dir = URL.temporaryDirectory.appending(path: "gs-cache-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let a = BoardCache.key(server: URL(string: "http://a:1")!, profile: 1)
        #expect(a != BoardCache.key(server: URL(string: "http://a:1")!, profile: 2))
        #expect(a != BoardCache.key(server: URL(string: "http://b:1")!, profile: 1))
        #expect(BoardCache.load(key: a, in: dir) == nil)
        BoardCache.save(try fixture("board"), key: a, in: dir)
        let loaded = try #require(BoardCache.load(key: a, in: dir))
        #expect(loaded.board.columns.count == 7)
        #expect(abs(loaded.updated.timeIntervalSinceNow) < 60)
    }
}

struct RelocateTests {
    private func card(_ id: Int) -> Card {
        Card(id: id, igdbId: id, position: id, notes: "", userRating: nil, finishDate: nil,
             game: GameSummary(igdbId: id, name: "G\(id)"), stores: [], dlc: [])
    }

    private var board: Board {
        Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1), card(2), card(3)]),
                        Column(id: 2, name: "B", position: 2, cards: [card(4)])], syncing: nil)
    }

    private func ids(_ board: Board) -> [[Int]] { board.columns.map { $0.cards.map(\.id) } }

    @Test func movesToEndOrBeforeACard() {
        #expect(ids(LibraryLogic.relocate(board, card: card(1), toColumn: 2, before: nil)) == [[2, 3], [4, 1]])
        #expect(ids(LibraryLogic.relocate(board, card: card(1), toColumn: 2, before: 4)) == [[2, 3], [1, 4]])
    }

    @Test func reordersWithinAStatus() {
        #expect(ids(LibraryLogic.relocate(board, card: card(3), toColumn: 1, before: 1)) == [[3, 1, 2], [4]])
        #expect(ids(LibraryLogic.relocate(board, card: card(1), toColumn: 1, before: nil)) == [[2, 3, 1], [4]])
    }

    @Test func cardNotOnTheBoardIsInserted() {
        #expect(ids(LibraryLogic.relocate(board, card: card(9), toColumn: 2, before: nil)) == [[1, 2, 3], [4, 9]])
    }
}

/// Answers every request from a closure, so the store can run against a pretend server.
final class StubProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: (@Sendable (URLRequest) -> (Int, String))?
    nonisolated(unsafe) static var requests: [String] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (status, body) = Self.handler?(request) ?? (500, "{}")
        Self.requests.append("\(request.httpMethod ?? "") \(request.url?.path ?? "")")
        if status == 0 { // a transport failure
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
            return
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor @Suite(.serialized)
struct LibraryStoreTests {
    private func makeStore() throws -> (LibraryStore, URL) {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        let defaults = try #require(UserDefaults(suiteName: "gs-test-\(UUID().uuidString)"))
        defaults.set("http://stub:1", forKey: "serverURL")
        defaults.set(1, forKey: "profileId")
        let dir = URL.temporaryDirectory.appending(path: "gs-store-\(UUID().uuidString)")
        let app = AppModel(defaults: defaults, session: URLSession(configuration: config))
        return (LibraryStore(app: app, cacheDirectory: dir), dir)
    }

    private func card(_ id: Int, rating: Int? = nil) -> Card {
        Card(id: id, igdbId: id, position: id, notes: "", userRating: rating, finishDate: nil,
             game: GameSummary(igdbId: id, name: "G\(id)"), stores: [], dlc: [])
    }

    private var board: Board {
        Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1), card(2)]),
                        Column(id: 2, name: "B", position: 2, cards: [card(3)])], syncing: nil)
    }

    @Test func queriesAreMemoizedUntilTheBoardChanges() throws {
        let (store, _) = try makeStore()
        store.install(board)
        let first = store.entries(columnId: nil, search: "", filters: [], sort: .manual)
        #expect(first.map(\.id) == [1, 2, 3])
        #expect(store.entries(columnId: 2, search: "", filters: [], sort: .manual).map(\.id) == [3])
        #expect(store.entries(columnId: nil, search: "g2", filters: [], sort: .title).map(\.id) == [2])
        #expect(store.counts(search: "", filters: []) == LibraryCounts(all: 3, byColumn: [1: 2, 2: 1]))
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1)])], syncing: nil))
        #expect(store.entries(columnId: nil, search: "", filters: [], sort: .manual).map(\.id) == [1])
        #expect(store.counts(search: "", filters: []).all == 1)
    }

    @Test func moveUsesTheCardTheServerReturnsWithoutReloading() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.requests = []
        StubProtocol.handler = { request in
            guard request.url?.path.hasSuffix("/move") == true else { return (500, "{}") }
            let body = #"{"ok":true,"card_id":1,"column_id":2,"position":1024,"card":{"id":1,"igdb_id":1,"position":1024,"notes":"n","user_rating":null,"finish_date":null,"game":{"igdb_id":1,"name":"G1"},"stores":[],"dlc":[]}}"#
            return (200, body)
        }
        await store.move(cardId: 1, toColumn: 2, before: 3)
        #expect(store.columns.map { $0.cards.map(\.id) } == [[2], [1, 3]])
        #expect(store.card(igdbId: 1)?.card.notes == "n")
        #expect(StubProtocol.requests == ["PATCH /api/v1/cards/1/move"])
    }

    @Test func moveWithoutCardFieldFallsBackToReload() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.requests = []
        StubProtocol.handler = { request in
            request.url?.path.hasSuffix("/move") == true ? (200, #"{"ok":true}"#) : (200, #"{"columns":[{"id":2,"name":"B","position":1,"cards":[]}]}"#)
        }
        await store.move(cardId: 1, toColumn: 2)
        #expect(StubProtocol.requests.contains("GET /api/v1/board"))
        #expect(store.columns.map(\.id) == [2])
    }

    @Test func moveCallsTheServerForACardNotOnTheBoard() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.requests = []
        StubProtocol.handler = { _ in (200, #"{"ok":true}"#) }
        await store.move(cardId: 99, toColumn: 1)
        #expect(StubProtocol.requests.first == "PATCH /api/v1/cards/99/move")
    }

    @Test func failedRatingEditIsRevertedAndReported() async throws {
        let (store, _) = try makeStore()
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1, rating: 2)])], syncing: nil))
        StubProtocol.handler = { _ in (500, #"{"detail":"boom"}"#) }
        store.setRating(cardId: 1, 5)
        #expect(store.card(igdbId: 1)?.card.userRating == 5) // optimistic
        for _ in 0..<50 where store.actionError == nil { try await Task.sleep(for: .milliseconds(50)) }
        #expect(store.card(igdbId: 1)?.card.userRating == 2)
        #expect(store.actionError == "boom")
    }

    @Test func unreachableServerKeepsTheBoardAndShowsTheOfflineBanner() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.handler = { _ in (0, "") }
        await store.load(.manual)
        #expect(store.board != nil)
        #expect(store.isOffline)
        #expect(store.actionError == nil)
    }

    @Test func serverErrorOnManualRefreshIsReported() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.handler = { _ in (500, #"{"detail":"down"}"#) }
        await store.load(.manual)
        #expect(store.board != nil && store.actionError == "down" && !store.isOffline)
    }

    @Test func savedBoardShowsWhenOffline() async throws {
        let (store, dir) = try makeStore()
        let key = BoardCache.key(server: URL(string: "http://stub:1")!, profile: 1)
        BoardCache.save(try fixture("board"), key: key, in: dir)
        StubProtocol.handler = { _ in (0, "") }
        await store.load()
        #expect(store.columns.count == 7)
        #expect(store.isOffline)
        #expect(store.phase == .loaded)
    }

    @Test func moveResultWithoutCardDecodes() throws {
        let result = try APIClient.decode(MoveResult.self, from: Data(#"{"ok":true,"card_id":1,"column_id":2,"position":1024}"#.utf8))
        #expect(result.card == nil)
    }
}

@Suite struct CardUpdateBodyTests {
    @Test func clearingAFieldSendsNullInsteadOfDroppingTheKey() throws {
        let body = APIClient.cardUpdateBody(userRating: .some(nil), finishDate: .some(nil))
        #expect(Set(body.keys) == ["user_rating", "finish_date"])
        let client = APIClient(baseURL: URL(string: "http://x")!, profileId: 1)
        let json = try JSONSerialization.jsonObject(with: client.json(body)) as? [String: Any]
        #expect(json?["user_rating"] is NSNull)
        #expect(json?["finish_date"] is NSNull)
    }

    @Test func untouchedFieldsAreNotSent() {
        #expect(APIClient.cardUpdateBody(notes: "hi").keys.sorted() == ["notes"])
        #expect(APIClient.cardUpdateBody(userRating: 4)["user_rating"] as? Int == 4)
        #expect(APIClient.cardUpdateBody().isEmpty)
    }
}
