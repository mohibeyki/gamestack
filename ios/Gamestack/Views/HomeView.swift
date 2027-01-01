import SwiftUI

struct HomeView: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @State private var showingAllPlaying = false

    @State private var columns = 2

    private static let wideGrid = 4

    private var rows: (main: [HomeEntry], endless: [HomeEntry]) {
        guard let board = library.board else { return ([], []) }
        return HomeLogic.splitEndless(HomeLogic.nowPlaying(LibraryLogic.entries(in: board, columnId: nil)))
    }

    var body: some View {
        Group {
            if library.board == nil, library.phase == .failed {
                ErrorStateView(error: library.loadError ?? APIError.unreachable("")) { Task { await library.load(.manual) } }
            } else if library.board == nil {
                ProgressView("Loading your games…").frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                content
            }
        }
        .navigationTitle("Home")
    }

    @ViewBuilder private var content: some View {
        let (main, endless) = rows
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                OfflineBanner()
                ReconnectNotices(stores: [.psn]).padding(.top, 6)
                UpNextSection()
                if !main.isEmpty { nowPlaying(main, endless: endless.count) }
                PlayNextSection()
                OutNowSection()
                OnSaleSection()
                if !endless.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Endless").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                        Text("Games you keep coming back to").font(.subheadline).foregroundStyle(.secondary)
                    }
                    .padding(.horizontal).padding(.top, 16)
                    grid(endless).accessibilityLabel("Endless")
                }
                if main.isEmpty && endless.isEmpty && library.upNext.isEmpty && library.playNext.isEmpty && library.outNow.isEmpty && library.onSale.isEmpty {
                    emptyState
                }
            }
        }
        .refreshable { await library.load(.manual) }
    }

    @ViewBuilder private func nowPlaying(_ rows: [HomeEntry], endless: Int) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("Now playing").font(.title3.bold()).accessibilityAddTraits(.isHeader)
            Text(summary(rows.count, endless))
                .font(.subheadline).foregroundStyle(.secondary)
                .accessibilityIdentifier("home-summary")
        }
        .padding(.horizontal).padding(.top, 12)
        let firstRows = columns * (columns < Self.wideGrid ? 2 : 1)
        grid(showingAllPlaying ? rows : Array(rows.prefix(firstRows))) { columns = $0 }.accessibilityLabel("Now playing")
        if !showingAllPlaying && rows.count > firstRows {
            Button("Show all (\(rows.count))") { showingAllPlaying = true }
                .buttonStyle(.bordered)
                .frame(maxWidth: .infinity)
                .accessibilityIdentifier("show-all-playing")
        }
    }

    private func grid(_ rows: [HomeEntry], onColumns: @escaping (Int) -> Void = { _ in }) -> some View {
        TileGrid(onColumns: onColumns) {
            ForEach(rows) { row in
                GameTile(entry: row.entry, showStatus: false, reorders: false, home: HomeTile(pinned: row.pinned))
            }
        }
    }

    private func summary(_ playing: Int, _ endless: Int) -> String {
        ["\(playing) \(playing == 1 ? "game" : "games")", endless > 0 ? "\(endless) endless" : nil]
            .compactMap { $0 }.joined(separator: " · ")
    }

    private var emptyState: some View {
        ContentUnavailableView {
            Label("Nothing is being played right now", systemImage: "gamecontroller")
        } description: {
            Text("Games you play show up here for two weeks, and so do the ones you move to Playing. Nothing has been played lately.")
        } actions: {
            Button("Browse your library") { window.destination = .library(columnId: nil) }
                .buttonStyle(.borderedProminent)
        }
        .padding(.top, 60)
    }
}

struct OfflineBanner: View {
    @Environment(LibraryStore.self) private var library

    var body: some View {
        if let since = library.offlineSince {
            Label {
                Text("Offline · updated \(since, format: .relative(presentation: .named))")
            } icon: {
                Image(systemName: "wifi.slash")
            }
            .font(.footnote.weight(.medium))
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(.orange.opacity(0.2), in: Capsule())
            .frame(maxWidth: .infinity)
            .padding(.top, 6)
        }
    }
}

