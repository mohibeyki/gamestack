import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @State private var showingServer = false
    @State private var confirmingDisconnect = false
    @State private var cacheCleared = false

    var body: some View {
        Form {
            Section("Library") {
                NavigationLink { StatusesView() } label: { Label("Statuses", systemImage: "list.bullet.rectangle") }
            }
            Section("Server") {
                LabeledContent("Address") {
                    Text(app.serverURL?.absoluteString ?? "—").textSelection(.enabled).foregroundStyle(.secondary)
                }
                Button("Change server…", systemImage: "server.rack") { showingServer = true }
                if let url = app.serverURL { Link(destination: url) { Label("Open web app", systemImage: "safari") } }
            }
            Section {
                Button(cacheCleared ? "Cache cleared" : "Clear cover cache", systemImage: "photo.stack") {
                    AppSession.shared.configuration.urlCache?.removeAllCachedResponses()
                    ImageLoader.shared.clearMemory()
                    cacheCleared = true
                }
                .disabled(cacheCleared)
            } footer: { Text("Covers are cached on this device, up to 512 MB, so the library opens quickly.") }
            Section {
                Button("Disconnect from server", role: .destructive) { confirmingDisconnect = true }
            }
            Section {
                LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0")
            }
        }
        .navigationTitle("Settings")
        .sheet(isPresented: $showingServer) { ServerSetupView(onDone: {}) }
        .confirmationDialog("Disconnect from this server?", isPresented: $confirmingDisconnect, titleVisibility: .visible) {
            Button("Disconnect", role: .destructive) { app.disconnect() }
        } message: { Text("Your library stays on the server. You'll be asked for a server address again.") }
    }
}
