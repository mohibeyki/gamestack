import ImageIO
import SwiftUI
import UIKit

final class ImageLoader: @unchecked Sendable {
    static let shared = ImageLoader()

    private let session: URLSession
    private let memory = NSCache<NSString, UIImage>()

    init(session: URLSession = AppSession.shared) {
        self.session = session
        memory.totalCostLimit = 96 << 20
    }

    static func key(_ url: URL, maxPixel: Int) -> String { "\(maxPixel)|\(url.absoluteString)" }

    func cached(_ url: URL, maxPixel: Int) -> UIImage? {
        memory.object(forKey: Self.key(url, maxPixel: maxPixel) as NSString)
    }

    func image(_ url: URL, maxPixel: Int) async -> UIImage? {
        let key = Self.key(url, maxPixel: maxPixel)
        if let hit = memory.object(forKey: key as NSString) { return hit }
        guard let (data, response) = try? await session.data(from: url),
              (response as? HTTPURLResponse).map({ (200..<300).contains($0.statusCode) }) ?? true,
              let image = Self.downsample(data, maxPixel: maxPixel) else { return nil }
        memory.setObject(image, forKey: key as NSString, cost: Int(image.size.width * image.size.height * image.scale * image.scale * 4))
        return image
    }

    func clearMemory() { memory.removeAllObjects() }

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

struct CachedImage: View {
    let url: URL?
    let width: CGFloat

    @Environment(\.displayScale) private var scale
    @State private var loaded: UIImage?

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
