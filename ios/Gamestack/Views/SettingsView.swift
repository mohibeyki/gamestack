import SwiftUI

/// A row label with a small colored rounded square behind the symbol, as in the system Settings app.
struct SettingsLabel: View {
    let title: String
    let symbol: String
    let color: Color

    init(_ title: String, symbol: String, color: Color) {
        self.title = title
        self.symbol = symbol
        self.color = color
    }

    var body: some View {
        Label {
            Text(title)
        } icon: {
            Image(systemName: symbol)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.white)
                .frame(width: 28, height: 28)
                .background(color.gradient, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        }
    }
}

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @State private var cacheCleared = false
    @State private var serverVersion: String?

    private var appVersion: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Unknown" }

    var body: some View {
        Form {
            Section("Library") {
                NavigationLink { StatusesView() } label: { SettingsLabel("Statuses", symbol: "list.bullet.rectangle", color: .indigo) }
            }
            Section {
                LabeledContent("Address") {
                    Text(app.serverURL.absoluteString).textSelection(.enabled).multilineTextAlignment(.trailing)
                }
                Link(destination: app.serverURL) { SettingsLabel("Open web app", symbol: "safari", color: .blue) }
                ChangeServerButton(title: "Change server…", inSettings: true)
            } header: { Text("Server") } footer: { Text("Gamestack keeps your library on this server.") }
            Section {
                Button(action: clearCache) {
                    SettingsLabel(cacheCleared ? "Cache cleared" : "Clear cover cache", symbol: "photo.stack", color: .orange)
                }
                .disabled(cacheCleared)
            } header: { Text("Storage") } footer: { Text("Covers are cached on this device, up to 512 MB, so the library opens quickly.") }
            Section("About") {
                LabeledContent("App version", value: appVersion).accessibilityIdentifier("app-version")
                LabeledContent("Server version", value: serverVersion ?? "Unknown").accessibilityIdentifier("server-version")
                LabeledContent("Server", value: app.serverURL.host() ?? app.serverURL.absoluteString)
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Settings")
        .task(id: app.serverURL) { serverVersion = try? await app.api?.health().version }
    }

    private func clearCache() {
        AppSession.shared.configuration.urlCache?.removeAllCachedResponses()
        ImageLoader.shared.clearMemory()
        cacheCleared = true
    }
}
