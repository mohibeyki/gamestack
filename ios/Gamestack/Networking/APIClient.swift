import CoreGraphics
import Foundation

enum APIError: LocalizedError, Equatable {
    case unreachable(String)
    case signInRequired(server: URL)
    case notFound(String)
    case server(status: Int, message: String)
    case decoding(String)
    case invalidURL
    case insecureConnection
    case httpsRequired
    case unsupported

    var errorDescription: String? {
        switch self {
        case .unreachable: "Can't reach your Gamestack server. Check that you're on the right network and the server is running."
        case .signInRequired: "Sign in to continue."
        case .notFound(let message): message
        case .server(_, let message): message
        case .decoding: "The server sent a response this app doesn't understand. Is the app up to date?"
        case .invalidURL: "That server address doesn't look right."
        case .unsupported: "Your Gamestack server is too old for this yet. Update the server, then try again."
        case .httpsRequired: "Use an address that starts with https://."
        case .insecureConnection: "iOS blocked this plain HTTP connection. Use an https:// address for the server, or a private network address."
        }
    }

    var isSignInRequired: Bool { if case .signInRequired = self { return true } else { return false } }

    var isUnreachable: Bool { if case .unreachable = self { return true } else { return false } }
}

enum ServerURL {
    static let production = URL(string: "https://gamestack.biook.me")!

    #if DEBUG
    static let allowsLocalHTTP = true
    #else
    static let allowsLocalHTTP = false
    #endif

    static func validate(_ input: String, allowsLocalHTTP: Bool = ServerURL.allowsLocalHTTP) throws -> URL {
        guard let url = normalize(input) else { throw APIError.invalidURL }
        guard url.scheme == "https" || (allowsLocalHTTP && isLocalNetwork(url.host)) else { throw APIError.httpsRequired }
        return url
    }

    static func isLocalNetwork(_ host: String?) -> Bool {
        guard let host = host?.lowercased() else { return false }
        if host == "localhost" || host == "::1" || host.hasSuffix(".local") { return true }
        let octets = host.split(separator: ".").compactMap { Int($0) }
        guard octets.count == 4, host.split(separator: ".").count == 4 else { return false }
        switch (octets[0], octets[1]) {
        case (127, _), (10, _), (192, 168), (169, 254): return true
        case (172, 16...31): return true
        default: return false
        }
    }

    static func normalize(_ input: String) -> URL? {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !text.contains(" ") else { return nil }
        if !text.lowercased().hasPrefix("http://") && !text.lowercased().hasPrefix("https://") {
            if text.contains("://") { return nil }
            let host = URLComponents(string: "//" + text)?.host
            text = (isLocalNetwork(host) ? "http://" : "https://") + text
        }
        guard var parts = URLComponents(string: text), let host = parts.host, !host.isEmpty,
              parts.scheme == "http" || parts.scheme == "https" else { return nil }
        parts.query = nil
        parts.fragment = nil
        var path = parts.path
        while path.hasSuffix("/") { path.removeLast() }
        parts.path = path
        return parts.url
    }

    static func image(_ raw: String?, large: Bool = true) -> URL? {
        guard var text = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
        if text.hasPrefix("//") { text = "https:" + text }
        else if text.hasPrefix("http://") && text.contains("igdb.com") { text = "https://" + text.dropFirst(7) }
        if large { text = text.replacingOccurrences(of: "t_thumb", with: "t_cover_big") }
        return URL(string: text)
    }

    static func sharper(_ url: URL, pixelWidth: Int) -> URL {
        guard pixelWidth > 227, url.absoluteString.contains("/t_cover_big/") else { return url }
        return URL(string: url.absoluteString.replacingOccurrences(of: "/t_cover_big/", with: "/t_cover_big_2x/")) ?? url
    }

    static func pixelBucket(_ pixels: CGFloat) -> Int { max(64, Int((pixels / 64).rounded(.up)) * 64) }
}

