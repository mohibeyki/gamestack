import SwiftUI

extension UnmatchedItem.Store {
    var symbol: String {
        switch self {
        case .steam: "gamecontroller"
        case .psn: "playstation.logo"
        case .gog: "shippingbox"
        case .nintendo: "gamecontroller.fill"
        case .xbox: "xbox.logo"
        }
    }
}

/// One store on the Sync screen: status, last sync, live progress and the actions that fit the state.
struct StoreCardView: View {
    typealias Logic = StoreCardLogic

    let store: UnmatchedItem.Store
    let info: StoreCardInfo
    let count: Int
    let unmatched: Int
    let lastRun: SyncRun?
    let stage: SyncRun?
    let busy: Bool
    let canSync: Bool
    let wishlist: Binding<Bool>?
    let wishlistBusy: Bool
    let onSync: () -> Void
    let onConfigure: () -> Void
    let onLink: () -> Void
    let onShowUnmatched: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                Image(systemName: store.symbol).font(.title2).frame(width: 32).foregroundStyle(.tint).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(store.label).font(.headline)
                    Label(info.state.label, systemImage: info.isConnected ? "checkmark.circle.fill" : "circle")
                        .font(.footnote).foregroundStyle(info.isConnected ? Color.successText : .secondary)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(info.state.label)
                        .accessibilityIdentifier("store-state-\(store.rawValue)")
                }
            }
            Text(Logic.blurbs[store] ?? "").font(.subheadline).foregroundStyle(.secondary)
            if let identity = info.identity { Text(identity).font(.footnote).foregroundStyle(.secondary) }
            if let warning = info.warning { Text(warning).font(.footnote).foregroundStyle(Color.errorText) }
            if info.isConnected { connectedDetails }
            if let wishlist { Toggle("Import Steam wishlist", isOn: wishlist).disabled(wishlistBusy).accessibilityIdentifier("wishlist-toggle") }
            actions
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("store-card-\(store.rawValue)")
    }

    @ViewBuilder private var connectedDetails: some View {
        Text(Logic.syncLine(lastRun: lastRun, count: count)).font(.footnote).foregroundStyle(.secondary)
        if let stage {
            Label(SyncProgress.stageText(stage), systemImage: "arrow.triangle.2.circlepath").font(.footnote).foregroundStyle(.tint)
                .accessibilityIdentifier("store-stage-\(store.rawValue)")
            if let count = SyncProgress.count(stage) {
                ProgressView(value: Double(count.done), total: Double(count.total)).tint(.accentColor)
                    .accessibilityIdentifier("store-stage-bar-\(store.rawValue)")
            }
        }
        if let message = lastRun?.errorMessage, !message.isEmpty { Text(message).font(.footnote).foregroundStyle(Color.errorText) }
        if let lastRun, lastRun.status != "failed" {
            ForEach(Array(Logic.runNotes(lastRun).enumerated()), id: \.offset) { _, note in
                Text(note.text).font(.footnote).foregroundStyle(note.isWarning ? Color.warningText : .secondary)
            }
        }
        if unmatched > 0 {
            Button(Logic.needsMatchLabel(unmatched), action: onShowUnmatched).font(.footnote).buttonStyle(.borderless)
                .accessibilityIdentifier("needs-match-\(store.rawValue)")
        }
    }

    private var actions: some View {
        ReflowStack {
            ForEach(Logic.actions(store, info), id: \.self) { actionButton($0) }
        }
        .padding(.top, 2)
    }

    @ViewBuilder private func actionButton(_ action: Logic.Action) -> some View {
        switch action {
        case .sync:
            Button(action: onSync) {
                if busy {
                    HStack(spacing: 6) { ProgressView().controlSize(.small); Text("Syncing…") }
                } else {
                    Label("Sync now", systemImage: "arrow.triangle.2.circlepath")
                }
            }
            .buttonStyle(.bordered)
            .tint(.accentColor)
            .disabled(busy || !canSync)
            .accessibilityLabel(busy ? "Syncing \(store.label)" : "Sync \(store.label) now")
            .accessibilityIdentifier("sync-\(store.rawValue)")
        case .link(let title):
            Button(title, action: onLink)
                .buttonStyle(.borderedProminent)
                .accessibilityLabel(title.hasPrefix("Link") ? title : "\(title) \(store.label)")
                .accessibilityIdentifier("link-\(store.rawValue)")
        case .configure(let title):
            Button(title, systemImage: "gearshape", action: onConfigure)
                .buttonStyle(.bordered)
                .accessibilityLabel("\(title) \(store.label)")
                .accessibilityIdentifier("configure-\(store.rawValue)")
        }
    }
}
