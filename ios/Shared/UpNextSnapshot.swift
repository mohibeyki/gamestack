import Foundation

/// What the app hands to the Up Next widget: the queue in order, with the name of each cover file next to the snapshot.
struct UpNextSnapshot: Codable, Equatable, Sendable {
    struct Game: Codable, Equatable, Sendable, Identifiable {
        let igdbId: Int
        let name: String
        var id: Int { igdbId }
        var coverFile: String { "\(igdbId).jpg" }
        var url: URL { UpNextSharing.gameURL(igdbId) }
    }

    var games: [Game]
}

enum UpNextSharing {
    static let scheme = "gamestack"
    static let gameHost = "game"
    static let openAppURL = URL(string: "\(scheme)://")!

    static var directory: URL? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "GamestackAppGroup") as? String else { return nil }
        return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?.appending(path: "UpNext", directoryHint: .isDirectory)
    }

    static func gameURL(_ igdbId: Int) -> URL { URL(string: "\(scheme)://\(gameHost)/\(igdbId)")! }

    static func gameId(in url: URL) -> Int? {
        guard url.scheme == scheme, url.host() == gameHost else { return nil }
        return Int(url.lastPathComponent)
    }

    static func coverURL(_ game: UpNextSnapshot.Game, in directory: URL) -> URL {
        directory.appending(path: game.coverFile, directoryHint: .notDirectory)
    }

    static func snapshotURL(in directory: URL) -> URL {
        directory.appending(path: "snapshot.json", directoryHint: .notDirectory)
    }

    static func load() -> (snapshot: UpNextSnapshot, directory: URL)? {
        guard let directory, let data = try? Data(contentsOf: snapshotURL(in: directory)),
              let snapshot = try? JSONDecoder().decode(UpNextSnapshot.self, from: data) else { return nil }
        return (snapshot, directory)
    }
}
