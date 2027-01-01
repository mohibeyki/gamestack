import SwiftUI

struct NotificationSettingsView: View {
    @Environment(ReleaseReminders.self) private var reminders
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        List {
            Section {
                Toggle("Release reminders", isOn: Binding(
                    get: { reminders.isOn },
                    set: { on in Task { await reminders.setEnabled(on) } }
                ))
                .disabled(reminders.permission == .denied)
                .accessibilityIdentifier("release-reminders")
                if reminders.permission == .denied, let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                    Text("Notifications are off for Gamestack in iOS Settings.").foregroundStyle(.secondary)
                    Link("Open iOS Settings", destination: url)
                }
            } footer: { Text("Get a notification at 10:00 on the day a Wishlist game comes out.") }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Notifications")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: scenePhase) { await reminders.refreshPermission() }
    }
}
