import SwiftUI

struct UpcomingView: View {
    @Environment(AppModel.self) private var app
    @Environment(ReleaseReminders.self) private var reminders
    @State private var upcoming: Upcoming?
    @State private var loadError: Error?
    @State private var chosenPlatforms: [String]?
    @State private var loadedPlatforms: [String]?
    @State private var reloadError: String?

    var body: some View {
        Group {
            if let upcoming { content(upcoming) }
            else if let loadError { ErrorStateView(error: loadError) { Task { await load() } } }
            else { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
        }
        .navigationTitle("Upcoming")
        .task(id: chosenPlatforms) {
            if upcoming == nil || chosenPlatforms != loadedPlatforms { await load() }
        }
        .refreshable { await load() }
        .alert("Could not load releases", isPresented: Binding(get: { reloadError != nil }, set: { if !$0 { reloadError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(reloadError ?? "") }
        .toolbar {
            ToolbarItemGroup {
                if let upcoming { platformMenu(upcoming.platforms) }
                RefreshButton(action: load)
            }
        }
    }

    @ViewBuilder private func content(_ upcoming: Upcoming) -> some View {
        if upcoming.count == 0 {
            ContentUnavailableView {
                Label("Nothing upcoming", systemImage: "calendar")
            } description: {
                Text("No notable releases on these platforms right now. Choose more platforms to see more.")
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

    private func platformMenu(_ platforms: Upcoming.Platforms) -> some View {
        Menu {
            ForEach(platforms.available) { option in
                Toggle(option.label, isOn: Binding(
                    get: { platforms.selected.contains(option.key) },
                    set: { _ in toggle(option.key, in: platforms) }
                ))
            }
            if chosenPlatforms != nil {
                Divider()
                Button("Reset") { chosenPlatforms = nil }
            }
        } label: {
            Label("Platforms", systemImage: chosenPlatforms == nil ? "gamecontroller" : "gamecontroller.fill")
        }
        .accessibilityIdentifier("upcoming-platforms")
    }

    private func toggle(_ key: String, in platforms: Upcoming.Platforms) {
        var keys = Set(chosenPlatforms ?? platforms.selected)
        if keys.contains(key) { keys.remove(key) } else { keys.insert(key) }
        if !keys.isEmpty { chosenPlatforms = platforms.available.map(\.key).filter(keys.contains) }
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            upcoming = try await api.upcoming(platforms: chosenPlatforms)
            loadedPlatforms = chosenPlatforms
            loadError = nil
            if chosenPlatforms == nil, let upcoming { reminders.upcomingLoaded(upcoming) }
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if upcoming == nil { loadError = error } else { reloadError = error.userMessage }
            chosenPlatforms = loadedPlatforms
        }
    }
}

private struct UpcomingRow: View {
    let game: Upcoming.Game
    @Environment(LibraryStore.self) private var library
    @State private var addedStatus: String?
    @State private var adding = false

    private var status: String? { game.library?.status ?? addedStatus }

    var body: some View {
        NavigationLink(value: game.igdbId) {
            HStack(alignment: .top, spacing: 12) {
                CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.title, cornerRadius: 6).frame(width: 48)
                VStack(alignment: .leading, spacing: 4) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(game.title).font(.body.weight(.medium))
                        meta
                        if let status {
                            Label("In library · \(status)", systemImage: "checkmark.circle.fill")
                                .font(.caption.weight(.semibold)).foregroundStyle(Color.successText)
                        }
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("upcoming-\(game.igdbId)")
                    if status == nil { addButton }
                }
            }
            .padding(.vertical, 2)
        }
    }

    private var meta: some View {
        (Text(game.dateLabel).foregroundStyle(game.released ? Color.successText : Color.primary).fontWeight(.semibold)
            + Text(game.platforms.isEmpty ? "" : " · " + game.platforms.joined(separator: ", ")).foregroundStyle(.secondary))
            .font(.footnote)
    }

    private var addButton: some View {
        Button {
            Task { await addToWishlist() }
        } label: {
            Label(adding ? "Adding…" : "Add to Wishlist", systemImage: "plus")
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
        .disabled(adding)
        .accessibilityLabel("Add \(game.title) to Wishlist")
        .accessibilityIdentifier("upcoming-add-\(game.igdbId)")
    }

    private func addToWishlist() async {
        adding = true
        defer { adding = false }
        do {
            addedStatus = try await library.addGame(igdbId: game.igdbId, columnId: nil).column?.name
        } catch is CancellationError {
        } catch {
            library.actionError = error.userMessage
        }
    }
}