enum AppSession {
    static let shared = make(urlCache: URLCache(memoryCapacity: 64 << 20, diskCapacity: 512 << 20))
    static let api = make(urlCache: nil)

    private static func make(urlCache: URLCache?) -> URLSession {
        let config = URLSessionConfiguration.default
        config.urlCache = urlCache
        config.requestCachePolicy = .useProtocolCachePolicy
        config.waitsForConnectivity = false
        config.httpShouldSetCookies = false
        config.httpCookieAcceptPolicy = .never
        return URLSession(configuration: config)
    }
}

struct APIClient: Sendable {
    let baseURL: URL
    var sessionToken: String?
    var session: URLSession = AppSession.api

    private static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    static func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        do { return try decoder.decode(type, from: data) }
        catch { throw APIError.decoding(String(describing: error)) }
    }

    static let defaultTimeout: TimeInterval = 20
    static let syncStepTimeout: TimeInterval = 310

    func makeRequest(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil, timeout: TimeInterval = defaultTimeout) throws -> URLRequest {
        guard var parts = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else { throw APIError.invalidURL }
        let basePath = parts.percentEncodedPath
        parts.percentEncodedPath = basePath + path
        if !query.isEmpty { parts.queryItems = query }
        guard let url = parts.url else { throw APIError.invalidURL }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let sessionToken { request.setValue("Bearer \(sessionToken)", forHTTPHeaderField: "Authorization") }
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    @discardableResult
    fileprivate func send(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil, timeout: TimeInterval = defaultTimeout) async throws -> Data {
        let request = try makeRequest(method, path, query: query, body: body, timeout: timeout)
        let data: Data
        let response: URLResponse
        do { (data, response) = try await session.data(for: request) }
        catch is CancellationError { throw CancellationError() }
        catch let error as URLError where error.code == .cancelled { throw CancellationError() }
        catch let error as URLError where error.code == .appTransportSecurityRequiresSecureConnection { throw APIError.insecureConnection }
        catch { throw APIError.unreachable(error.localizedDescription) }
        guard let http = response as? HTTPURLResponse else { throw APIError.unreachable("No HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let message = Self.detail(from: data) ?? HTTPURLResponse.localizedString(forStatusCode: http.statusCode).capitalized
            switch http.statusCode {
            case 401: throw APIError.signInRequired(server: baseURL)
            case 404: throw APIError.notFound(message)
            default: throw APIError.server(status: http.statusCode, message: message)
            }
        }
        return data
    }

    static func detail(from data: Data) -> String? {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let text = object["detail"] as? String { return text }
        if let list = object["detail"] as? [[String: Any]] {
            return list.compactMap { ($0["msg"] as? String)?.replacingOccurrences(of: "Value error, ", with: "") }.joined(separator: " ")
        }
        return nil
    }

    fileprivate func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        try Self.decode(T.self, from: try await send("GET", path, query: query))
    }

    func json(_ object: [String: Any?]) throws -> Data {
        let cleaned = object.mapValues { $0 ?? NSNull() }
        return try JSONSerialization.data(withJSONObject: cleaned)
    }

    private func call<T: Decodable>(_ method: String, _ path: String, _ object: [String: Any?], query: [URLQueryItem] = []) async throws -> T {
        try Self.decode(T.self, from: try await send(method, path, query: query, body: try json(object)))
    }

    @discardableResult
    func health() async throws -> HealthResponse {
        let result: HealthResponse = try await get("/api/v1/health")
        guard result.ok else { throw APIError.server(status: 200, message: "That server is not a healthy Gamestack.") }
        return result
    }

    func authProviders() async throws -> AuthProviders { try await get("/api/auth/providers") }

    func me() async throws -> AuthUser? {
        let response: AuthMe = try await get("/api/auth/me")
        return response.user
    }

    func unlink(provider: String) async throws { try await send("DELETE", "/api/auth/\(provider)") }
    func logout() async throws { try await send("POST", "/api/auth/logout") }

    func nativeLoginURL(provider: String) throws -> URL {
        guard let url = try makeRequest("GET", "/api/auth/\(provider)/login", query: [URLQueryItem(name: "native", value: "1")]).url else { throw APIError.invalidURL }
        return url
    }

    func exchangeNativeCode(_ code: String) async throws -> String {
        let result: NativeSession = try await call("POST", "/api/auth/native/exchange", ["code": code])
        return result.token
    }

    func boardData() async throws -> Data { try await send("GET", "/api/v1/board") }

    func moveCard(id: Int, toColumn columnId: Int, before beforeCardId: Int? = nil, stampFinish: Bool = true) async throws -> MoveResult {
        var body: [String: Any?] = ["target_column_id": columnId, "today": DateParsing.dayString(.now)]
        if !stampFinish { body["stamp_finish"] = false }
        if let beforeCardId { body["before_card_id"] = beforeCardId }
        return try Self.decode(MoveResult.self, from: try await send("PATCH", "/api/v1/cards/\(id)/move", body: try json(body)))
    }

    func updateCard(id: Int, notes: String?? = nil, userRating: Int?? = nil, finishDate: String?? = nil, target: String?? = nil, targetPriceCents: Int?? = nil) async throws -> CardUpdateResult {
        try await call("PATCH", "/api/v1/cards/\(id)", Self.cardUpdateBody(notes: notes, userRating: userRating, finishDate: finishDate, target: target, targetPriceCents: targetPriceCents))
    }

    static func cardUpdateBody(notes: String?? = nil, userRating: Int?? = nil, finishDate: String?? = nil, target: String?? = nil, targetPriceCents: Int?? = nil) -> [String: Any?] {
        var body: [String: Any?] = [:]
        if let notes { body.updateValue(notes as Any?, forKey: "notes") }
        if let userRating { body.updateValue(userRating as Any?, forKey: "user_rating") }
        if let finishDate { body.updateValue(finishDate as Any?, forKey: "finish_date") }
        if let target { body.updateValue(target as Any?, forKey: "target") }
        if let targetPriceCents { body.updateValue(targetPriceCents as Any?, forKey: "target_price_cents") }
        return body
    }

    func createColumn(name: String) async throws { try await send("POST", "/api/v1/columns", body: try json(["name": name])) }
    func renameColumn(id: Int, name: String) async throws { try await send("PATCH", "/api/v1/columns/\(id)", body: try json(["name": name])) }
    func deleteColumn(id: Int) async throws { try await send("DELETE", "/api/v1/columns/\(id)") }
    func reorderColumns(ids: [Int]) async throws { try await send("PUT", "/api/v1/columns/order", body: try json(["column_ids": ids])) }

    func game(igdbId: Int) async throws -> GameDetail { try await get("/api/v1/games/\(igdbId)") }

    func searchIGDB(_ query: String) async throws -> [IGDBSearchResult] {
        let response: IGDBSearchResponse = try await get("/api/v1/igdb/search", query: [URLQueryItem(name: "q", value: query)])
        return response.results
    }

    func addGame(igdbId: Int, columnId: Int?, restore: Bool = false) async throws -> AddGameResponse {
        try await call("POST", "/api/v1/games", ["igdb_id": igdbId, "column_id": columnId, "restore": restore])
    }

    func stats() async throws -> Stats { try await get("/api/v1/stats") }
    func integrations() async throws -> IntegrationStatuses { try await get("/api/v1/integrations") }

    func startSync(_ store: UnmatchedItem.Store) async throws -> SyncStart {
        do {
            return .started(try Self.decode(SyncStarted.self, from: try await send("POST", "/api/v1/sync/\(store.rawValue)")))
        } catch APIError.server(409, let message) where message.localizedCaseInsensitiveContains("already in progress") {
            return .alreadyRunning
        }
    }

    func syncStep() async throws -> SyncStep {
        do { return try Self.decode(SyncStep.self, from: try await send("POST", "/api/v1/sync/step", timeout: Self.syncStepTimeout)) }
        catch { throw Self.unsupportedIfMissing(error) }
    }

    func syncRuns(limit: Int = 20) async throws -> [SyncRun] {
        let list: SyncRunList = try await get("/api/v1/sync/runs", query: [URLQueryItem(name: "limit", value: String(limit))])
        return list.runs
    }

    func unmatched() async throws -> [UnmatchedItem] {
        async let steam: SteamUnmatchedResponse = get("/api/v1/sync/steam/unmatched")
        async let psn: PSNUnmatchedResponse = get("/api/v1/sync/psn/unmatched")
        async let gog: GOGUnmatchedResponse = get("/api/v1/sync/gog/unmatched")
        async let nintendo: NintendoUnmatchedResponse = get("/api/v1/sync/nintendo/unmatched")
        async let xbox: XboxUnmatchedResponse = get("/api/v1/sync/xbox/unmatched")
        let (s, p, g, n, x) = try await (steam, psn, gog, nintendo, xbox)
        return s.items.map { UnmatchedItem(store: .steam, itemId: $0.appId, title: $0.title, playtimeMinutes: $0.playtimeForever) }
            + p.items.map { UnmatchedItem(store: .psn, itemId: $0.titleId, title: $0.title, imageUrl: $0.imageUrl, playtimeMinutes: $0.playtimeForever) }
            + g.items.map { UnmatchedItem(store: .gog, itemId: $0.productId, title: $0.title, imageUrl: $0.imageUrl) }
            + n.items.map { UnmatchedItem(store: .nintendo, itemId: $0.titleId, title: $0.title, imageUrl: $0.imageUrl, playtimeMinutes: $0.playtimeForever) }
            + x.items.map { UnmatchedItem(store: .xbox, itemId: $0.titleId, title: $0.title, imageUrl: $0.imageUrl, playtimeMinutes: $0.playtimeForever) }
    }

    func itemPath(_ item: UnmatchedItem, _ suffix: String) -> String {
        let id = item.itemId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: "/"))) ?? item.itemId
        return "/api/v1/sync/\(item.store.rawValue)/items/\(id)/\(suffix)"
    }

    func match(_ item: UnmatchedItem, _ ref: MatchRef) async throws {
        try await send("POST", itemPath(item, "match"), body: try json(ref.body))
    }

    func changeMatch(igdbId: Int, _ ref: MatchRef) async throws -> ChangedMatch {
        try Self.decode(ChangedMatch.self, from: try await send("POST", "/api/v1/games/\(igdbId)/match", body: try json(ref.body)))
    }

    func hide(_ item: UnmatchedItem) async throws {
        try await send("PATCH", itemPath(item, "classification"), body: try json(["app_type": "other"]))
    }

    func candidates(for item: UnmatchedItem) async throws -> [GameSummary] {
        guard item.store == .psn else { return [] }
        let response: CandidatesResponse = try await get(itemPath(item, "candidates"))
        return response.candidates
    }
}

