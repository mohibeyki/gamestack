import SwiftUI

/// Library games that release soon (or did in the last 30 days), grouped by month, quarter or year.
struct UpcomingView: View {
    @Environment(AppModel.self) private var app
    @State private var upcoming: Upcoming?
    @State private var error: String?
    @State private var unreachable = false

    var body: some View {
        Group {
            if let upcoming { content(upcoming) }
            else if let error { ErrorStateView(message: error, unreachable: unreachable) { Task { await load() } } }
            else { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
        }
        .navigationTitle("Upcoming")
        .navigationDestination(for: Int.self) { GameDetailView(igdbId: $0) }
        .task { await load() }
        .refreshable { await load() }
        .toolbar {
            Button { Task { await load() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .keyboardShortcut("r", modifiers: .command)
        }
    }

    @ViewBuilder private func content(_ upcoming: Upcoming) -> some View {
        if upcoming.count == 0 {
            ContentUnavailableView {
                Label("Nothing upcoming", systemImage: "calendar")
            } description: {
                Text("None of the games in your library has a release date in the future or in the last 30 days. Add unreleased games to your Wishlist and they show up here, or sync your Steam wishlist.")
            }
        } else {
            List {
                ForEach(upcoming.groups) { group in
                    Section {
                        ForEach(group.games) { UpcomingRow(game: $0) }
                    } header: {
                        HStack {
                            Text(group.label)
                            Spacer()
                            Text("\(group.games.count)").monospacedDigit()
                        }
                    }
                }
            }
            .accessibilityIdentifier("upcoming-list")
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            upcoming = try await api.upcoming()
            error = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if upcoming == nil {
                self.error = error.userMessage
                unreachable = (error as? APIError)?.isUnreachable ?? false
            }
        }
    }
}

private struct UpcomingRow: View {
    let game: Upcoming.Game
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        NavigationLink(value: game.igdbId) {
            HStack(alignment: .top, spacing: 12) {
                CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.title, cornerRadius: 6).frame(width: 48)
                let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4)) : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
                layout {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(game.title).font(.body.weight(.medium))
                        Text(game.platforms.isEmpty ? "Platforms unknown" : game.platforms.joined(separator: ", "))
                            .font(.footnote).foregroundStyle(.secondary).lineLimit(2)
                    }
                    if !typeSize.isAccessibilitySize { Spacer(minLength: 4) }
                    VStack(alignment: typeSize.isAccessibilitySize ? .leading : .trailing, spacing: 2) {
                        Text(game.dateLabel).font(.subheadline.weight(.semibold))
                            .foregroundStyle(game.released ? Color.green : Color.primary)
                        Text(statusLine).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            .padding(.vertical, 2)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("upcoming-\(game.igdbId)")
    }

    private var statusLine: String {
        [game.released ? "Out now" : nil, game.status].compactMap { $0 }.joined(separator: " · ")
    }
}
