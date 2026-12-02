import SwiftUI

/// "Now playing": the Playing status plus what was played in the last two weeks, with the endless games apart.
struct HomeView: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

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
        .navigationTitle("Now playing")
    }

    @ViewBuilder private var content: some View {
        let (main, endless) = rows
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                OfflineBanner()
                ReconnectNotices(stores: [.psn]).padding(.top, 6)
                if main.isEmpty && endless.isEmpty {
                    emptyState
                } else {
                    Text(summary(main.count, endless.count))
                        .font(.subheadline).foregroundStyle(.secondary)
                        .padding(.horizontal).padding(.top, 8)
                        .accessibilityIdentifier("home-summary")
                    if !main.isEmpty { grid(main).accessibilityLabel("Now playing") }
                    if !endless.isEmpty {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Endless").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                            Text("Games you keep coming back to").font(.subheadline).foregroundStyle(.secondary)
                        }
                        .padding(.horizontal).padding(.top, 16)
                        grid(endless).accessibilityLabel("Endless")
                    }
                }
            }
        }
        .refreshable { await library.load(.manual) }
    }

    private func grid(_ rows: [HomeEntry]) -> some View {
        TileGrid {
            ForEach(rows) { row in
                GameTile(entry: row.entry, showStatus: false, reorders: false, home: HomeTile(pinned: row.pinned))
            }
        }
    }

    private func summary(_ playing: Int, _ endless: Int) -> String {
        [playing > 0 ? "\(playing) \(playing == 1 ? "game" : "games")" : nil, endless > 0 ? "\(endless) endless" : nil]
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

/// "Offline · updated 5 minutes ago", while the saved board is on screen.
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
