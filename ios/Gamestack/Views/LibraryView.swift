import SwiftUI

struct LibraryView: View {
    let columnId: Int?

    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @SceneStorage("librarySort") private var sortRaw = (Debug.sort ?? SortKey.standard).rawValue
    @ScaledMetric(relativeTo: .body) private var tileMinimum: CGFloat = 120
    @State private var searchPresented = false
    @State private var showingAdd = false
    @State private var showingPick = false
    @State private var confirmingRemoveSelected = false
    /// A bulk move or removal is on its way: the selection bar waits for it.
    @State private var working = false

    private var sort: SortKey { SortKey(rawValue: sortRaw) ?? .standard }
    private var column: Column? { library.column(columnId) }
    private var title: String { columnId == nil ? "All games" : (column?.name ?? "Library") }

    /// Selected games that are in this view (a search or filter can hide some).
    private var selectedEntries: [Entry] { entries.filter { window.selected.contains($0.id) } }
    private var selectedCount: Int { selectedEntries.count }

    private var entries: [Entry] {
        library.entries(columnId: columnId, search: window.search, filters: window.filters, sort: sort)
    }

    var body: some View {
        @Bindable var window = window
        Group {
            switch library.phase {
            case .failed where library.board == nil:
                ErrorStateView(error: library.loadError ?? APIError.unreachable("")) { Task { await library.load(.manual) } }
            case .idle, .loading:
                if library.board == nil {
                    ProgressView("Loading your library…").frame(maxWidth: .infinity, maxHeight: .infinity)
                } else { content }
            default:
                content
            }
        }
        .navigationTitle(title)
        .searchable(text: $window.search, isPresented: $searchPresented, prompt: "Search \(title.lowercased())")
        .toolbar { toolbar }
        .sheet(isPresented: $showingAdd) { AddGameView(columnId: columnId) }
        .sheet(isPresented: $showingPick) { PickView() }
        .safeAreaInset(edge: .bottom, spacing: 0) { if window.selecting { selectionBar } }
        .removeConfirmation(of: "\(selectedCount) \(selectedCount == 1 ? "game" : "games")", several: true, isPresented: $confirmingRemoveSelected) {
            Task { await removeSelected() }
        }
        .background {
            // Invisible: gives iPad and Mac the usual Cmd-F to jump to the search field.
            Button("Search") { searchPresented = true }
                .keyboardShortcut("f", modifiers: .command)
                .opacity(0)
                .accessibilityHidden(true)
        }
        .background { menuShortcuts }
    }

