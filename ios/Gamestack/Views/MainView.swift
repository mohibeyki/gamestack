import SwiftUI

struct MainView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(SyncActivity.self) private var activity
    @SceneStorage("destination") private var storedDestination = Destination.home.stored
    @State private var window = WindowState()

    var body: some View {
        @Bindable var window = window
        TabView(selection: $window.tab) {
            ForEach(AppTab.allCases) { tab in
                Tab(tab.title, systemImage: tab.symbol, value: tab) {
                    TabContent(tab: tab)
                        .overlay(alignment: .bottom) { if window.tab == tab { ToastView() } }
                }
                .accessibilityIdentifier("tab-\(tab.rawValue)")
            }
        }
        .tabViewStyle(.sidebarAdaptable)
        .modifier(SyncStatusAccessory())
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

private struct TabContent: View {
    let tab: AppTab
    @Environment(WindowState.self) private var window
    @State private var compactColumn = NavigationSplitViewColumn.detail
    @ScaledMetric(relativeTo: .body) private var statusColumnWidth = 240
    @State private var path = NavigationPath()

    var body: some View {
        @Bindable var window = window
        if tab == .home || tab == .library {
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
        tab == .settings ? SettingsPage.path(for: destination) : nil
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
            .navigationDestination(for: PlayNextRoute.self) { _ in PlayNextView() }
    }
}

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

enum DragPayload {
    static func text(cardId: Int) -> String { "gamestack-card:\(cardId)" }
    static func cardId(_ text: String) -> Int? {
        guard text.hasPrefix("gamestack-card:") else { return nil }
        return Int(text.dropFirst("gamestack-card:".count))
    }
}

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
                .padding(.bottom, window.selecting ? 72 : 16)
                .transition(.move(edge: .bottom).combined(with: .opacity))
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("toast")
            }
        }
        .padding(.horizontal)
        .animation(.default, value: library.toast?.id)
    }
}
