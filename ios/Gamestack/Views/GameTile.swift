import SwiftUI

/// Makes a cover draggable (onto a status or another cover).
private struct CoverDrag: ViewModifier {
    let cardId: Int
    let url: URL?
    let title: String

    func body(content: Content) -> some View {
        content.draggable(DragPayload.text(cardId: cardId)) { CoverImage(url: url, title: title).frame(width: 90) }
    }
}

/// What Home adds to a tile: when it was last played, and a pin for a game in the Playing status.
struct HomeTile: Hashable {
    let pinned: Bool
}

/// One cover in the grid.
struct GameTile: View {
    let entry: Entry
    let showStatus: Bool
    /// Only "My order" shows where a dropped cover lands; in other sorts a reorder drop would look like nothing happened.
    var reorders = true
    /// Set on Home: no selecting or removing there, and the tile says when the game was last played.
    var home: HomeTile?

    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var dropTargeted = false
    @State private var confirmingRemove = false

    private var card: Card { entry.card }
    private var selected: Bool { window.selected.contains(card.id) }
    private var isHidden: Bool { card.hidden == true }

    var body: some View {
        Button { tapped() } label: { tileContent }
        .buttonStyle(.plain)
        .modifier(CoverDrag(cardId: card.id, url: card.coverURL, title: card.game.name))
        .dropDestination(for: String.self) { items, _ in
            guard home == nil, !isHidden, let id = items.compactMap(DragPayload.cardId).first, id != card.id else { return false }
            if !reorders, library.columns.first(where: { $0.id == entry.columnId })?.cards.contains(where: { $0.id == id }) == true {
                library.showToast("Switch to My order to rearrange")
                return false
            }
            Task { await library.move(cardId: id, toColumn: entry.columnId, before: card.id) }
            return true
        } isTargeted: { dropTargeted = $0 }
        .contextMenu {
            Menu("Move to", systemImage: "arrow.right.square") {
                ColumnChoices(current: entry.columnId) { column in Task { await library.move(cardId: card.id, toColumn: column.id) } }
            }
            if home == nil { Button("Select", systemImage: "checkmark.circle") { toggle(forceSelecting: true) } }
            hideButton
            if home == nil { Button("Remove from library", systemImage: "trash", role: .destructive) { confirmingRemove = true } }
        }
        .removeConfirmation(of: card.game.name, isPresented: $confirmingRemove) { Task { await library.remove(cardIds: [card.id]) } }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityLabel)
        .accessibilityHint(window.selecting ? "Selects or deselects the game" : "Opens the game")
        .accessibilityAddTraits(window.selecting ? (selected ? [.isButton, .isSelected] : .isButton) : .isButton)
        .accessibilityIdentifier("tile-\(card.igdbId)")
        .accessibilityActions {
            ForEach(library.columns.filter { $0.id != entry.columnId }) { column in
                Button("Move to \(column.name)") { Task { await library.move(cardId: card.id, toColumn: column.id) } }
            }
            hideButton
            if home == nil { Button("Remove from library") { confirmingRemove = true } }
        }
    }

    private var hideButton: some View {
        Button(isHidden ? "Unhide" : "Hide", systemImage: isHidden ? "eye" : "eye.slash") { Task { await library.setHidden([card], !isHidden) } }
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
                .cardTint(card.tint)
                .overlay { if let percent = card.achievementPercent { AchievementRing(percent: percent, platinum: card.showsCompletionMark) } }
                .overlay(alignment: .topTrailing) {
                    if entry.isWishlist && !window.selecting {
                        WishlistFold().clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    }
                }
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
            if let home { lastPlayed(home) }
            if let beat = Format.timeToBeat(card.game.timeToBeat) {
                Text(beat).font(.caption2).foregroundStyle(.secondary).lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder private var badges: some View {
        VStack(alignment: .leading, spacing: 4) {
            if card.showsCompletionMark { PlatinumMark(label: card.platinumLabel) }
            if card.hasPSPlus { Badge(text: "PS Plus", tint: .blue.opacity(0.9)) }
            if let target = card.target {
                Image(systemName: ["beat": "flag.checkered", "endless": "infinity"][target] ?? "scope")
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(card.isEndless ? Color.endless : .white)
                    .padding(5)
                    .background(.black.opacity(0.55), in: Circle())
                    .accessibilityLabel("Target: \(ProgressText.targetLabel(target) ?? target)")
            }
        }
    }

    private var meta: some View {
        // At accessibility text sizes the two facts no longer fit side by side.
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2)) : AnyLayout(HStackLayout(spacing: 6))
        return layout {
            if let percent = card.achievementPercent {
                Label("\(percent)%", systemImage: "trophy").labelStyle(.titleAndIcon)
            } else {
                Text(card.storeLabel + (card.game.releaseDate.map { " · \($0.prefix(4))" } ?? ""))
            }
            if !typeSize.isAccessibilitySize { Spacer(minLength: 4) }
            Label(playtimeText, systemImage: "clock")
                .foregroundStyle(card.hoursPlayed == 0 ? Color.warningText : .secondary)
                .layoutPriority(1) // "Unplayed" matters more than the store name next to it
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .lineLimit(1)
    }

    private func lastPlayed(_ home: HomeTile) -> some View {
        HStack {
            if card.lastPlayed != .distantPast {
                Text("Played \(card.lastPlayed.formatted(.relative(presentation: .named)))")
            } else if (card.hoursPlayed ?? 0) == 0 {
                Text("Not played yet")
            }
            Spacer(minLength: 4)
            if home.pinned { Label("Pinned", systemImage: "pin.fill").labelStyle(.titleAndIcon).accessibilityHint("In your Playing status") }
        }
        .font(.caption2)
        .foregroundStyle(.secondary)
    }

    private var playtimeText: String {
        guard let hours = card.hoursPlayed else { return "—" }
        return hours > 0 ? Format.hours(hours) : "Unplayed"
    }

    private var accessibilityLabel: String {
        var parts = [card.game.name]
        if showStatus { parts.append(entry.columnName) }
        if let hours = card.hoursPlayed { parts.append(hours > 0 ? "\(Format.hours(hours)) played" : "unplayed") }
        if let percent = card.achievementPercent { parts.append("\(percent) percent of achievements earned") }
        if card.showsCompletionMark { parts.append(card.platinumLabel) }
        if entry.isWishlist, !showStatus { parts.append("wishlist") }
        if card.hasPSPlus { parts.append("PS Plus") }
        if home?.pinned == true { parts.append("pinned") }
        if isHidden { parts.append("hidden") }
        if let label = ProgressText.targetLabel(card.target) { parts.append("target: \(label)") }
        if let rating = card.userRating { parts.append("rated \(rating) out of 5") }
        return parts.joined(separator: ", ")
    }
}