    @ViewBuilder private var content: some View {
        let entries = self.entries
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: tileMinimum, maximum: max(200, tileMinimum)), spacing: 14)], spacing: 20) {
                ForEach(entries) { entry in
                    GameTile(entry: entry, showStatus: columnId == nil, reorders: sort == .manual)
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 12)
            if entries.isEmpty { emptyState }
        }
        .refreshable { await library.load(.manual) }
        .safeAreaInset(edge: .top, spacing: 0) { banners }
        .animation(.default, value: entries.map(\.id))
        .background { ModifierTracker().frame(width: 0, height: 0).accessibilityHidden(true) }
        .onChange(of: entries.map(\.id), initial: true) { _, ids in window.visibleIds = ids }
    }

    @ViewBuilder private var banners: some View {
        VStack(spacing: 6) {
            if let since = library.offlineSince {
                Label {
                    Text("Offline · updated \(since, format: .relative(presentation: .named))")
                } icon: {
                    Image(systemName: "wifi.slash")
                }
                .font(.footnote.weight(.medium))
                .padding(.horizontal, 12).padding(.vertical, 6)
                .background(.orange.opacity(0.2), in: Capsule())
            }
            if let message = Format.syncingMessage(library.syncing) {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(message).font(.footnote.weight(.medium))
                }
                .padding(.horizontal, 12).padding(.vertical, 6)
                .background(.regularMaterial, in: Capsule())
                .accessibilityElement(children: .combine)
            }
            ForEach(notices, id: \.self) { notice in
                Button { window.destination = .sync } label: {
                    Label("\(notice) Reconnect on the web.", systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(.orange.opacity(0.2), in: Capsule())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.top, 6)
        .frame(maxWidth: .infinity)
    }

    private var notices: [String] {
        [ConnectionNotice.psn(library.integrations?.psn), ConnectionNotice.gog(library.integrations?.gog)].compactMap { $0 }
    }

    @ViewBuilder private var emptyState: some View {
        if window.search.isEmpty && window.filters.isEmpty {
            ContentUnavailableView {
                Label(columnId == nil ? "No games yet" : "Nothing in \(title)", systemImage: "gamecontroller")
            } description: {
                Text("Add a game from IGDB, or connect a store on the Sync page to import your library.")
            } actions: {
                Button("Add game") { showingAdd = true }
            }
            .padding(.top, 60)
        } else {
            ContentUnavailableView.search(text: window.search)
                .padding(.top, 60)
        }
    }

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        if window.selecting {
            ToolbarItemGroup(placement: .primaryAction) {
                Button(selectedCount == entries.count ? "Clear" : "Select all") {
                    window.selected = selectedCount == entries.count ? [] : Set(entries.map(\.id))
                }
                .accessibilityIdentifier("select-all")
                Button("Done") { window.endSelecting() }
                    .fontWeight(.semibold)
                    .accessibilityIdentifier("select-done")
            }
        } else {
            ToolbarItemGroup(placement: .primaryAction) {
                Menu {
                    ForEach(FilterKey.allCases) { filter in
                        Toggle(filter.label, isOn: Binding(
                            get: { window.filters.contains(filter) },
                            set: { on in if on { window.filters.insert(filter) } else { window.filters.remove(filter) } }
                        ))
                    }
                    if !window.filters.isEmpty {
                        Divider()
                        Button("Clear filters", role: .destructive) { window.filters = [] }
                    }
                } label: {
                    Label("Filter", systemImage: window.filters.isEmpty ? "line.3.horizontal.decrease.circle" : "line.3.horizontal.decrease.circle.fill")
                }
                Menu {
                    Picker("Sort", selection: $sortRaw) {
                        ForEach(SortKey.allCases) { Text($0.label).tag($0.rawValue) }
                    }
                } label: { Label("Sort", systemImage: "arrow.up.arrow.down") }
                Button { showingAdd = true } label: { Label("Add game", systemImage: "plus") }
                    .keyboardShortcut("n", modifiers: .command)
                // Select, Pick for me and Refresh live in a menu: six buttons do not fit a phone's navigation bar.
                Menu {
                    Button { window.selecting = true } label: { Label("Select", systemImage: "checkmark.circle") }
                    Button { showingPick = true } label: { Label("Pick for me", systemImage: "dice") }
                        .disabled(pickIsEmpty)
                    Button { Task { await library.load(.manual) } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                } label: { Label("More", systemImage: "ellipsis.circle") }
            }
        }
    }

    /// Cmd-Shift-S, Cmd-P and Cmd-R. Shortcuts of buttons inside a toolbar Menu may not register until the menu has
    /// been opened, so the keys live on invisible buttons (like the status shortcuts in MainView). Their titles differ from the menu items', so a menu item is never ambiguous.
    private var menuShortcuts: some View {
        Group {
            Button("Select games") { if !window.selecting { window.selecting = true } }
                .keyboardShortcut("s", modifiers: [.command, .shift])
            Button("Pick a game") { if !pickIsEmpty { showingPick = true } }
                .keyboardShortcut("p", modifiers: .command)
            Button("Refresh library") { Task { await library.load(.manual) } }
                .keyboardShortcut("r", modifiers: .command)
        }
        .opacity(0)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    private var pickIsEmpty: Bool { LibraryLogic.pickCandidates(in: library.columns).cards.isEmpty }

    // MARK: selection

    private var selectionBar: some View {
        HStack(spacing: 12) {
            Text("\(selectedCount) selected").font(.subheadline.weight(.semibold)).monospacedDigit()
                .accessibilityIdentifier("selection-count")
            Spacer(minLength: 4)
            Menu {
                ColumnChoices { column in Task { await moveSelected(to: column) } }
            } label: { Label("Move to…", systemImage: "arrow.right.square").lineLimit(1).fixedSize() }
                .buttonStyle(.borderedProminent)
                .disabled(selectedCount == 0 || working)
                .accessibilityIdentifier("selection-move")
            Button(role: .destructive) { confirmingRemoveSelected = true } label: { Label("Remove", systemImage: "trash").labelStyle(.iconOnly) }
                .buttonStyle(.bordered)
                .disabled(selectedCount == 0 || working)
                .accessibilityIdentifier("selection-remove")
        }
        .padding(.horizontal).padding(.vertical, 10)
        .background(.bar)
        .overlay(alignment: .top) { Divider() }
    }

    private func moveSelected(to column: Column) async {
        let chosen = selectedEntries.filter { $0.columnId != column.id }
        guard !chosen.isEmpty else {
            library.actionError = "The selected games are already in \(column.name)."
            return
        }
        working = true
        defer { working = false }
        if await library.moveMany(cardIds: chosen.map(\.id), toColumn: column.id) > 0 { window.endSelecting() }
    }

    private func removeSelected() async {
        working = true
        defer { working = false }
        if await library.remove(cardIds: selectedEntries.map(\.id)) { window.endSelecting() }
        else { window.selected = window.selected.intersection(library.columns.flatMap(\.cards).map(\.id)) }
    }
}
