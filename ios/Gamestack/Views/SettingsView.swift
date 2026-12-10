import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @State private var cacheCleared = false
    @State private var serverVersion: String?

    var body: some View {
        Form {
            Section("Library") {
                NavigationLink { StatusesView() } label: { Label("Statuses", systemImage: "list.bullet.rectangle") }
            }
            Section("Server") {
                LabeledContent("Address") {
                    Text(app.serverURL.absoluteString).textSelection(.enabled).foregroundStyle(.secondary)
                }
                LabeledContent("Server version", value: serverVersion ?? "Unknown").accessibilityIdentifier("server-version")
                ChangeServerButton(title: "Change server…")
                Link(destination: app.serverURL) { Label("Open web app", systemImage: "safari") }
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
                LabeledContent("App version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Unknown")
                    .accessibilityIdentifier("app-version")
            }
        }
        .navigationTitle("Settings")
        .task(id: app.serverURL) { serverVersion = try? await app.api?.health().version }
    }
}
