import ImageIO
import SwiftUI
import UIKit

/// Loads cover images through the app's cached URLSession (so the 512 MB disk cache is used), downsamples
/// them to the size they are shown at, and keeps the decoded result in memory for smooth scrolling.
final class ImageLoader: @unchecked Sendable {
    static let shared = ImageLoader()

    private let session: URLSession
    private let memory = NSCache<NSString, UIImage>()
    private let lock = NSLock()
    private var inFlight: [String: Task<UIImage?, Never>] = [:]

    init(session: URLSession = AppSession.shared) {
        self.session = session
        memory.totalCostLimit = 96 << 20
    }

    /// Cache key: the URL plus the pixel size it was decoded at.
    static func key(_ url: URL, maxPixel: Int) -> String { "\(maxPixel)|\(url.absoluteString)" }

    /// A decoded image already in memory, for a synchronous first render without flicker.
    func cached(_ url: URL, maxPixel: Int) -> UIImage? {
        memory.object(forKey: Self.key(url, maxPixel: maxPixel) as NSString)
    }

    func image(_ url: URL, maxPixel: Int) async -> UIImage? {
        let key = Self.key(url, maxPixel: maxPixel)
        if let hit = memory.object(forKey: key as NSString) { return hit }
        let task: Task<UIImage?, Never> = lock.withLock {
            if let running = inFlight[key] { return running }
            let created = Task<UIImage?, Never> { [session, weak self] in
                defer { self?.finish(key) }
                guard let (data, response) = try? await session.data(from: url),
                      (response as? HTTPURLResponse).map({ (200..<300).contains($0.statusCode) }) ?? true,
                      let image = Self.downsample(data, maxPixel: maxPixel) else { return nil }
                self?.memory.setObject(image, forKey: key as NSString, cost: Int(image.size.width * image.size.height * image.scale * image.scale * 4))
                return image
            }
            inFlight[key] = created
            return created
        }
        return await task.value
    }

    private func finish(_ key: String) { lock.withLock { inFlight[key] = nil } }

    func clearMemory() { memory.removeAllObjects() }

    /// Decodes at most `maxPixel` on the long side without first inflating the full-size bitmap.
    static func downsample(_ data: Data, maxPixel: Int) -> UIImage? {
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithData(data as CFData, options) else { return nil }
        let thumbnail = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel,
        ] as CFDictionary
        guard let cg = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbnail) else { return nil }
        return UIImage(cgImage: cg)
    }
}

/// An image drawn from `ImageLoader`, sized for the space it has. Draws nothing until loaded, so a
/// placeholder behind it shows through.
struct CachedImage: View {
    let url: URL?
    /// Display width in points; the image is decoded at about this size times the screen scale.
    let width: CGFloat

    @Environment(\.displayScale) private var scale
    @State private var loaded: UIImage?

    /// Covers are 3:4, so the long side is a third more than the width.
    private var maxPixel: Int { ServerURL.pixelBucket(width * scale * 4 / 3) }
    private var source: URL? { url.map { ServerURL.sharper($0, pixelWidth: Int(width * scale)) } }

    var body: some View {
        Group {
            if let image = loaded ?? source.flatMap({ ImageLoader.shared.cached($0, maxPixel: maxPixel) }) {
                Image(uiImage: image).resizable().scaledToFill()
            } else {
                Color.clear
            }
        }
        .task(id: "\(source?.absoluteString ?? "")|\(maxPixel)") {
            guard let source else { loaded = nil; return }
            if let hit = ImageLoader.shared.cached(source, maxPixel: maxPixel) { loaded = hit; return }
            let image = await ImageLoader.shared.image(source, maxPixel: maxPixel)
            if !Task.isCancelled { withAnimation(.easeIn(duration: 0.15)) { loaded = image } }
        }
    }
}