extension APIClient {
    func gameAchievements(igdbId: Int, reveal: Bool = false) async throws -> GameAchievements? {
        do {
            return try await get("/api/v1/games/\(igdbId)/achievements", query: reveal ? [URLQueryItem(name: "reveal", value: "1")] : [])
        } catch APIError.notFound { return nil }
    }

    func recentAchievements(limit: Int = 100) async throws -> [Unlock]? {
        do {
            let response: RecentUnlocks = try await get("/api/v1/achievements/recent", query: [URLQueryItem(name: "limit", value: String(limit))])
            return response.unlocks
        } catch APIError.notFound { return nil }
    }
}

extension APIClient {
    func activity(days: Int) async throws -> Activity? {
        do { return try await get("/api/v1/activity", query: [URLQueryItem(name: "days", value: String(days))]) }
        catch APIError.notFound { return nil }
    }

    func gameActivity(igdbId: Int) async throws -> GameActivity? {
        do { return try await get("/api/v1/games/\(igdbId)/activity") }
        catch APIError.notFound { return nil }
    }

    func review(year: Int) async throws -> YearReview { try await get("/api/v1/review/\(year)") }

    func upcoming(platforms: [String]? = nil, today: String = DateParsing.dayString(.now)) async throws -> Upcoming {
        var query = [URLQueryItem(name: "today", value: today)]
        if let platforms { query.append(URLQueryItem(name: "platforms", value: platforms.joined(separator: ","))) }
        return try await get("/api/v1/upcoming", query: query)
    }

