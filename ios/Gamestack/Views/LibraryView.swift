import SwiftUI

struct LibraryView: View {
    let columnId: Int?

    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @SceneStorage("librarySort") private var sortRaw = SortKey.manual.rawValue
    @ScaledMetric(relativeTo: .body) private var tileMinimum: CGFloat = 120
    @State private var searchPresented = false
    @State private var showingAdd = false
    @State private var showingPick = false
    @State private var confirmingRemoveSelected = false
    /// A bulk move or removal is on its way: the selection bar waits for it.
    @State private var working = false

    private var sort: SortKey { SortKey(rawValue: sortRaw) ?? .manual }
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
            case .failed(let message, let unreachable) where library.board == nil:
                ErrorStateView(message: message, unreachable: unreachable) { Task { await library.load(.manual) } }
            case .idle, .loading:
                if library.board == nil {
                    ProgressView("Loading your library…").frame(maxWidth: .infinity, maxHeight: .infinity)
                } else { content }
            default:
                content
            }
        }
        .navigationTitle(title)
        .navigationDestination(for: Int.self) { GameDetailView(igdbId: $0) }
        .searchable(text: $window.search, isPresented: $searchPresented, prompt: "Search \(title.lowercased())")
        .toolbar { toolbar }
        .sheet(isPresented: $showingAdd) { AddGameView(columnId: columnId) }
        .sheet(isPresented: $showingPick) { PickView() }
        .safeAreaInset(edge: .bottom, spacing: 0) { if window.selecting { selectionBar } }
        .confirmationDialog("Remove \(selectedCount) \(selectedCount == 1 ? "game" : "games") from your library?",
                            isPresented: $confirmingRemoveSelected, titleVisibility: .visible) {
            Button("Remove from library", role: .destructive) { Task { await removeSelected() } }
        } message: { Text("Syncs won't add them back. Add them again later to restore their notes, ratings and finish dates.") }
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
                    GameTile(entry: entry, showStatus: columnId == nil)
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
                ForEach(library.columns) { column in
                    Button(column.name) { Task { await moveSelected(to: column) } }
                }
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

/// Makes a cover draggable (onto a status or another cover). UI tests that open the context menu launch with
/// `-debugNoDrag YES`: XCUITest's long press starts the drag lift and the menu together, and the app then never
/// reports its animations as complete (a 60 s wait per step).
private struct CoverDrag: ViewModifier {
    let cardId: Int
    let url: URL?
    let title: String

    private var enabled: Bool {
        #if DEBUG
        !UserDefaults.standard.bool(forKey: "debugNoDrag")
        #else
        true
        #endif
    }

    @ViewBuilder func body(content: Content) -> some View {
        if enabled {
            content.draggable(DragPayload.text(cardId: cardId)) { CoverImage(url: url, title: title).frame(width: 90) }
        } else {
            content
        }
    }
}

/// One cover in the grid.
struct GameTile: View {
    let entry: Entry
    let showStatus: Bool

    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var dropTargeted = false
    @State private var confirmingRemove = false

    private var card: Card { entry.card }
    private var selected: Bool { window.selected.contains(card.id) }