private struct UpNextSection: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

    var body: some View {
        let queue = library.upNext
        if !queue.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Text("Up Next").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                VStack(spacing: 0) {
                    ForEach(Array(queue.enumerated()), id: \.element.id) { index, entry in
                        if index > 0 { Divider().padding(.leading, 72) }
                        row(entry, index: index, ids: queue.map(\.id))
                    }
                }
                .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            .padding(.horizontal).padding(.top, 12)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("up-next")
        }
    }

    private func row(_ entry: Entry, index: Int, ids: [Int]) -> some View {
        let card = entry.card
        return HStack(spacing: 12) {
            Button { window.path.append(card.igdbId) } label: {
                HStack(spacing: 12) {
                    CoverImage(url: card.coverURL, title: card.game.name, cornerRadius: 6).frame(width: 36)
                    Text(card.game.name).foregroundStyle(.primary).multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("up-next-\(card.igdbId)")
            Menu {
                Button("Move up", systemImage: "arrow.up") { move(from: index, to: index - 1, in: ids) }.disabled(library.savingUpNext || index == 0)
                Button("Move down", systemImage: "arrow.down") { move(from: index, to: index + 1, in: ids) }.disabled(library.savingUpNext || index == ids.count - 1)
                Button("Remove from Up Next", systemImage: "minus.circle", role: .destructive) { Task { await library.toggleUpNext(card) } }
                    .disabled(library.savingUpNext)
            } label: {
                Image(systemName: "ellipsis.circle").font(.title3).frame(width: 36, height: 36)
            }
            .accessibilityLabel("Up Next options for \(card.game.name)")
            .accessibilityIdentifier("up-next-menu-\(card.igdbId)")
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
    }

    private func move(from: Int, to: Int, in ids: [Int]) {
        var next = ids
        next.insert(next.remove(at: from), at: to)
        Task { await library.setUpNext(next) }
    }
}

private struct PlayNextSection: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

    var body: some View {
        let options = library.playNext
        if !options.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("What to play next").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                    Text("From your library, each for a different reason").font(.subheadline).foregroundStyle(.secondary)
                }
                VStack(spacing: 0) {
                    ForEach(Array(options.enumerated()), id: \.element.id) { index, option in
                        if index > 0 { Divider().padding(.leading, 72) }
                        row(option)
                    }
                }
                .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                Button("More options") { window.path.append(PlayNextRoute()) }
                    .font(.subheadline.weight(.semibold))
                    .padding(.vertical, 4)
                    .accessibilityIdentifier("play-next-more")
            }
            .padding(.horizontal).padding(.top, 12)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("play-next")
        }
    }

    private func row(_ option: PlayNext.Option) -> some View {
        Button { window.path.append(option.igdbId) } label: {
            HStack(spacing: 12) {
                CoverImage(url: library.card(igdbId: option.igdbId)?.card.coverURL, title: option.name, cornerRadius: 6).frame(width: 36)
                VStack(alignment: .leading, spacing: 2) {
                    Text(option.name).foregroundStyle(.primary)
                    Text(PlayNext.keepHours(option.reason)).font(.footnote).foregroundStyle(.secondary)
                }
                .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
            .padding(.horizontal, 12).padding(.vertical, 8)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("play-next-\(option.igdbId)")
    }
}

private struct OutNowSection: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

    var body: some View {
        let games = library.outNow
        if !games.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Out now").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                    Text("Wishlist games released in the last 2 weeks").font(.subheadline).foregroundStyle(.secondary)
                }
                VStack(spacing: 0) {
                    ForEach(Array(games.enumerated()), id: \.element.id) { index, entry in
                        if index > 0 { Divider().padding(.leading, 72) }
                        row(entry.card)
                    }
                }
                .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            .padding(.horizontal).padding(.top, 12)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("out-now")
        }
    }

    private func row(_ card: Card) -> some View {
        Button { window.path.append(card.igdbId) } label: {
            HStack(spacing: 12) {
                CoverImage(url: card.coverURL, title: card.game.name, cornerRadius: 6).frame(width: 36)
                Text(card.game.name).foregroundStyle(.primary).multilineTextAlignment(.leading)
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
            .padding(.horizontal, 12).padding(.vertical, 8)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("out-now-\(card.igdbId)")
    }
}

private struct OnSaleSection: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

    private static let shown = 3

    var body: some View {
        let games = Array(library.onSale.filter { FilterKey.onSale.matches($0.card) }.prefix(Self.shown))
        if !games.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("On sale").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                    Text("Wishlist games with a good price on Steam").font(.subheadline).foregroundStyle(.secondary)
                }
                VStack(spacing: 0) {
                    ForEach(Array(games.enumerated()), id: \.element.id) { index, entry in
                        if index > 0 { Divider().padding(.leading, 72) }
                        row(entry.card)
                    }
                }
                .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                Button("See all") { showAll() }
                    .font(.subheadline.weight(.semibold))
                    .padding(.vertical, 4)
                    .accessibilityIdentifier("on-sale-all")
            }
            .padding(.horizontal).padding(.top, 12)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("on-sale")
        }
    }

    private func showAll() {
        window.search = ""
        window.filters = [.onSale]
        window.destination = .library(columnId: library.columns.first { $0.name.lowercased() == "wishlist" }?.id)
    }

    private func row(_ card: Card) -> some View {
        Button { window.path.append(card.igdbId) } label: {
            HStack(spacing: 12) {
                CoverImage(url: card.coverURL, title: card.game.name, cornerRadius: 6).frame(width: 36)
                VStack(alignment: .leading, spacing: 4) {
                    Text(card.game.name).foregroundStyle(.primary).lineLimit(2)
                    if let price = card.price?.current() {
                        ReflowStack(spacing: 8) {
                            if price.discountPct > 0 { Badge(text: PriceText.discount(price.discountPct), tint: .sale) }
                            Text(price.final)
                            if let day = PriceText.shortDay(price.endsAt) { Text("Ends \(day)") }
                        }
                        .font(.footnote).foregroundStyle(.secondary)
                    }
                }
                .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
            .padding(.horizontal, 12).padding(.vertical, 8)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("on-sale-\(card.igdbId)")
    }
}
