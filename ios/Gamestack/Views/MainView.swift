import SwiftUI

/// Sidebar (iPad, Mac) or root list (iPhone) plus the detail column. Each window has its own destination,
/// search and filters.
struct MainView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(\.scenePhase) private var scenePhase
    @SceneStorage("destination") private var storedDestination = Destination.library(columnId: nil).stored
    @State private var window = WindowState()
    @State private var columnVisibility: NavigationSplitViewVisibility = .automatic

    var body: some View {
        @Bindable var window = window
        NavigationSplitView(columnVisibility: $columnVisibility) {
            SidebarView()
        } detail: {
            NavigationStack(path: $window.path) {
                switch window.destination ?? .library(columnId: nil) {
                case .library(let columnId):
                    #if DEBUG
                    if UserDefaults.standard.integer(forKey: "debugGame") > 0 { GameDetailView(igdbId: UserDefaults.standard.integer(forKey: "debugGame")) } else { LibraryView(columnId: columnId) }
                    #else
                    LibraryView(columnId: columnId)
                    #endif
                case .stats: StatsView()
                case .achievements: AchievementsScreen()
                case .upcoming: UpcomingView()
                case .sync: SyncView()
                case .settings: SettingsView()
                }
            }
            // A new stack per destination so pushed games don't linger when switching sections.
            .id(window.destination)
        }
        .overlay(alignment: .bottom) { ToastView() }
        .environment(window)
        .task {
            restoreDestination()
            library.startPolling()
            await library.load()
        }
        .onChange(of: window.destination) { _, new in
            storedDestination = (new ?? .library(columnId: nil)).stored
            window.path = NavigationPath()
            if case .library = new {} else { window.endSelecting() }
        }
        // A status that no longer exists (deleted, or another profile's) falls back to All games.
        .onChange(of: library.columns.map(\.id)) { _, ids in
            if case .library(let id?) = window.destination, !ids.isEmpty, !ids.contains(id) { window.destination = .library(columnId: nil) }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await library.load(.background) } }
        }
        .background { statusShortcuts }
        .alert("Something went wrong", isPresented: Binding(get: { library.actionError != nil }, set: { if !$0 { library.actionError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(library.actionError ?? "") }
    }

    private func restoreDestination() {
        #if DEBUG
        // Screenshot helper: `-debugDestination library|stats|sync|settings|achievements|upcoming` as a launch argument.
        switch UserDefaults.standard.string(forKey: "debugDestination") {
        case "library": window.destination = .library(columnId: nil); return
        case "stats": window.destination = .stats; return
        case "sync": window.destination = .sync; return
        case "settings": window.destination = .settings; return
        case "achievements": window.destination = .achievements; return
        case "upcoming": window.destination = .upcoming; return
        default: break
        }
        #endif
        window.destination = Destination(stored: storedDestination) ?? .library(columnId: nil)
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

struct SidebarView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @State private var dropTarget: Int?

    var body: some View {
        @Bindable var window = window
        let counts = library.counts(search: window.search, filters: window.filters)
        List(selection: $window.destination) {
            Section("Library") {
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
            }
            Section("Insights") {
                NavigationLink(value: Destination.stats) { Label("Stats", systemImage: "chart.bar.xaxis") }
                    .accessibilityIdentifier("sidebar-stats")
                NavigationLink(value: Destination.upcoming) { Label("Upcoming", systemImage: "calendar") }
                    .accessibilityIdentifier("sidebar-upcoming")
                if library.achievementsSupported {
                    NavigationLink(value: Destination.achievements) { Label("Achievements", systemImage: "trophy") }
                        .accessibilityIdentifier("sidebar-achievements")
                }
                NavigationLink(value: Destination.sync) {
                    HStack {
                        Label("Sync", systemImage: "arrow.triangle.2.circlepath")
                        Spacer()
                        if !library.syncing.isEmpty { ProgressView().controlSize(.small) }
                    }
                }
                .accessibilityIdentifier("sidebar-sync")
            }
            Section {
                NavigationLink(value: Destination.settings) { Label("Settings", systemImage: "gearshape") }
                    .accessibilityIdentifier("sidebar-settings")
            }
        }
        .navigationTitle("Gamestack")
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