    func people() async throws -> [Person] {
        struct Response: Decodable { let people: [Person] }
        let response: Response = try await get("/api/v1/people")
        return response.people
    }

    func together(people: [Int], multiplayerOnly: Bool) async throws -> Together {
        var query = [URLQueryItem(name: "people", value: people.map(String.init).joined(separator: ","))]
        if multiplayerOnly { query.append(URLQueryItem(name: "multiplayer", value: "1")) }
        return try await get("/api/v1/together", query: query)
    }

    func outNow(today: String = DateParsing.dayString(.now)) async throws -> CardList {
        try await get("/api/v1/out-now", query: [URLQueryItem(name: "today", value: today)])
    }

    func onSale() async throws -> CardList {
        try await get("/api/v1/on-sale")
    }

    static let bulkLimit = 500

    func moveCards(ids: [Int], toColumn columnId: Int) async throws -> BulkMoveResult {
        do {
            return try Self.decode(BulkMoveResult.self, from: try await send("POST", "/api/v1/cards/move", body: try json(["card_ids": ids, "target_column_id": columnId, "today": DateParsing.dayString(.now)])))
        } catch { throw Self.unsupportedIfMissing(error) }
    }

    func clearFinishDates(ids: [Int]) async throws {
        do { try await send("POST", "/api/v1/cards/clear-finish-date", body: try json(["card_ids": ids])) } catch { throw Self.unsupportedIfMissing(error) }
    }

