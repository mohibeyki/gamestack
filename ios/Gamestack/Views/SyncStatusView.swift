import SwiftUI

/// "Xbox sync +1" with a progress ring and "12/40": the running syncs at a glance. Opens the Sync tab.
struct SyncStatusContent: View {
    @Environment(SyncActivity.self) private var activity
    @Environment(WindowState.self) private var window

    var body: some View {
        if let current = SyncProgress.current(activity.running), let label = SyncProgress.label(activity.running) {
            let count = SyncProgress.count(current)
            Button { window.destination = .sync } label: {
                HStack(spacing: 10) {
                    if let count { ProgressView(value: Double(count.done), total: Double(count.total)).progressViewStyle(.circular).controlSize(.small) }
                    else { ProgressView().controlSize(.small) }
                    Text(label).font(.subheadline.weight(.medium)).lineLimit(1)
                    Spacer(minLength: 8)
                    if let count { Text("\(count.done)/\(count.total)").font(.footnote.monospacedDigit()).foregroundStyle(.secondary) }
                }
                .padding(.horizontal, 14)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Sync progress")
            .accessibilityValue(SyncProgress.spoken(activity.running))
            .accessibilityHint("Opens Sync")
            .accessibilityIdentifier("sync-status")
        }
    }
}

enum SyncStatusPlacement {
    static var usesTabAccessory: Bool {
        if #available(iOS 26.1, *) { true } else { false }
    }
}

/// iOS 26 and later: the tab bar's bottom accessory, shown only while a sync runs.
struct SyncStatusAccessory: ViewModifier {
    @Environment(SyncActivity.self) private var activity

    func body(content: Content) -> some View {
        if #available(iOS 26.1, *) {
            content.tabViewBottomAccessory(isEnabled: !activity.running.isEmpty) { SyncStatusContent() }
        } else {
            content
        }
    }
}

/// Before iOS 26: a capsule above the tab bar, inside each tab's content.
struct SyncStatusInset: ViewModifier {
    @Environment(SyncActivity.self) private var activity

    func body(content: Content) -> some View {
        if SyncStatusPlacement.usesTabAccessory || activity.running.isEmpty {
            content
        } else {
            content.safeAreaInset(edge: .bottom) {
                SyncStatusContent()
                    .frame(minHeight: 44)
                    .background(.regularMaterial, in: Capsule())
                    .padding(.horizontal).padding(.bottom, 8)
            }
        }
    }
}
