import SwiftUI

struct SyncView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library

    @State private var integrations: IntegrationStatuses?
    @State private var runs: [SyncRun] = []
    @State private var unmatched: [UnmatchedItem] = []
    @State private var loaded = false
    @State private var loadError: Error?
    /// The last action that failed (start, link, hide, wishlist).
    @State private var error: String?
    @State private var starting: UnmatchedItem.Store?
    @State private var matching: UnmatchedItem?
    /// True while the wishlist switch is being saved; the switch is disabled meanwhile.
    @State private var wishlistSaving = false

    private var activeStores: Set<String> {
        Set(runs.filter(\.isActive).map(\.platform)).union(library.syncing)
    }

    var body: some View {
        Group {
            if !loaded, let loadError {
                ErrorStateView(error: loadError) { Task { await load() } }
            } else if !loaded {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                list
            }
        }
        .navigationTitle("Sync")
        .task { await load() }
        // A store that stops syncing: show its finished run and the games it brought.
        .onChange(of: library.syncing) { old, new in
            if !Set(old).subtracting(new).isEmpty { Task { await load(); await library.load(.background) } }
        }
        .refreshable { await load() }
        .toolbar {
            RefreshButton(action: load)
        }
        .sheet(item: $matching) { item in
            MatchSheet(item: item) {
                await load()
                await library.load(.background)
            }
        }
    }

    private var list: some View {
        List {
            if let error { Section { Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red) } }
            Section {
                storeRow(.steam, configured: integrations?.steam.configured == true,
                         detail: integrations?.steam.steamIdHint.map { "Steam ID \($0)" })
                if integrations?.steam.configured == true, let wishlist = integrations?.steam.importWishlist {
                    Toggle("Import Steam wishlist", isOn: Binding(get: { wishlist }, set: { on in Task { await setWishlist(on) } }))
                        .disabled(wishlistSaving)
                        .accessibilityIdentifier("wishlist-toggle")
                }
                storeRow(.psn, configured: integrations?.psn.configured == true,
                         detail: integrations?.psn.onlineId.map { "Signed in as \($0)" },
                         warning: ConnectionNotice.psn(integrations?.psn))
                storeRow(.gog, configured: integrations?.gog?.configured == true,
                         detail: integrations?.gog?.username.map { "Signed in as \($0)" },
                         warning: ConnectionNotice.gog(integrations?.gog))
                storeRow(.nintendo, configured: integrations?.nintendo?.configured == true,
                         detail: integrations?.nintendo?.nickname.map { "Signed in as \($0)" },
                         warning: ConnectionNotice.nintendo(integrations?.nintendo))
                storeRow(.xbox, configured: integrations?.xbox?.configured == true,
                         detail: integrations?.xbox?.gamertag.map { "Signed in as \($0)" },
                         warning: ConnectionNotice.xbox(integrations?.xbox))
            } header: { Text("Stores") } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Connecting a store (Steam, Xbox, PlayStation NPSSO, GOG code, Nintendo) and exporting your library are done in the web app.")
                    if let url = app.serverURL { Link("Open Gamestack on the web", destination: url) }
                }
            }
            if let setup = serverSetupMessages, !setup.isEmpty {
                Section {
                    ForEach(setup, id: \.self) { Label($0, systemImage: "exclamationmark.triangle").foregroundStyle(.secondary) }
                } header: { Text("Server setup") }
            }
            Section("Unmatched titles") {
                if unmatched.isEmpty {
                    Label("Everything is matched", systemImage: "checkmark.circle").foregroundStyle(.secondary)
                }
                ForEach(unmatched) { item in
                    Button { matching = item } label: {
                        HStack(spacing: 10) {
                            if let url = ServerURL.image(item.imageUrl, large: false) {
                                CoverImage(url: url, title: item.title, cornerRadius: 4).frame(width: 32, height: 43).padding(.trailing, 2)
                            }
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.title).foregroundStyle(.primary)
                                Text(item.store.label + (item.playtimeMinutes.map { $0 > 0 ? " · \(Format.playtime(minutes: $0))" : "" } ?? ""))
                                    .font(.footnote).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: "chevron.right").font(.footnote).foregroundStyle(.tertiary)
                        }
                    }
                    .buttonStyle(.plain)
                    .contentShape(Rectangle())
                    .accessibilityHint("Link to an IGDB game or hide it")
                    .swipeActions {
                        Button("Hide", role: .destructive) { Task { await hide(item) } }
                    }
                    .contextMenu {
                        Button("Link to IGDB game…", systemImage: "link") { matching = item }
                        Button("Not a game / hide", systemImage: "eye.slash", role: .destructive) { Task { await hide(item) } }
                    }
                }
            }
            Section("History") {
                if runs.isEmpty { Text("No syncs yet.").foregroundStyle(.secondary) }
                ForEach(runs) { RunRow(run: $0) }
            }
        }
    }

    private var serverSetupMessages: [String]? {
        guard let service = integrations?.service else { return nil }
        return [service.igdb, service.steam].filter { !$0.configured }.compactMap(\.message)
    }

    private func storeRow(_ store: UnmatchedItem.Store, configured: Bool, detail: String?, warning: String? = nil) -> some View {
        let busy = activeStores.contains(store.rawValue) || starting == store
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(store.label).font(.body.weight(.medium))
                    Text(configured ? (detail ?? "Connected") : "Not connected").font(.footnote).foregroundStyle(.secondary)
                }
                Spacer()
                if busy {
                    ProgressView().controlSize(.small)
                    Text("Syncing…").font(.footnote).foregroundStyle(.secondary)
                } else if configured {
                    Button("Sync now") { Task { await sync(store) } }
                        .buttonStyle(.bordered)
                        .accessibilityLabel("Sync \(store.label) now")
                }
            }
            if let warning {
                Label("\(warning) Reconnect in the web app.", systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote).foregroundStyle(.orange)
            }
        }
    }

    // MARK: data

    private func load() async {
        guard let api = app.api else { return }
        do {
            async let integrations = api.integrations()
            async let runs = api.syncRuns()
            async let unmatched = api.unmatched()
            let fresh = try await (integrations, runs, unmatched)
            (self.integrations, self.runs, self.unmatched) = fresh
            loadError = nil
            loaded = true
        } catch is CancellationError {
        } catch {
            app.handle(error)
            loadError = error
        }
    }

    private func sync(_ store: UnmatchedItem.Store) async {
        guard let api = app.api else { return }
        starting = store
        defer { starting = nil }
        do {
            _ = try await api.startSync(store)
            runs = (try? await api.syncRuns()) ?? runs
            await library.load(.background)
            error = nil
        } catch {
            app.handle(error)
            self.error = error.userMessage
        }
    }

    /// Shows the new value at once and sends it; the switch is disabled meanwhile. On failure it goes back.
    private func setWishlist(_ on: Bool) async {
        guard let api = app.api, let before = integrations?.steam.importWishlist else { return }
        integrations?.steam.importWishlist = on
        wishlistSaving = true
        defer { wishlistSaving = false }
        do {
            try await api.setSteamWishlistImport(on)
        } catch {
            app.handle(error)
            integrations?.steam.importWishlist = before
            self.error = error.userMessage
        }
    }

    private func hide(_ item: UnmatchedItem) async {
        guard let api = app.api else { return }
        do {
            try await api.hide(item)
            unmatched.removeAll { $0.id == item.id }
        } catch {
            app.handle(error)
            self.error = error.userMessage
        }
    }
}