    func playNext(_ query: PlayNext.Query, today: String = DateParsing.dayString(.now)) async throws -> PlayNext {
        var items = [URLQueryItem(name: "today", value: today), URLQueryItem(name: "round", value: String(query.round))]
        if let hours = query.maxHours { items.append(URLQueryItem(name: "max_hours", value: String(hours))) }
        if let store = query.store { items.append(URLQueryItem(name: "store", value: store)) }
        return try await get("/api/v1/play-next", query: items)
    }

    func snooze(cardId: Int, today: String = DateParsing.dayString(.now)) async throws {
        try await send("PUT", "/api/v1/play-next/\(cardId)/snooze", query: [URLQueryItem(name: "today", value: today)])
    }

    func unsnooze(cardId: Int) async throws {
        try await send("DELETE", "/api/v1/play-next/\(cardId)/snooze")
    }

    func upNext() async throws -> CardList {
        try await get("/api/v1/up-next")
    }

    func removeCard(id: Int) async throws {
        do { try await send("DELETE", "/api/v1/cards/\(id)") } catch { throw Self.unsupportedIfMissing(error) }
    }

    func removeCards(ids: [Int]) async throws {
        do { try await send("POST", "/api/v1/cards/delete", body: try json(["card_ids": ids])) } catch { throw Self.unsupportedIfMissing(error) }
    }

    func setUpNext(ids: [Int]) async throws {
        try await send("PUT", "/api/v1/up-next", body: try json(["card_ids": ids]))
    }

    func setHidden(ids: [Int], _ hidden: Bool) async throws {
        if ids.count == 1 { try await send("PATCH", "/api/v1/cards/\(ids[0])", body: try json(["hidden": hidden])) }
        else { try await send("POST", "/api/v1/cards/hidden", body: try json(["card_ids": ids, "hidden": hidden])) }
    }

    static func unsupportedIfMissing(_ error: Error) -> Error {
        switch error as? APIError {
        case .server(405, _)?: return APIError.unsupported
        case .notFound(let message)? where message.caseInsensitiveCompare("Not Found") == .orderedSame: return APIError.unsupported
        default: return error
        }
    }

