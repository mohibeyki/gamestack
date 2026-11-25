import SwiftUI

/// Sidebar (iPad, Mac) or root list (iPhone) plus the detail column.
struct MainView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @State private var columnVisibility: NavigationSplitViewVisibility = .automatic

    var body: some View {
        @Bindable var app = app
        NavigationSplitView(columnVisibility: $columnVisibility) {
            SidebarView()
        } detail: {
            NavigationStack {
                switch app.destination ?? .library(columnId: nil) {
                case .library(let columnId):
                    #if DEBUG
                    if let id = UserDefaults.standard.object(forKey: "debugGame") as? Int { GameDetailView(igdbId: id) } else { LibraryView(columnId: columnId) }
                    #else
                    LibraryView(columnId: columnId)
                    #endif
                case .stats: StatsView()
                case .achievements: AchievementsScreen()
                case .sync: SyncView()
                case .settings: SettingsView()
                }
            }
            // A new stack per destination so pushed games don't linger when switching sections.
            .id(app.destination)
        }
        .task { await library.load() }
        .task { await library.pollWhileSyncing() }
        .alert("Something went wrong", isPresented: Binding(get: { library.actionError != nil }, set: { if !$0 { library.actionError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(library.actionError ?? "") }
    }
}

struct SidebarView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @State private var dropTarget: Int?

    var body: some View {
        @Bindable var app = app
        List(selection: $app.destination) {
            Section("Library") {
                NavigationLink(value: Destination.library(columnId: nil)) {
                    row("All games", systemImage: "square.grid.2x2", count: library.counts.all)
                }
                ForEach(library.columns) { column in
                    NavigationLink(value: Destination.library(columnId: column.id)) {
                        row(column.name, systemImage: icon(for: column.name), count: library.counts.byColumn[column.id] ?? 0)
                    }
                    .listRowBackground(dropTarget == column.id ? Color.accentColor.opacity(0.25) : nil)
                    .dropDestination(for: String.self) { items, _ in
                        guard let id = items.compactMap(DragPayload.cardId).first else { return false }
                        Task { await library.move(cardId: id, to: column) }
                        return true
                    } isTargeted: { targeted in
                        dropTarget = targeted ? column.id : (dropTarget == column.id ? nil : dropTarget)
                    }
                    .accessibilityHint("Drop a game here to move it to \(column.name)")
                }
            }
            Section("Insights") {
                NavigationLink(value: Destination.stats) { Label("Stats", systemImage: "chart.bar.xaxis") }
                if library.achievementsSupported {
                    NavigationLink(value: Destination.achievements) { Label("Achievements", systemImage: "trophy") }
                }
                NavigationLink(value: Destination.sync) {
                    HStack {
                        Label("Sync", systemImage: "arrow.triangle.2.circlepath")
                        Spacer()
                        if !library.syncing.isEmpty { ProgressView().controlSize(.small) }
                    }
                }
            }
            Section {
                NavigationLink(value: Destination.settings) { Label("Settings", systemImage: "gearshape") }
            }
        }
        .navigationTitle("Gamestack")
        .refreshable { await library.load(background: true) }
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
