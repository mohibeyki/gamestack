import SwiftUI

struct SyncView: View {
    typealias Store = UnmatchedItem.Store

    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(SyncActivity.self) private var activity
    @Environment(\.webAuthenticationSession) private var webAuthentication

    @State private var integrations: IntegrationStatuses?
    @State private var runs: [SyncRun] = []
    @State private var unmatched: [UnmatchedItem] = []
    @State private var counts: [String: Int] = [:]
    @State private var loaded = false
    @State private var loadError: Error?
    @State private var error: String?
    @State private var notice: String?
    @State private var starting: Store?
    @State private var matching: UnmatchedItem?
    @State private var connecting: Store?
    @State private var wishlistSaving = false

    private var runningStores: Set<String> { Set(activity.running.map(\.platform)) }

    var body: some View {
        Group {
            if !loaded, let loadError {
                ErrorStateView(error: loadError) { Task { await load() } }
            } else if !loaded {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { proxy in list(scrollTo: { withAnimation { proxy.scrollTo("unmatched", anchor: .top) } }) }
            }
        }
        .navigationTitle("Sync")
        .task { await load() }
        .onChange(of: activity.running.map(\.id)) { old, new in
            guard !Set(old).subtracting(new).isEmpty else { return }
            Task { await finished(Set(old).subtracting(new)) }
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
        .sheet(item: $connecting) { store in
            ConnectionSheet(store: store, configured: configured(store), gogLoginURL: integrations?.gog?.loginUrl.flatMap(URL.init(string:))) { message in
                connecting = nil
                notice = message
                error = nil
                await load()
            }
        }
    }

    private func list(scrollTo showUnmatched: @escaping () -> Void) -> some View {
        List {
            if let error { Section { StatusMessage(error, .error).accessibilityIdentifier("sync-error") } }
            if let notice { Section { StatusMessage(notice, .success).accessibilityIdentifier("sync-notice") } }
            ForEach(Store.allCases, id: \.self) { store in
                Section {
                    card(store, showUnmatched: showUnmatched)
                } header: { if store == .steam { Text("Your stores") } } footer: {
                    if store == .steam { Text("Each store is connected for you alone. Signing in syncs them in the background.") }
                }
            }
            if let hint = setupHint {
                Section { Label(hint, systemImage: "info.circle").foregroundStyle(.secondary) }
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
            .id("unmatched")
            Section("Recent syncs") {
                if runs.isEmpty { Text("No syncs yet.").foregroundStyle(.secondary) }
                ForEach(runs) { RunRow(run: $0) }
            }
        }
    }

    private func card(_ store: Store, showUnmatched: @escaping () -> Void) -> some View {
        let info = StoreCardLogic.card(store, statuses: integrations, user: app.user)
        return StoreCardView(
            store: store, info: info, count: counts[store.rawValue] ?? 0, unmatched: unmatched.filter { $0.store == store }.count,
            lastRun: StoreCardLogic.lastRun(of: store, in: runs), stage: activity.running.first { $0.platform == store.rawValue },
            busy: starting == store || runningStores.contains(store.rawValue), canSync: StoreCardLogic.canSync(integrations),
            wishlist: store == .steam && integrations?.steam.configured == true ? wishlistBinding : nil, wishlistBusy: wishlistSaving,
            onSync: { Task { await sync(store) } }, onConfigure: { connecting = store }, onLink: { Task { await link(store) } },
            onShowUnmatched: showUnmatched)
    }

    private var wishlistBinding: Binding<Bool> {
        Binding(get: { integrations?.steam.importWishlist ?? true }, set: { on in Task { await setWishlist(on) } })
    }

    private func configured(_ store: Store) -> Bool {
        StoreCardLogic.card(store, statuses: integrations, user: app.user).state != .disconnected
    }

    /// What to do first when nothing can sync yet, or nil when a store is connected.
    private var setupHint: String? {
        guard let integrations, !Store.allCases.contains(where: { StoreCardLogic.card($0, statuses: integrations, user: app.user).isConnected }) else { return nil }
        let expired = Store.allCases.first { StoreCardLogic.card($0, statuses: integrations, user: app.user).state == .reconnect }
        if let expired { return "Your \(expired.label) sign-in has expired. Reconnect it to sync again." }
        return "Link Steam or Xbox, or connect PlayStation, GOG or Nintendo, to start syncing."
    }

    private var serverSetupMessages: [String]? {
        guard let service = integrations?.service else { return nil }
        return [service.igdb, service.steam].filter { !$0.configured }.compactMap(\.message)
    }

    // MARK: data

    private func load() async {
        guard let api = app.api else { return }
        do {
            async let integrations = api.integrations()
            async let runs = api.syncRuns()
            async let unmatched = api.unmatched()
            async let counts = api.itemCounts()
            let fresh = try await (integrations, runs, unmatched, counts)
            (self.integrations, self.runs, self.unmatched, self.counts) = fresh
            loadError = nil
            loaded = true
        } catch is CancellationError {
        } catch {
            app.handle(error)
            loadError = error
        }
    }

    /// A sync ended: show its run, the games it brought and a notice, as the web does.
    private func finished(_ runIds: Set<Int>) async {
        await load()
        await library.load(.background)
        guard let run = runs.first(where: { runIds.contains($0.id) }) else { return }
        let name = SyncProgress.storeName(run)
        if run.status == "completed" { notice = "\(name) sync completed."; error = nil }
        else if run.status == "failed" { error = "\(name) sync failed. See details below."; notice = nil }
    }

    private func sync(_ store: Store) async {
        guard let api = app.api else { return }
        starting = store
        error = nil
        notice = nil
        defer { starting = nil }
        do {
            switch try await api.startSync(store) {
            case .started(let started):
                runs = (try? await api.syncRuns()) ?? runs
                if runs.first(where: { $0.id == started.id })?.isActive == false { await finished([started.id]) } else { activity.check() }
            case .alreadyRunning:
                notice = "A \(store.label) sync is already running."
                activity.check()
            }
        } catch {
            app.handle(error)
            self.error = error.userMessage
        }
    }

    private func link(_ store: Store) async {
        switch await app.link(provider: store.rawValue, using: webAuthentication) {
        case .linked(let message): notice = message; error = nil; await load()
        case .failed(let message): error = message; notice = nil
        case .cancelled: break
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
                Text("Skipped \(skipped.source == "wishlist" ? "Steam wishlist" : skipped.source): \(skipped.error)").font(.footnote).foregroundStyle(Color.warningText)
            }
            if let message = run.errorMessage, !message.isEmpty {
                Text(message).font(.footnote).foregroundStyle(Color.errorText)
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
        case "succeeded", "completed", "success": Color.successText
        case "failed": Color.errorText
        case "partial": Color.warningText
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
                if let error { Section { StatusMessage(error, .error) } }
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