    func setSteamWishlistImport(_ on: Bool) async throws {
        try await send("PUT", "/api/v1/integrations/steam/settings", body: try json(["import_wishlist": on]))
    }
}

extension APIClient {
    func completion() async throws -> Completion { try await get("/api/v1/completion") }
    func goals(today: String = DateParsing.dayString(.now)) async throws -> Goals {
        try await get("/api/v1/goals", query: [URLQueryItem(name: "today", value: today)])
    }
    func badges() async throws -> BadgeList { try await get("/api/v1/badges") }

    func setGoals(finished: Int?, platinums: Int?, today: String = DateParsing.dayString(.now)) async throws -> Goals {
        try await call("PUT", "/api/v1/goals", ["goal_finished_per_year": finished, "goal_platinums_per_year": platinums],
                       query: [URLQueryItem(name: "today", value: today)])
    }
}

extension APIClient {
    private struct Ticket: Decodable { let ticket: String }
    private struct NintendoLogin: Decodable { let loginUrl: String }
    private struct OnlineAccount: Decodable { var onlineId: String?; var username: String?; var nickname: String?; var personaName: String? }
    private struct ItemList: Decodable { let items: [JSONValue] }

    func linkLoginURL(provider: String) async throws -> URL {
        let ticket: Ticket = try Self.decode(Ticket.self, from: try await send("POST", "/api/auth/link/start"))
        let query = ["link", "native"].map { URLQueryItem(name: $0, value: "1") } + [URLQueryItem(name: "ticket", value: ticket.ticket)]
        guard let url = try makeRequest("GET", "/api/auth/\(provider)/login", query: query).url else { throw APIError.invalidURL }
        return url
    }

    private struct Linked: Decodable { let linked: String }

    func finishLink(code: String) async throws -> String {
        let result: Linked = try await call("POST", "/api/auth/link/finish", ["code": code])
        return result.linked
    }

    func rename(to name: String) async throws { try await send("PATCH", "/api/auth/me", body: try json(["display_name": name])) }
    func deleteAccount(confirming name: String) async throws { try await send("DELETE", "/api/auth/me", body: try json(["confirm": name])) }

    func disconnect(_ store: UnmatchedItem.Store) async throws { try await send("DELETE", "/api/v1/integrations/\(store.rawValue)") }

    func connect(_ store: UnmatchedItem.Store, input: String) async throws -> String? {
        let field = [UnmatchedItem.Store.steam: "steam_id", .psn: "npsso", .gog: "code", .nintendo: "link"][store] ?? "code"
        var nickname: String?
        if !input.isEmpty {
            nickname = try Self.decode(OnlineAccount.self, from: try await send("PUT", "/api/v1/integrations/\(store.rawValue)", body: try json([field: input]))).nickname
        }
        guard store != .nintendo else { return nickname }
        let tested = try Self.decode(OnlineAccount.self, from: try await send("POST", "/api/v1/integrations/\(store.rawValue)/test"))
        return tested.onlineId ?? tested.username ?? tested.personaName
    }

    func nintendoLoginURL() async throws -> URL? {
        let result: NintendoLogin = try await get("/api/v1/integrations/nintendo/login")
        return URL(string: result.loginUrl)
    }

    func itemCounts() async throws -> [String: Int] {
        var counts: [String: Int] = [:]
        for store in UnmatchedItem.Store.allCases {
            let list: ItemList = try await get("/api/v1/sync/\(store.rawValue)/items")
            counts[store.rawValue] = list.items.count
        }
        return counts
    }
}

extension APIClient {
    func connectedApps() async throws -> ConnectedApps {
        do { return try await get("/api/v1/connected-apps") } catch { throw Self.unsupportedIfMissing(error) }
    }

    func revokeConnectedApp(id: Int) async throws { try await send("DELETE", "/api/v1/connected-apps/\(id)") }
}