private struct RunRow: View {
    let run: SyncRun

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Image(systemName: icon).foregroundStyle(color)
                Text("\(Format.storeNames[run.platform] ?? run.platform.capitalized) sync #\(run.id)").font(.subheadline.weight(.medium))
                Spacer()
                Text(run.status.capitalized).font(.footnote).foregroundStyle(color)
            }
            if let started = DateParsing.date(run.startedAt) {
                Text(started.formatted(date: .abbreviated, time: .shortened)).font(.footnote).foregroundStyle(.secondary)
            }
            if !run.counters.isEmpty {
                Text(run.counters.map { "\($0.key.replacingOccurrences(of: "_", with: " ")) \($0.value)" }.joined(separator: " · "))
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if let line = run.wishlistLine {
                Text(line).font(.footnote).foregroundStyle(.secondary).accessibilityIdentifier("run-wishlist-\(run.id)")
            }
            ForEach(Array(run.skippedSources.enumerated()), id: \.offset) { _, skipped in
                Text("Skipped \(skipped.source == "wishlist" ? "Steam wishlist" : skipped.source): \(skipped.error)").font(.footnote).foregroundStyle(.orange)
            }
            if let message = run.errorMessage, !message.isEmpty {
                Text(message).font(.footnote).foregroundStyle(.red)
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var icon: String {
        switch run.status {
        case "succeeded", "completed", "success": "checkmark.circle.fill"
        case "failed": "xmark.octagon.fill"
        case "partial": "exclamationmark.circle.fill"
        default: "clock"
        }
    }

    private var color: Color {
        switch run.status {
        case "succeeded", "completed", "success": .green
        case "failed": .red
        case "partial": .orange
        default: .secondary
        }
    }
}

/// Link an unmatched store title to an IGDB game, or hide it.
struct MatchSheet: View {
    let item: UnmatchedItem
    let onChanged: () async -> Void

    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    @State private var query = ""
    @State private var results: [GameSummary] = []
    @State private var suggestions: [GameSummary] = []
    @State private var searching = false
    @State private var working = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(item.title).font(.headline)
                    Text(item.store.label).font(.footnote).foregroundStyle(.secondary)
                }
                if let error { Section { Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red) } }
                if !suggestions.isEmpty {
                    Section("Suggestions") { ForEach(suggestions) { candidateRow($0) } }
                }
                Section("IGDB search") {
                    if searching { ProgressView() }
                    ForEach(results) { candidateRow($0) }
                    if results.isEmpty && !searching { Text("Search for the right title above.").foregroundStyle(.secondary) }
                }
                Section {
                    Button("Not a game / hide", role: .destructive) { Task { await hide() } }
                        .disabled(working)
                } footer: { Text("Hidden titles stay hidden in later syncs.") }
            }
            .navigationTitle("Link title")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search IGDB")
            .onSubmit(of: .search) { Task { await search() } }
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .task {
                query = item.title
                suggestions = (try? await app.api?.candidates(for: item)) ?? []
                await search()
            }
        }
    }

    private func candidateRow(_ game: GameSummary) -> some View {
        Button { Task { await link(game) } } label: {
            HStack(spacing: 10) {
                CoverImage(url: ServerURL.image(game.coverUrl), title: game.name, cornerRadius: 4).frame(width: 36)
                VStack(alignment: .leading) {
                    Text(game.name).foregroundStyle(.primary)
                    if let year = game.releaseDate?.prefix(4) { Text(String(year)).font(.footnote).foregroundStyle(.secondary) }
                }
                Spacer()
            }
        }
        .disabled(working)
        .accessibilityLabel("Link to \(game.name)")
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, let api = app.api else { return }
        searching = true
        defer { searching = false }
        do {
            results = try await api.searchIGDB(text).map {
                GameSummary(igdbId: $0.igdbId, name: $0.name, slug: $0.slug, coverUrl: $0.coverUrl,
                            aggregatedRating: $0.aggregatedRating, releaseDate: $0.releaseDate)
            }
            error = nil
        } catch is CancellationError {
        } catch { self.error = error.userMessage }
    }

    private func link(_ game: GameSummary) async {
        guard let api = app.api else { return }
        working = true
        defer { working = false }
        do {
            try await api.match(item, igdbId: game.igdbId)
            await onChanged()
            dismiss()
        } catch { self.error = error.userMessage }
    }

    private func hide() async {
        guard let api = app.api else { return }
        working = true
        defer { working = false }
        do {
            try await api.hide(item)
            await onChanged()
            dismiss()
        } catch { self.error = error.userMessage }
    }
}
