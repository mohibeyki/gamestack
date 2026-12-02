import Foundation

/// The last board JSON per server and user, kept in Caches so the app opens with something to show
/// (and keeps showing it when the server is unreachable). The file's modification date is "updated at".
enum BoardCache {
    static var defaultDirectory: URL {
        URL.cachesDirectory.appending(path: "Boards", directoryHint: .isDirectory)
    }

    /// A stable file name for a server and signed-in user (FNV-1a; not security relevant). `user` is nil when the server has no sign-in.
    static func key(server: URL, user: Int?) -> String {
        var hash: UInt64 = 0xcbf29ce484222325
        for byte in "\(server.absoluteString)|\(user.map(String.init) ?? "")".utf8 {
            hash = (hash ^ UInt64(byte)) &* 0x100000001b3
        }
        return String(hash, radix: 16)
    }

    private static func file(_ key: String, in directory: URL) -> URL {
        directory.appending(path: "\(key).json", directoryHint: .notDirectory)
    }

    static func save(_ data: Data, key: String, in directory: URL = defaultDirectory) {
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? data.write(to: file(key, in: directory), options: .atomic)
    }

    static func load(key: String, in directory: URL = defaultDirectory) -> (board: Board, updated: Date)? {
        let url = file(key, in: directory)
        guard let data = try? Data(contentsOf: url), let board = try? APIClient.decode(Board.self, from: data) else { return nil }
        let updated = (try? url.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .now
        return (board, updated)
    }

    static func clear(in directory: URL = defaultDirectory) {
        try? FileManager.default.removeItem(at: directory)
    }
}
