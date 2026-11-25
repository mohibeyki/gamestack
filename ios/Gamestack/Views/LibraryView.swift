import SwiftUI

struct LibraryView: View {
    let columnId: Int?

    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @SceneStorage("librarySort") private var sortRaw = SortKey.manual.rawValue
    @ScaledMetric(relativeTo: .body) private var tileMinimum: CGFloat = 120
    @State private var searchPresented = false
    @State private var showingAdd = false

    private var sort: SortKey { SortKey(rawValue: sortRaw) ?? .manual }
    private var column: Column? { library.column(columnId) }
    private var title: String { columnId == nil ? "All games" : (column?.name ?? "Library") }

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
        .background {
            // Invisible: gives iPad and Mac the usual Cmd-F to jump to the search field.
            Button("Search") { searchPresented = true }
                .keyboardShortcut("f", modifiers: .command)
                .opacity(0)
                .accessibilityHidden(true)
        }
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
            Button { Task { await library.load(.manual) } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .keyboardShortcut("r", modifiers: .command)
        }
    }
}

/// One cover in the grid.
struct GameTile: View {
    let entry: Entry
    let showStatus: Bool

    @Environment(LibraryStore.self) private var library
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var dropTargeted = false

    private var card: Card { entry.card }

    var body: some View {
        NavigationLink(value: card.igdbId) {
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
            }
        }
        .buttonStyle(.plain)
        .draggable(DragPayload.text(cardId: card.id)) {
            CoverImage(url: card.coverURL, title: card.game.name).frame(width: 90)
        }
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
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityLabel)
        .accessibilityHint("Opens the game")
        .accessibilityAddTraits(.isLink)
        .accessibilityIdentifier("tile-\(card.igdbId)")
        .accessibilityActions {
            ForEach(library.columns.filter { $0.id != entry.columnId }) { column in
                Button("Move to \(column.name)") { Task { await library.move(cardId: card.id, toColumn: column.id) } }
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
