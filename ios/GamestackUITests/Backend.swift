import Foundation

/// The seeded throwaway backend (`just ios-uitest` starts it): reads and resets state around the tests,
/// and checks what the app saved.
struct Backend {
    static let baseURL = URL(string: ProcessInfo.processInfo.environment["GAMESTACK_UITEST_SERVER"] ?? "http://127.0.0.1:8765")!

    /// The session of the seeded user when the backend runs with `--accounts` (pass it as `TEST_RUNNER_GAMESTACK_UITEST_TOKEN`).
    static let sessionToken = ProcessInfo.processInfo.environment["GAMESTACK_UITEST_TOKEN"].flatMap { $0.isEmpty ? nil : $0 }

    /// The token of the library this test works in (see `createLibrary`); the app and `call` send it as the session.
    nonisolated(unsafe) static var libraryToken: String?

    static var requestToken: String? { libraryToken ?? sessionToken }

    struct Card: Equatable {
        let id: Int
        let igdbId: Int
        let name: String
        let columnId: Int
        let notes: String
        let rating: Int?
        let finishDate: String?
    }
    struct Column: Equatable {
        let id: Int
        let name: String
        let cards: [Card]
    }

    private final class Box: @unchecked Sendable {
        var data: Data?
        var status = 0
    }

    /// A blocking JSON call; tests run on the main actor and the app is a separate process, so this is fine.
    @discardableResult
    static func call(_ method: String, _ path: String, api: String = "/api/v1", body: [String: Any]? = nil) -> (status: Int, json: Any?) {
        var request = URLRequest(url: URL(string: baseURL.absoluteString + api + path)!, timeoutInterval: 5)
        request.httpMethod = method
        if let requestToken { request.setValue("Bearer \(requestToken)", forHTTPHeaderField: "Authorization") }
        if let body {
            request.httpBody = try? JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let box = Box()
        let done = DispatchSemaphore(value: 0)
        URLSession(configuration: .ephemeral).dataTask(with: request) { data, response, _ in
            box.data = data
            box.status = (response as? HTTPURLResponse)?.statusCode ?? 0
            done.signal()
        }.resume()
        _ = done.wait(timeout: .now() + 8)
        let json = box.data.flatMap { try? JSONSerialization.jsonObject(with: $0) }
        return (box.status, json)
    }

    /// Whether the server has `DELETE /cards/{id}` ("Remove from library"); a card that does not exist answers with
    /// its own 404 message, an older server with a bare "Not Found" or 405.
    static var supportsRemoval: Bool {
        let result = call("DELETE", "/cards/0")
        if result.status == 405 { return false }
        return !(result.status == 404 && (result.json as? [String: Any])?["detail"] as? String == "Not Found")
    }

    /// Adds a game from the seeded catalog to a status (it must not be in the library yet).
    @discardableResult
    static func addGame(_ igdbId: Int, to status: String = "Wishlist") -> Bool {
        guard let column = column(status) else { return false }
        return (200..<300).contains(call("POST", "/games", body: ["igdb_id": igdbId, "column_id": column.id]).status)
    }

    /// Seeds a library of its own on the backend, so tests can run side by side and change it freely.
    static func createLibrary() -> String? {
        (call("POST", "/uitest/libraries", api: "").json as? [String: Any])?["token"] as? String
    }

    static func deleteLibrary(_ token: String) {
        call("DELETE", "/uitest/libraries/\(token)", api: "")
    }

    static var isReachable: Bool { call("GET", "/health").status == 200 }

    static func board() -> [Column] {
        guard let root = call("GET", "/board").json as? [String: Any], let columns = root["columns"] as? [[String: Any]] else { return [] }
        return columns.map { column in
            let cards = (column["cards"] as? [[String: Any]] ?? []).map { card -> Card in
                let game = card["game"] as? [String: Any] ?? [:]
                return Card(id: card["id"] as? Int ?? 0, igdbId: card["igdb_id"] as? Int ?? 0, name: game["name"] as? String ?? "",
                            columnId: column["id"] as? Int ?? 0, notes: card["notes"] as? String ?? "",
                            rating: card["user_rating"] as? Int, finishDate: card["finish_date"] as? String)
            }
            return Column(id: column["id"] as? Int ?? 0, name: column["name"] as? String ?? "", cards: cards)
        }
    }

    /// The cards the owner hid (they are in no column's list).
    static func hiddenIds() -> Set<Int> {
        let hidden = (call("GET", "/board").json as? [String: Any])?["hidden"] as? [[String: Any]] ?? []
        return Set(hidden.compactMap { $0["id"] as? Int })
    }

    static func column(_ name: String) -> Column? { board().first { $0.name == name } }
    static func card(_ igdbId: Int) -> Card? { board().flatMap(\.cards).first { $0.igdbId == igdbId } }
    static func status(of igdbId: Int) -> String? { board().first { $0.cards.contains { $0.igdbId == igdbId } }?.name }
}
