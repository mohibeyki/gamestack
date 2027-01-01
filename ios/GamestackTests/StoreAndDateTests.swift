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
        for bad in ["", "garbage", "2026-13-01", "2026-11-25T02:51:07+", "2026-11-25T02:51:07.Z", "2026-11-25x"] {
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
        #expect(DateParsing.dayString(date, timeZone: la) == "2024-03-05")
        let tokyo = try #require(TimeZone(identifier: "Asia/Tokyo"))
        #expect(DateParsing.dayString(try #require(DateParsing.date("2024-03-05", timeZone: tokyo)), timeZone: tokyo) == "2024-03-05")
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
}

struct DestinationTests {
    @Test func storedFormRoundTrips() {
        for d: Destination in [.library(columnId: nil), .library(columnId: 12), .stats, .progress, .achievements, .sync, .account, .settings] {
            #expect(Destination(stored: d.stored) == d)
        }
        #expect(Destination(stored: "nonsense") == nil)
    }
}

struct BoardCacheTests {
    @Test func roundTripsPerServerAndUser() throws {
        let dir = URL.temporaryDirectory.appending(path: "gs-cache-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let a = BoardCache.key(server: URL(string: "http://a:1")!, user: 1)
        #expect(a != BoardCache.key(server: URL(string: "http://a:1")!, user: 2))
        #expect(a != BoardCache.key(server: URL(string: "http://a:1")!, user: nil))
        #expect(a != BoardCache.key(server: URL(string: "http://b:1")!, user: 1))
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

final class StubProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: (@Sendable (URLRequest) -> (Int, String))?
    nonisolated(unsafe) static var requests: [String] = []
    nonisolated(unsafe) static var bodies: [String] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (status, body) = Self.handler?(request) ?? (500, "{}")
        Self.requests.append("\(request.httpMethod ?? "") \(request.url?.path ?? "")")
        Self.bodies.append(Self.body(of: request))
        if status == 0 {
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
            return
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    static func body(of request: URLRequest) -> String {
        if let data = request.httpBody { return String(decoding: data, as: UTF8.self) }
        guard let stream = request.httpBodyStream else { return "" }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let n = stream.read(&buffer, maxLength: buffer.count)
            if n <= 0 { break }
            data.append(buffer, count: n)
        }
        return String(decoding: data, as: UTF8.self)
    }
}

@MainActor @Suite(.serialized)
struct LibraryStoreTests {
    private func makeStore() throws -> (LibraryStore, URL) {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        let defaults = try #require(UserDefaults(suiteName: "gs-test-\(UUID().uuidString)"))
        defaults.set("http://localhost:1", forKey: "serverURL")
        let dir = URL.temporaryDirectory.appending(path: "gs-store-\(UUID().uuidString)")
        let app = AppModel(defaults: defaults, session: URLSession(configuration: config), tokens: MemoryTokenStore())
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

    private static let suggestion = #"{"round":0,"has_more":false,"stores":[],"playing_status":null,"skip_status":null,"options":[{"method":"wild","label":"Wild card","reason":"r","details":"d","card_id":1,"igdb_id":1,"name":"G1","cover_url":null,"status":"A","stores":[],"hours_played":null,"hours_to_beat":null,"early_access":false}]}"#

    @Test func homeDropsASuggestionThatWasMovedOrQueued() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        let suggestion = Self.suggestion
        StubProtocol.handler = { _ in (200, suggestion) }
        await store.refreshPlayNext()
        #expect(store.playNext.map(\.cardId) == [1])
        store.install(LibraryLogic.relocate(board, card: card(1), toColumn: 2, before: nil))
        #expect(store.playNext.isEmpty)
        var queued = card(1)
        queued.upNextPosition = 1
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [queued])], syncing: nil))
        #expect(store.playNext.isEmpty)
        store.install(board)
        #expect(store.playNext.map(\.cardId) == [1])
    }

    @Test func undoOfNotNowAsksForHomeSuggestionsAgain() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        let suggestion = Self.suggestion
        StubProtocol.requests = []
        StubProtocol.handler = { request in request.httpMethod == "GET" ? (200, suggestion) : (204, "") }
        await store.snooze(card(1))
        await store.toast?.undo?()
        #expect(StubProtocol.requests == ["PUT /api/v1/play-next/1/snooze", "GET /api/v1/play-next", "DELETE /api/v1/play-next/1/snooze", "GET /api/v1/play-next"])
        #expect(store.playNext.map(\.cardId) == [1])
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
        await store.move(cardId: 99, toColumn: 2)
        #expect(StubProtocol.requests.first == "PATCH /api/v1/cards/99/move")
        #expect(StubProtocol.requests.contains("GET /api/v1/board"))
        #expect(store.columns.map(\.id) == [2])
    }

    @Test func hidingSendsOneCardOrAListAndReloads() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.requests = []
        StubProtocol.bodies = []
        StubProtocol.handler = { request in
            request.url?.path == "/api/v1/board" ? (200, #"{"columns":[{"id":1,"name":"A","position":1,"cards":[]}],"hidden":[]}"#) : (200, #"{"ok":true}"#)
        }
        #expect(await store.setHidden([card(1)], true) == 1)
        #expect(await store.setHidden([card(1), card(2)], false) == 2)
        #expect(StubProtocol.requests == ["PATCH /api/v1/cards/1", "GET /api/v1/board", "POST /api/v1/cards/hidden", "GET /api/v1/board"])
        #expect(StubProtocol.bodies[0].contains(#""hidden":true"#))
        #expect(StubProtocol.bodies[2].contains(#""card_ids":[1,2]"#) && StubProtocol.bodies[2].contains(#""hidden":false"#))
        #expect(store.toast?.message == "Unhid 2 games")
    }

    @Test func hiddenGamesStayOutOfTheColumnsButCanBeOpened() throws {
        let (store, _) = try makeStore()
        let hidden = HiddenCard(card: card(7), columnId: 1)
        store.install(Board(columns: board.columns, hidden: [hidden], syncing: nil))
        #expect(store.entries(columnId: nil, search: "", filters: [], sort: .manual).map(\.id) == [1, 2, 3])
        #expect(store.hiddenEntries(search: "", filters: [], sort: .manual).map(\.id) == [7])
        #expect(store.hiddenEntries(search: "", filters: [], sort: .manual).first?.columnName == "A")
        #expect(store.counts(search: "", filters: []).hidden == 1)
        #expect(store.hasHidden)
        #expect(store.card(igdbId: 7)?.card.hidden == true)
    }

    @Test func failedRatingEditIsRevertedAndReported() async throws {
        let (store, _) = try makeStore()
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1, rating: 2)])], syncing: nil))
        StubProtocol.handler = { _ in (500, #"{"detail":"boom"}"#) }
        store.setRating(cardId: 1, 5)
        #expect(store.card(igdbId: 1)?.card.userRating == 5)
        for _ in 0..<50 where store.actionError == nil { try await Task.sleep(for: .milliseconds(50)) }
        #expect(store.card(igdbId: 1)?.card.userRating == 2)
        #expect(store.actionError == "boom")
    }

    @Test func targetIsSetOptimisticallyAndSentAsNullWhenCleared() async throws {
        let (store, _) = try makeStore()
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1)])], syncing: nil))
        StubProtocol.bodies = []
        StubProtocol.handler = { _ in (200, #"{"id":1,"notes":"","user_rating":null,"finish_date":null,"target":"beat"}"#) }
        store.setTarget(cardId: 1, "beat")
        #expect(store.card(igdbId: 1)?.card.target == "beat")
        for _ in 0..<50 where StubProtocol.bodies.isEmpty { try await Task.sleep(for: .milliseconds(50)) }
        #expect(StubProtocol.bodies.first?.contains("beat") == true)
        store.setTarget(cardId: 1, nil)
        #expect(store.card(igdbId: 1)?.card.target == nil)
        for _ in 0..<50 where StubProtocol.bodies.count < 2 { try await Task.sleep(for: .milliseconds(50)) }
        #expect(StubProtocol.bodies.last?.contains("\"target\":null") == true)
    }

    @Test func failedTargetEditIsReverted() async throws {
        let (store, _) = try makeStore()
        var start = card(1)
        start.target = "beat"
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [start])], syncing: nil))
        StubProtocol.handler = { _ in (500, #"{"detail":"boom"}"#) }
        store.setTarget(cardId: 1, "complete")
        #expect(store.card(igdbId: 1)?.card.target == "complete")
        for _ in 0..<50 where store.actionError == nil { try await Task.sleep(for: .milliseconds(50)) }
        #expect(store.card(igdbId: 1)?.card.target == "beat")
        #expect(store.actionError == "boom")
    }

    @Test func twoQuickRatingsAreSentInOrder() async throws {
        let (store, _) = try makeStore()
        store.install(Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1, rating: 2)])], syncing: nil))
        StubProtocol.requests = []
        StubProtocol.bodies = []
        StubProtocol.handler = { _ in (200, #"{"id":1,"notes":"","user_rating":null,"finish_date":null}"#) }
        store.setRating(cardId: 1, 3)
        store.setRating(cardId: 1, 4)
        #expect(store.card(igdbId: 1)?.card.userRating == 4)
        for _ in 0..<50 where StubProtocol.requests.count < 2 { try await Task.sleep(for: .milliseconds(50)) }
        #expect(StubProtocol.requests == ["PATCH /api/v1/cards/1", "PATCH /api/v1/cards/1"])
        #expect(StubProtocol.bodies.map { $0.contains("3") } == [true, false])
        #expect(StubProtocol.bodies.map { $0.contains("4") } == [false, true])
        #expect(store.card(igdbId: 1)?.card.userRating == 4)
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
        let key = BoardCache.key(server: URL(string: "http://localhost:1")!, user: nil)
        BoardCache.save(try fixture("board"), key: key, in: dir)
        StubProtocol.handler = { _ in (0, "") }
        await store.load()
        #expect(store.columns.count == 7)
        #expect(store.isOffline)
        #expect(store.phase == .loaded)
    }

    private func makeApp(token: String?, rememberedUser: Int? = nil) throws -> AppModel {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        let defaults = try #require(UserDefaults(suiteName: "gs-test-\(UUID().uuidString)"))
        defaults.set("http://localhost:1", forKey: "serverURL")
        if let rememberedUser { defaults.set(rememberedUser, forKey: "userId"); defaults.set(true, forKey: "wasReady") }
        let tokens = MemoryTokenStore(token.map { [URL(string: "http://localhost:1")!: $0] } ?? [:])
        return AppModel(defaults: defaults, session: URLSession(configuration: config), tokens: tokens)
    }

    @Test func serverWithoutSignInIsReadyAtOnce() async throws {
        let app = try makeApp(token: nil)
        StubProtocol.handler = { _ in (200, #"{"auth":"none","providers":[]}"#) }
        await app.refreshSession()
        #expect(app.authState == .ready(nil))
    }

    @Test func accountsWithoutTokenOfferTheProviders() async throws {
        let app = try makeApp(token: nil)
        StubProtocol.handler = { _ in (200, #"{"auth":"accounts","providers":["discord","steam"],"signup":"open"}"#) }
        await app.refreshSession()
        #expect(app.authState == .signedOut(providers: ["discord", "steam"]))
    }

    @Test func tokenShowsTheUserAndIsSentAsBearer() async throws {
        let app = try makeApp(token: "abc")
        let me = String(decoding: try fixture("auth_me"), as: UTF8.self)
        StubProtocol.handler = { request in
            request.url?.path == "/api/auth/me" && request.value(forHTTPHeaderField: "Authorization") == "Bearer abc"
                ? (200, me) : (200, #"{"auth":"accounts","providers":["steam"]}"#)
        }
        await app.refreshSession()
        #expect(app.user?.displayName == "Ada")
        #expect(app.userId == 3)
    }

    @Test func expiredTokenIsDroppedAndSignInReturns() async throws {
        let app = try makeApp(token: "old")
        StubProtocol.handler = { request in
            request.url?.path == "/api/auth/me" ? (401, #"{"detail":"Sign in required"}"#) : (200, #"{"auth":"accounts","providers":["steam"]}"#)
        }
        await app.refreshSession()
        #expect(app.authState == .signedOut(providers: ["steam"]))
        #expect(app.sessionToken == nil)
    }

    @Test func serverErrorAfterSignInKeepsTheLibraryOpenAndSaysSo() async throws {
        let app = try makeApp(token: "abc")
        let me = String(decoding: try fixture("auth_me"), as: UTF8.self)
        StubProtocol.handler = { request in request.url?.path == "/api/auth/me" ? (200, me) : (200, #"{"auth":"accounts","providers":["steam"]}"#) }
        await app.refreshSession()
        StubProtocol.handler = { _ in (503, #"{"detail":"busy"}"#) }
        await app.refreshSession()
        #expect(app.user?.id == 3)
        #expect(app.refreshError == "busy")
    }

    @Test func openingOfflineAsksAgainOnceTheServerAnswers() async throws {
        let app = try makeApp(token: "abc", rememberedUser: 3)
        StubProtocol.handler = { _ in (0, "") }
        await app.refreshSession()
        #expect(app.needsSessionRefresh && app.userId == 3)
        let me = String(decoding: try fixture("auth_me"), as: UTF8.self)
        StubProtocol.handler = { request in request.url?.path == "/api/auth/me" ? (200, me) : (200, #"{"auth":"accounts","providers":["steam"]}"#) }
        await app.refreshSession()
        #expect(!app.needsSessionRefresh && app.user?.id == 3)
    }

    @Test func exchangingTheCodeStoresTheToken() async throws {
        let app = try makeApp(token: nil)
        StubProtocol.handler = { request in
            switch request.url?.path {
            case "/api/auth/native/exchange": (200, #"{"token":"fresh"}"#)
            case "/api/auth/me": (200, String(decoding: (try? fixture("auth_me")) ?? Data(), as: UTF8.self))
            default: (200, #"{"auth":"accounts","providers":["steam"]}"#)
            }
        }
        try await app.signIn(withCode: "one-time")
        #expect(app.sessionToken == "fresh")
        #expect(app.user?.id == 3)
    }

    private nonisolated static func cardJSON(_ id: Int) -> String {
        #"{"id":\#(id),"igdb_id":\#(id),"position":1,"notes":"","user_rating":null,"finish_date":null,"game":{"igdb_id":\#(id),"name":"G\#(id)"},"stores":[],"dlc":[]}"#
    }

    private var bigBoard: Board {
        Board(columns: [Column(id: 1, name: "A", position: 1, cards: [card(1), card(2), card(3), card(4)]),
                        Column(id: 2, name: "B", position: 2, cards: [card(5)])], syncing: nil)
    }

    @Test func bulkMoveAppendsInOrderAndUndoPutsEachCardBackBeforeItsFollower() async throws {
        let (store, _) = try makeStore()
        store.install(bigBoard)
        StubProtocol.requests = []
        StubProtocol.bodies = []
        let afterMove = #"{"columns":[{"id":1,"name":"A","position":1,"cards":[\#(Self.cardJSON(2)),\#(Self.cardJSON(4))]},{"id":2,"name":"B","position":2,"cards":[\#(Self.cardJSON(5)),\#(Self.cardJSON(1)),\#(Self.cardJSON(3))]}]}"#
        StubProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/v1/cards/move" {
                return (200, #"{"ok":true,"column_id":2,"previous":[{"card_id":1,"column_id":1,"position":1,"before_card_id":2},{"card_id":3,"column_id":1,"position":3,"before_card_id":4}],"cards":[\#(Self.cardJSON(1)),\#(Self.cardJSON(3))]}"#)
            }
            if path == "/api/v1/board" { return (200, afterMove) }
            if path.hasSuffix("/move") { return (200, #"{"ok":true,"card":\#(Self.cardJSON(Int(path.split(separator: "/")[3]) ?? 0))}"#) }
            return (500, "{}")
        }
        let moved = await store.moveMany(cardIds: [1, 3], toColumn: 2)
        #expect(moved == 2)
        #expect(StubProtocol.requests.first == "POST /api/v1/cards/move")
        let sent = try #require(try JSONSerialization.jsonObject(with: Data(StubProtocol.bodies[0].utf8)) as? [String: Any])
        #expect(sent["card_ids"] as? [Int] == [1, 3])
        #expect(sent["target_column_id"] as? Int == 2)
        #expect(store.columns.map { $0.cards.map(\.id) } == [[2, 4], [5, 1, 3]])
        let toast = try #require(store.toast)
        #expect(toast.message == "Moved 2 games to B")
        let undo = try #require(toast.undo)

        StubProtocol.requests = []
        StubProtocol.bodies = []
        await undo()
        let moves = StubProtocol.requests.enumerated().filter { $0.element.hasPrefix("PATCH") }
        #expect(moves.map(\.element) == ["PATCH /api/v1/cards/3/move", "PATCH /api/v1/cards/1/move"])
        let bodies = try moves.map { try #require(try JSONSerialization.jsonObject(with: Data(StubProtocol.bodies[$0.offset].utf8)) as? [String: Any]) }
        #expect(bodies.map(Self.positionKeys) == [["target_column_id": 1, "before_card_id": 4], ["target_column_id": 1, "before_card_id": 2]])
        #expect(bodies.allSatisfy { $0["today"] as? String == DateParsing.dayString(.now) })
        #expect(bodies.allSatisfy { $0["stamp_finish"] as? Bool == false })
        #expect(store.toast == nil)
    }

    private static func positionKeys(_ body: [String: Any]) -> [String: Int] { body.filter { $0.key != "today" && $0.key != "stamp_finish" }.compactMapValues { $0 as? Int } }

    @Test func bulkMoveSendsAtMostFiveHundredPerRequest() async throws {
        let (store, _) = try makeStore()
        store.install(bigBoard)
        let ids = Array(100..<1101)
        StubProtocol.requests = []
        StubProtocol.handler = { request in
            if request.url?.path == "/api/v1/cards/move" {
                let sent = (try? JSONSerialization.jsonObject(with: Data(StubProtocol.body(of: request).utf8)) as? [String: Any])?["card_ids"] as? [Int] ?? []
                let previous = sent.map { #"{"card_id":\#($0),"column_id":1,"position":\#($0),"before_card_id":null}"# }.joined(separator: ",")
                return (200, #"{"ok":true,"column_id":2,"previous":[\#(previous)]}"#)
            }
            return (200, #"{"columns":[]}"#)
        }
        #expect(await store.moveMany(cardIds: ids, toColumn: 2) == 1001)
        #expect(StubProtocol.requests.filter { $0 == "POST /api/v1/cards/move" }.count == 3)
    }

    @Test func removeDropsCardsFromTheBoardAndSaysSo() async throws {
        let (store, _) = try makeStore()
        store.install(bigBoard)
        StubProtocol.requests = []
        StubProtocol.handler = { _ in (204, "") }
        #expect(await store.remove(cardIds: [2, 5]))
        #expect(StubProtocol.requests == ["POST /api/v1/cards/delete"])
        #expect(store.columns.map { $0.cards.map(\.id) } == [[1, 3, 4], []])
        #expect(store.toast?.message == "Removed 2 games from your library")
        #expect(await store.remove(cardIds: [1]))
        #expect(StubProtocol.requests.last == "DELETE /api/v1/cards/1")
    }

    @Test func undoClearsOnlyTheDatesOfCardsItPutBackInOneCallAndNeverStampsAgain() async throws {
        let (store, _) = try makeStore()
        store.install(bigBoard)
        StubProtocol.requests = []
        StubProtocol.bodies = []
        StubProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/v1/board" { return (200, #"{"columns":[]}"#) }
            if path == "/api/v1/cards/clear-finish-date" { return (200, #"{"ok":true,"card_ids":[1,2]}"#) }
            return (200, #"{"ok":true,"card":\#(Self.cardJSON(1))}"#)
        }
        await store.undoMoves([[.init(cardId: 1, columnId: 1, position: 1, beforeCardId: nil)]], clearingFinishDatesOf: [1, 2])
        let move = try #require(StubProtocol.requests.firstIndex { $0 == "PATCH /api/v1/cards/1/move" })
        let moveBody = try #require(try JSONSerialization.jsonObject(with: Data(StubProtocol.bodies[move].utf8)) as? [String: Any])
        #expect(moveBody["stamp_finish"] as? Bool == false)
        #expect(StubProtocol.requests.filter { $0 == "POST /api/v1/cards/clear-finish-date" }.count == 1)
        let clear = try #require(StubProtocol.requests.firstIndex { $0 == "POST /api/v1/cards/clear-finish-date" })
        let clearBody = try #require(try JSONSerialization.jsonObject(with: Data(StubProtocol.bodies[clear].utf8)) as? [String: Any])
        #expect(clearBody["card_ids"] as? [Int] == [1])
    }

    @Test func singleMoveIntoAnotherStatusOffersUndoThatClearsTheStampedDate() async throws {
        let (store, _) = try makeStore()
        store.install(board)
        StubProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/v1/board" { return (200, #"{"columns":[]}"#) }
            if path == "/api/v1/cards/clear-finish-date" { return (200, #"{"ok":true,"card_ids":[1]}"#) }
            return (200, #"{"ok":true,"finish_date_set":[1],"card":\#(Self.cardJSON(1))}"#)
        }
        await store.move(cardId: 1, toColumn: 2)
        let undo = try #require(store.toast?.undo)
        StubProtocol.requests = []
        await undo()
        #expect(StubProtocol.requests.contains("POST /api/v1/cards/clear-finish-date"))
    }

    @Test func undoReloadsTheBoardFirstAndKeepsGoingAfterAFailure() async throws {
        let (store, _) = try makeStore()
        store.install(bigBoard)
        StubProtocol.requests = []
        StubProtocol.bodies = []
        let reloaded = #"{"columns":[{"id":1,"name":"A","position":1,"cards":[\#(Self.cardJSON(4))]},{"id":2,"name":"B","position":2,"cards":[\#(Self.cardJSON(1)),\#(Self.cardJSON(2)),\#(Self.cardJSON(3))]}]}"#
        StubProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/v1/board" { return (200, reloaded) }
            if path == "/api/v1/cards/3/move" { return (404, #"{"detail":"Card not found"}"#) }
            if path == "/api/v1/cards/2/move" {
                return (400, #"{"detail":"before card not in column"}"#)
            }
            return (200, #"{"ok":true,"card":\#(Self.cardJSON(1))}"#)
        }
        await store.undoMoves([[.init(cardId: 1, columnId: 1, position: 1, beforeCardId: 2),
                                .init(cardId: 2, columnId: 1, position: 2, beforeCardId: 4),
                                .init(cardId: 3, columnId: 1, position: 3, beforeCardId: 4)]])
        #expect(StubProtocol.requests.first == "GET /api/v1/board")
        let moves = StubProtocol.requests.filter { $0.hasPrefix("PATCH") }
        #expect(moves == ["PATCH /api/v1/cards/3/move", "PATCH /api/v1/cards/2/move", "PATCH /api/v1/cards/1/move"])
        #expect(store.actionError == "2 of 3 games couldn't be put back.")
        let patch = try #require(StubProtocol.requests.firstIndex { $0 == "PATCH /api/v1/cards/1/move" })
        let body = try #require(try JSONSerialization.jsonObject(with: Data(StubProtocol.bodies[patch].utf8)) as? [String: Any])
        #expect(Self.positionKeys(body) == ["target_column_id": 1])
    }

    @Test func removeOffersUndoThatAddsTheGamesBackInPlace() async throws {
        let (store, _) = try makeStore()
        store.install(bigBoard)
        StubProtocol.handler = { _ in (204, "") }
        #expect(await store.remove(cardIds: [2, 3]))
        let undo = try #require(store.toast?.undo)

        StubProtocol.requests = []
        StubProtocol.bodies = []
        StubProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/v1/board" { return (200, #"{"columns":[]}"#) }
            if path == "/api/v1/games" {
                let created = 101 + StubProtocol.requests.filter { $0 == "POST /api/v1/games" }.count
                let sent = (try? JSONSerialization.jsonObject(with: Data(StubProtocol.body(of: request).utf8)) as? [String: Any]) ?? [:]
                if sent["igdb_id"] as? Int == 3, sent["column_id"] as? Int != nil { return (400, #"{"detail":"Unknown column"}"#) }
                return (201, #"{"game":{"igdb_id":1,"name":"G"},"card_id":\#(created),"is_dlc":false}"#)
            }
            return (200, #"{"ok":true}"#)
        }
        await undo()
        let posts = StubProtocol.requests.indices.filter { StubProtocol.requests[$0] == "POST /api/v1/games" }
        #expect(posts.count == 3)
        #expect(posts.allSatisfy { StubProtocol.bodies[$0].contains("\"restore\":true") })
        #expect(StubProtocol.bodies[posts[0]].contains("\"igdb_id\":3"))
        #expect(StubProtocol.bodies[posts[1]].contains("\"igdb_id\":3") && StubProtocol.bodies[posts[1]].contains("null"))
        #expect(StubProtocol.bodies[posts[2]].contains("\"igdb_id\":2"))
        let moves = StubProtocol.requests.indices.filter { StubProtocol.requests[$0].hasPrefix("PATCH") }
        #expect(moves.map { StubProtocol.requests[$0] } == ["PATCH /api/v1/cards/103/move"])
        let body = try #require(try JSONSerialization.jsonObject(with: Data(StubProtocol.bodies[moves[0]].utf8)) as? [String: Any])
        #expect(Self.positionKeys(body) == ["target_column_id": 1, "before_card_id": 102])
        #expect(store.actionError == nil)
        #expect(store.toast == nil)
    }

    @Test func removeOnAnOlderServerKeepsTheBoardAndExplains() async throws {
        for (status, body) in [(405, #"{"detail":"Method Not Allowed"}"#), (404, #"{"detail":"Not Found"}"#)] {
            let (store, _) = try makeStore()
            store.install(bigBoard)
            StubProtocol.handler = { request in request.url?.path == "/api/v1/board" ? (200, #"{"columns":[]}"#) : (status, body) }
            #expect(await store.remove(cardIds: [1, 2]) == false)
            #expect(store.actionError == APIError.unsupported.userMessage)
            #expect(store.toast == nil)
        }
    }
}

@Suite struct PriceTextTests {
    @Test func targetPriceAcceptsEitherDecimalMarkAndNothingElse() {
        #expect(PriceText.cents("6.24") == 624)
        #expect(PriceText.cents(" 19,99 ") == 1999)
        #expect(PriceText.cents("5") == 500)
        #expect(PriceText.cents("") == nil)
        #expect(PriceText.cents("0") == nil)
        #expect(PriceText.cents("-3") == nil)
        #expect(PriceText.cents("1,299") == 129_900)
        #expect(PriceText.cents("1,299.50") == 129_950)
        #expect(PriceText.cents("1.299,50") == nil)
        #expect(PriceText.field(624) == "6.24")
        #expect(PriceText.field(nil) == "")
    }

    @Test func summaryNamesTheOldPriceAndTheEndDayOnlyWhenKnown() throws {
        var price = SteamPrice(final: "$6.24", original: "$24.99", discountPct: 75, endsAt: "2027-01-04T18:00:00+00:00",
                               onSale: true, lowestSeen: false, url: "https://store.steampowered.com/app/1/")
        let utc = try #require(TimeZone(identifier: "UTC"))
        #expect(PriceText.summary(price, timeZone: utc) == "$6.24, was $24.99, ends Jan 4")
        price.original = nil
        price.endsAt = nil
        #expect(PriceText.summary(price, timeZone: utc) == "$6.24")
    }

    @Test func aSaleThatEndedShowsNoDiscount() throws {
        let price = SteamPrice(final: "$6.24", original: "$24.99", discountPct: 75, endsAt: "2027-01-04T18:00:00+00:00",
                               onSale: true, lowestSeen: true, url: "https://store.steampowered.com/app/1/")
        let end = try #require(DateParsing.date(price.endsAt))
        #expect(price.current(at: end.addingTimeInterval(-1)) == price)
        let ended = price.current(at: end)
        #expect(ended.discountPct == 0 && ended.original == nil && ended.endsAt == nil)
        #expect(!ended.onSale && !ended.lowestSeen)
    }

    @Test func clearingTheTargetPriceSendsNull() {
        let body = APIClient.cardUpdateBody(targetPriceCents: .some(nil))
        #expect(body.keys.sorted() == ["target_price_cents"])
    }
}

@Suite struct CardUpdateBodyTests {
    @Test func clearingSendsNullAndUntouchedFieldsAreNotSent() throws {
        let body = APIClient.cardUpdateBody(userRating: .some(nil), finishDate: .some(nil))
        #expect(Set(body.keys) == ["user_rating", "finish_date"])
        let client = APIClient(baseURL: URL(string: "http://x")!)
        let json = try JSONSerialization.jsonObject(with: client.json(body)) as? [String: Any]
        #expect(json?["user_rating"] is NSNull)
        #expect(json?["finish_date"] is NSNull)
        #expect(APIClient.cardUpdateBody(notes: "hi").keys.sorted() == ["notes"])
        #expect(APIClient.cardUpdateBody(userRating: 4)["user_rating"] as? Int == 4)
        #expect(APIClient.cardUpdateBody().isEmpty)
    }
}
