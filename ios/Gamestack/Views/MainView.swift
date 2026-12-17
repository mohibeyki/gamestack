import SwiftUI

/// The tabs: a tab bar on iPhone, a sidebar on iPad and Mac. Each window has its own destination, search and filters.
struct MainView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(SyncActivity.self) private var activity
    @SceneStorage("destination") private var storedDestination = Destination.home.stored
    @State private var window = WindowState()
    /// Play together is a tab (so a sidebar row) on iPad; on iPhone a sixth tab would create More, so Home has a button.
    @Environment(\.horizontalSizeClass) private var sizeClass

    var body: some View {
        @Bindable var window = window
        TabView(selection: $window.tab) {
            ForEach(AppTab.allCases.filter { $0 != .together || sizeClass == .regular }) { tab in
                Tab(tab.title, systemImage: tab.symbol, value: tab) {
                    TabContent(tab: tab)
                }
                .accessibilityIdentifier("tab-\(tab.rawValue)")
            }
        }
        .tabViewStyle(.sidebarAdaptable)
        .modifier(SyncStatusAccessory())
        .overlay(alignment: .bottom) { ToastView() }
        .environment(window)
        .task {
            if app.pendingGameId == nil { restoreDestination() }
            openPendingGame()
            library.startPolling()
            activity.check()
            await library.load()
        }
        .onChange(of: window.destination) { _, new in
            if let new { storedDestination = new.stored }
            window.path = NavigationPath()
            if new?.isLibrary != true { window.endSelecting() }
        }
        // A status that no longer exists (deleted, or another account's) falls back to All games; so does Hidden once nothing is hidden.
        .onChange(of: library.columns.map(\.id)) { _, ids in
            if case .library(let id?) = window.destination, !ids.isEmpty, !ids.contains(id) { window.destination = .library(columnId: nil) }
        }
        .onChange(of: library.hasHidden) { _, hasHidden in
            if window.destination == .hidden, !hasHidden { window.destination = .library(columnId: nil) }
        }
        .onChange(of: app.refreshError) { _, message in
            guard let message else { return }
            library.actionError = message
        }
        .onChange(of: app.pendingGameId) { openPendingGame() }
        .background { statusShortcuts }
        .alert("Something went wrong", isPresented: Binding(get: { library.actionError != nil }, set: { if !$0 { library.actionError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(library.actionError ?? "") }
    }

    private func openPendingGame() {
        guard let igdbId = app.pendingGameId else { return }
        app.pendingGameId = nil
        window.tab = .home
        Task { window.path = NavigationPath([igdbId]) }
    }

    private func restoreDestination() {
        window.destination = Debug.destination ?? Destination(stored: storedDestination) ?? .home
    }

    /// Cmd-0 shows All games, Cmd-1 to Cmd-9 the first nine statuses, in sidebar order (iPad and Mac keyboards).
    private var statusShortcuts: some View {
        Group {
            Button("All games") { window.destination = .library(columnId: nil) }
                .keyboardShortcut("0", modifiers: .command)
            ForEach(Array(library.columns.prefix(9).enumerated()), id: \.element.id) { index, column in
                Button(column.name) { window.destination = .library(columnId: column.id) }
                    .keyboardShortcut(KeyEquivalent(Character(String(index + 1))), modifiers: .command)
            }
        }
        .opacity(0)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// One tab's screen in its own navigation stack. The Library has the status list beside (iPad) or behind (iPhone) the grid.
private struct TabContent: View {
    let tab: AppTab
    @Environment(WindowState.self) private var window
    @State private var compactColumn = NavigationSplitViewColumn.detail
    @ScaledMetric(relativeTo: .body) private var statusColumnWidth = 240
    /// Stats and Settings push their own pages (Achievements, Progress, Sync, Account); a destination opens one.
    @State private var path = NavigationPath()

    var body: some View {
        @Bindable var window = window
        if tab == .home || tab == .library {
            // Home and Library share the window's path, so only the selected one is built (a pushed game does not linger).
            if window.tab == tab { selected } else { Color.clear }
        } else {
            NavigationStack(path: $path) { screen.gameDestinations() }
                .modifier(SyncStatusInset())
                .onChange(of: window.destination, initial: true) { _, destination in
                    if let pushed = pushedPath(for: destination) { path = pushed }
                }
                .onChange(of: path.isEmpty) { _, isEmpty in
                    if isEmpty, pushedPath(for: window.destination) != nil { window.destination = tab.destination }
                }
                .onChange(of: window.tab) { _, selectedTab in
                    if selectedTab != tab { path = NavigationPath() }
                }
        }
    }

    private func pushedPath(for destination: Destination?) -> NavigationPath? {
        switch tab {
        case .stats: StatsPage(destination).map { NavigationPath([$0]) }
        case .settings: SettingsPage(destination).map { NavigationPath([$0]) }
        default: nil
        }
    }

    @ViewBuilder private var selected: some View {
        @Bindable var window = window
        if tab == .library {
            NavigationSplitView(preferredCompactColumn: $compactColumn) {
                StatusListView().navigationSplitViewColumnWidth(min: statusColumnWidth * 0.85, ideal: statusColumnWidth, max: statusColumnWidth * 1.25)
            } detail: {
                NavigationStack(path: $window.path) { library.gameDestinations() }.modifier(SyncStatusInset())
            }
        } else {
            NavigationStack(path: $window.path) { screen.gameDestinations() }.modifier(SyncStatusInset())
        }
    }

    @ViewBuilder private var screen: some View {
        switch tab {
        case .home: HomeView()
        case .library: library
        case .upcoming: UpcomingView()
        case .together: TogetherView()
        case .stats: StatsView()
        case .settings: SettingsView()
        }
    }

    @ViewBuilder private var library: some View {
        if let game = Debug.game { GameDetailView(igdbId: game) }
        else if window.destination == .hidden { LibraryView(columnId: nil, hidden: true) }
        else if case .library(let columnId) = window.destination { LibraryView(columnId: columnId) }
        else { LibraryView(columnId: nil) }
    }
}

private extension View {
    func gameDestinations() -> some View {
        navigationDestination(for: Int.self) { GameDetailView(igdbId: $0) }
            .navigationDestination(for: TogetherRoute.self) { _ in TogetherView() }
    }
}

/// The Library's second level: All games, each status and, while any game is hidden, Hidden.
struct StatusListView: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @State private var dropTarget: Int?

    var body: some View {
        @Bindable var window = window
        let counts = library.counts(search: window.search, filters: window.filters)
        List(selection: $window.destination) {
            Section {
                NavigationLink(value: Destination.library(columnId: nil)) {
                    row("All games", systemImage: "square.grid.2x2", count: counts.all)
                }
                .accessibilityIdentifier("sidebar-all")
                ForEach(library.columns) { column in
                    NavigationLink(value: Destination.library(columnId: column.id)) {
                        row(column.name, systemImage: icon(for: column.name), count: counts.byColumn[column.id] ?? 0)
                    }
                    .accessibilityIdentifier("sidebar-status-\(column.name)")
                    .listRowBackground(dropTarget == column.id ? Color.accentColor.opacity(0.25) : nil)
                    .dropDestination(for: String.self) { items, _ in
                        guard let id = items.compactMap(DragPayload.cardId).first else { return false }
                        Task { await library.move(cardId: id, toColumn: column.id) }
                        return true
                    } isTargeted: { targeted in
                        dropTarget = targeted ? column.id : (dropTarget == column.id ? nil : dropTarget)
                    }
                    .accessibilityHint("Drop a game here to move it to \(column.name)")
                }
                if library.hasHidden {
                    NavigationLink(value: Destination.hidden) {
                        row("Hidden", systemImage: "eye.slash", count: counts.hidden)
                    }
                    .accessibilityIdentifier("sidebar-hidden")
                }
            }
        }
        .navigationTitle("Library")
        .refreshable { await library.load(.manual) }
        .overlay {
            if library.phase == .loading && library.board == nil { ProgressView() }
        }
    }

    private func row(_ title: String, systemImage: String, count: Int) -> some View {
        HStack {
            Label(title, systemImage: systemImage)
            Spacer()
            Text(count, format: .number)
                .font(.footnote.monospacedDigit())
                .foregroundStyle(.secondary)
                .accessibilityLabel("\(count) games")
        }
    }

    private func icon(for name: String) -> String {
        switch name.lowercased() {
        case "wishlist": "heart"
        case "owned": "shippingbox"
        case "playlist": "play.square"
        case "finished": "checkmark.circle"
        case "completed": "trophy"
        case "gave up": "hand.raised"
        case "not gonna bother": "nosign"
        default: "folder"
        }
    }
}

/// Cards are dragged as plain text `gamestack-card:<id>`, which every drop target can parse.
enum DragPayload {
    static func text(cardId: Int) -> String { "gamestack-card:\(cardId)" }
    static func cardId(_ text: String) -> Int? {
        guard text.hasPrefix("gamestack-card:") else { return nil }
        return Int(text.dropFirst("gamestack-card:".count))
    }
}

/// The message (with Undo) the store shows after a bulk move or a removal.
struct ToastView: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

    var body: some View {
        ZStack {
            if let toast = library.toast {
                HStack(spacing: 12) {
                    Text(toast.message).font(.subheadline).lineLimit(3)
                    if let undo = toast.undo {
                        Button("Undo") { Task { await undo() } }
                            .font(.subheadline.weight(.semibold))
                            .accessibilityIdentifier("toast-undo")
                    }
                    Button { library.dismissToast() } label: { Image(systemName: "xmark").font(.footnote.weight(.semibold)) }
                        .accessibilityLabel("Dismiss")
                }
                .padding(.horizontal, 16).padding(.vertical, 12)
                .background(.regularMaterial, in: Capsule())
                .shadow(radius: 8, y: 2)
                .padding(.bottom, window.selecting ? 72 : 16) // above the selection bar
                .transition(.move(edge: .bottom).combined(with: .opacity))
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("toast")
            }
        }
        .padding(.horizontal)
        .animation(.default, value: library.toast?.id)
    }
}
