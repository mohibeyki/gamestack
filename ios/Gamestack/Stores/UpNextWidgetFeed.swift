import Foundation
import UIKit
import WidgetKit

/// Keeps the Up Next widget's snapshot (and downscaled covers) in the App Group container in step with the queue,
/// and asks WidgetKit to redraw when it changes.
@MainActor
final class UpNextWidgetFeed {
    private static let coverMaxPixel = 320
    private static let coverQuality = 0.8

    private var published: UpNextSnapshot?
    private var task: Task<Void, Never>?

    func update(queue: [Card]) {
        let snapshot = UpNextSnapshot(games: queue.map { UpNextSnapshot.Game(igdbId: $0.igdbId, name: $0.game.name) })
        guard snapshot != published else { return }
        published = snapshot
        let covers = Dictionary(queue.map { ($0.igdbId, $0.coverURL) }, uniquingKeysWith: { first, _ in first })
        write(snapshot, covers: covers)
    }

    func clear() {
        published = nil
        write(UpNextSnapshot(games: []), covers: [:])
    }

    private func write(_ snapshot: UpNextSnapshot, covers: [Int: URL?]) {
        task?.cancel()
        task = Task {
            guard let directory = UpNextSharing.directory else { return }
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var missingCover = false
            for game in snapshot.games {
                let file = UpNextSharing.coverURL(game, in: directory)
                if FileManager.default.fileExists(atPath: file.path) { continue }
                guard let url = covers[game.igdbId] ?? nil else { continue }
                let image = await ImageLoader.shared.image(ServerURL.sharper(url, pixelWidth: 240), maxPixel: Self.coverMaxPixel)
                guard !Task.isCancelled else { return }
                if let data = image?.jpegData(compressionQuality: Self.coverQuality) {
                    try? data.write(to: file, options: .atomic)
                } else {
                    missingCover = true
                }
            }
            guard !Task.isCancelled else { return }
            let kept = Set(snapshot.games.map(\.coverFile) + [UpNextSharing.snapshotURL(in: directory).lastPathComponent])
            for name in (try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? [] where !kept.contains(name) {
                try? FileManager.default.removeItem(at: directory.appending(path: name))
            }
            try? JSONEncoder().encode(snapshot).write(to: UpNextSharing.snapshotURL(in: directory), options: .atomic)
            WidgetCenter.shared.reloadAllTimelines()
            if missingCover { published = nil }
        }
    }
}