    var body: some View {
        Button { tapped() } label: { tileContent }
        .buttonStyle(.plain)
        .modifier(CoverDrag(cardId: card.id, url: card.coverURL, title: card.game.name))
        .dropDestination(for: String.self) { items, _ in
            guard let id = items.compactMap(DragPayload.cardId).first, id != card.id else { return false }
            Task { await library.move(cardId: id, toColumn: entry.columnId, before: card.id) }
            return true
        } isTargeted: { dropTargeted = $0 }
        .contextMenu {
            Menu("Move to", systemImage: "arrow.right.square") {
                ForEach(library.columns) { column in
                    Button {
                        Task { await library.move(cardId: card.id, toColumn: column.id) }
                    } label: {
                        if column.id == entry.columnId { Label(column.name, systemImage: "checkmark") } else { Text(column.name) }
                    }
                    .disabled(column.id == entry.columnId)
                }
            }
            Button("Select", systemImage: "checkmark.circle") { toggle(forceSelecting: true) }
            Button("Remove from library", systemImage: "trash", role: .destructive) { confirmingRemove = true }
        }
        .confirmationDialog("Remove \(card.game.name) from your library?", isPresented: $confirmingRemove, titleVisibility: .visible) {
            Button("Remove from library", role: .destructive) { Task { await library.remove(cardIds: [card.id]) } }
        } message: { Text("Syncs won't add it back. Add it again later to restore its notes, rating and finish date.") }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityLabel)
        .accessibilityHint(window.selecting ? "Selects or deselects the game" : "Opens the game")
        .accessibilityAddTraits(window.selecting ? (selected ? [.isButton, .isSelected] : .isButton) : .isLink)
        .accessibilityIdentifier("tile-\(card.igdbId)")
        .accessibilityActions {
            ForEach(library.columns.filter { $0.id != entry.columnId }) { column in
                Button("Move to \(column.name)") { Task { await library.move(cardId: card.id, toColumn: column.id) } }
            }
            Button("Remove from library") { confirmingRemove = true }
        }
    }

    /// Opens the game, or selects it in select mode. With Cmd held (iPad and Mac keyboards) a tap selects without
    /// opening; with Shift it extends the selection from the last cover toggled.
    private func tapped() {
        if ModifierKeys.flags.contains(.shift), window.anchor != nil { extend() }
        else if window.selecting || ModifierKeys.flags.contains(.command) || ModifierKeys.flags.contains(.shift) { toggle(forceSelecting: true) }
        else { window.path.append(card.igdbId) }
    }

    private func toggle(forceSelecting: Bool = false) {
        if forceSelecting { window.selecting = true }
        if window.selected.contains(card.id) { window.selected.remove(card.id) } else { window.selected.insert(card.id) }
        window.anchor = card.id
    }

    /// Shift-click: selects every cover between the last one toggled and this one, in the order shown.
    private func extend() {
        guard let anchor = window.anchor else { toggle(forceSelecting: true); return }
        window.selecting = true
        let ids = window.visibleIds
        guard let from = ids.firstIndex(of: anchor), let to = ids.firstIndex(of: card.id) else { toggle(forceSelecting: true); return }
        window.selected.formUnion(ids[min(from, to)...max(from, to)])
    }

    private var tileContent: some View {
        VStack(alignment: .leading, spacing: 6) {
            CoverImage(url: card.coverURL, title: card.game.name)
                .overlay(alignment: .topLeading) { badges.padding(6) }
                .overlay(alignment: .bottomLeading) {
                    if showStatus { Badge(text: entry.columnName).padding(6) }
                }
                .overlay(alignment: .bottomTrailing) {
                    if let rating = card.userRating {
                        Badge(text: "\(rating)/5", systemImage: "star.fill", tint: .orange.opacity(0.9)).padding(6)
                    }
                }
                .overlay(alignment: .topTrailing) {
                    if window.selecting {
                        Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                            .font(.title2)
                            .symbolRenderingMode(.palette)
                            .foregroundStyle(selected ? Color.white : Color.white.opacity(0.9), selected ? Color.accentColor : Color.black.opacity(0.35))
                            .padding(6)
                    }
                }
                .overlay {
                    if selected {
                        RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Color.accentColor, lineWidth: 3)
                    }
                }
                .contentShape(.hoverEffect, RoundedRectangle(cornerRadius: 10, style: .continuous))
                .hoverEffect(.lift)
                .overlay {
                    // Another cover dragged over this one: dropping puts it in front of this one.
                    if dropTargeted {
                        RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Color.accentColor, lineWidth: 3)
                    }
                }
            Text(card.game.name)
                .font(.subheadline.weight(.semibold))
                .lineLimit(2, reservesSpace: true)
                .multilineTextAlignment(.leading)
            meta
            if let beat = Format.timeToBeat(card.game.timeToBeat) {
                Text(beat).font(.caption2).foregroundStyle(.secondary).lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder private var badges: some View {
        VStack(alignment: .leading, spacing: 4) {
            if card.hasPlatinum { Badge(text: "Platinum", systemImage: "trophy.fill", tint: .indigo.opacity(0.9)) }
            else if card.isCompleted { Badge(text: "100%", systemImage: "trophy.fill", tint: .indigo.opacity(0.9)) }
            if card.hasPSPlus { Badge(text: "PS Plus", tint: .blue.opacity(0.9)) }
        }
    }

    private var meta: some View {
        // At accessibility text sizes the two facts no longer fit side by side.
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2)) : AnyLayout(HStackLayout(spacing: 6))
        return layout {
            if let progress = card.trophyProgress {
                Label("\(progress)%", systemImage: "trophy").labelStyle(.titleAndIcon)
            } else {
                Text(card.storeLabel)
            }
            if !typeSize.isAccessibilitySize { Spacer(minLength: 4) }
            Label(playtimeText, systemImage: "clock")
                .foregroundStyle(card.hoursPlayed == 0 ? .orange : .secondary)
                .layoutPriority(1) // "Unplayed" matters more than the store name next to it
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .lineLimit(1)
    }

    private var playtimeText: String {
        guard let hours = card.hoursPlayed else { return "—" }
        return hours > 0 ? Format.hours(hours) : "Unplayed"
    }

    private var accessibilityLabel: String {
        var parts = [card.game.name]
        if showStatus { parts.append(entry.columnName) }
        if let hours = card.hoursPlayed { parts.append(hours > 0 ? "\(Format.hours(hours)) played" : "unplayed") }
        if let progress = card.trophyProgress { parts.append("\(progress) percent trophies") }
        if card.hasPlatinum { parts.append("platinum") } else if card.isCompleted { parts.append("100 percent") }
        if let rating = card.userRating { parts.append("rated \(rating) out of 5") }
        return parts.joined(separator: ", ")
    }
}
