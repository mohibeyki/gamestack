import SwiftUI
import UIKit
import WidgetKit

struct UpNextEntry: TimelineEntry {
    let date = Date()
    let games: [UpNextSnapshot.Game]
    let directory: URL?

    func cover(_ game: UpNextSnapshot.Game) -> UIImage? {
        directory.flatMap { UIImage(contentsOfFile: UpNextSharing.coverURL(game, in: $0).path) }
    }
}

struct UpNextProvider: TimelineProvider {
    func placeholder(in context: Context) -> UpNextEntry {
        UpNextEntry(games: [.init(igdbId: 0, name: "Your next game")], directory: nil)
    }

    func getSnapshot(in context: Context, completion: @escaping (UpNextEntry) -> Void) {
        completion(context.isPreview ? placeholder(in: context) : current())
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<UpNextEntry>) -> Void) {
        completion(Timeline(entries: [current()], policy: .never))
    }

    private func current() -> UpNextEntry {
        let loaded = UpNextSharing.load()
        return UpNextEntry(games: loaded?.snapshot.games ?? [], directory: loaded?.directory)
    }
}

struct UpNextWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "UpNext", provider: UpNextProvider()) { entry in
            UpNextView(entry: entry)
                .containerBackground(.fill.tertiary, for: .widget)
        }
        .configurationDisplayName("Up Next")
        .description("The games you pinned to Up Next.")
        .supportedFamilies([.systemSmall, .systemMedium])
    }
}

private struct UpNextView: View {
    @Environment(\.widgetFamily) private var family
    let entry: UpNextEntry

    var body: some View {
        if entry.games.isEmpty {
            VStack(spacing: 6) {
                Image(systemName: "text.badge.star").font(.title2).foregroundStyle(.tint)
                Text("Pin games to Up Next in Gamestack").font(.footnote).multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .widgetURL(UpNextSharing.openAppURL)
        } else if family == .systemSmall, let first = entry.games.first {
            VStack(alignment: .leading, spacing: 6) {
                label
                cover(first)
                Text(first.name).font(.footnote.weight(.semibold)).lineLimit(2)
            }
            .widgetURL(first.url)
        } else {
            VStack(alignment: .leading, spacing: 8) {
                label
                HStack(alignment: .top, spacing: 10) {
                    ForEach(entry.games.prefix(3)) { game in
                        Link(destination: game.url) {
                            VStack(alignment: .leading, spacing: 4) {
                                cover(game)
                                Text(game.name).font(.caption2.weight(.semibold)).lineLimit(2).foregroundStyle(.primary)
                            }
                        }
                    }
                }
            }
        }
    }

    private var label: some View {
        Text("Up Next").font(.caption.weight(.bold)).textCase(.uppercase).foregroundStyle(.tint)
    }

    private func cover(_ game: UpNextSnapshot.Game) -> some View {
        Color.secondary.opacity(0.2)
            .aspectRatio(3 / 4, contentMode: .fit)
            .overlay {
                if let image = entry.cover(game) { Image(uiImage: image).resizable().scaledToFill() }
            }
            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
    }
}
