import SwiftUI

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

struct AvatarView: View {
    let user: AuthUser?
    let size: CGFloat

    private var initials: String {
        let letters = (user?.displayName ?? "").split(separator: " ").prefix(2).compactMap(\.first)
        return String(letters).uppercased()
    }

    var body: some View {
        AsyncImage(url: user?.avatarUrl.flatMap(URL.init(string:))) { image in
            image.resizable().scaledToFill()
        } placeholder: {
            ZStack {
                Rectangle().fill(Color.accentColor.gradient)
                if initials.isEmpty {
                    Image(systemName: "person.fill").font(.system(size: size * 0.5)).foregroundStyle(.white)
                } else {
                    Text(initials).font(.system(size: size * 0.4, weight: .medium, design: .rounded)).foregroundStyle(.white)
                }
            }
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
        .accessibilityHidden(true)
    }
}

enum SettingsPage: Hashable {
    case account, sync, stats, statuses, connectedApps, notifications, server, storage, about

    static func path(for destination: Destination?) -> NavigationPath? {
        var path = NavigationPath()
        switch destination {
        case .account: path.append(SettingsPage.account)
        case .sync: path.append(SettingsPage.sync)
        case .stats: path.append(SettingsPage.stats)
        case .connectedApps: path.append(SettingsPage.connectedApps)
        case .achievements: path.append(SettingsPage.stats); path.append(StatsPage.achievements)
        case .progress: path.append(SettingsPage.stats); path.append(StatsPage.progress)
        default: return nil
        }
        return path
    }
}

extension Bundle {
    static var appVersion: String { main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Unknown" }
}

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @Environment(ReleaseReminders.self) private var reminders
    @State private var connectedStores: Int?

    private var host: String { app.serverURL.host() ?? app.serverURL.absoluteString }

    private var accountSubtitle: String {
        let provider = app.user?.linkedProviders.first.map { ProviderStyle.label($0.name) }
        return [provider, host].compactMap { $0 }.joined(separator: " · ")
    }

    var body: some View {
        List {
            Section {
                NavigationLink(value: SettingsPage.account) { accountHeader }
                    .accessibilityIdentifier("settings-account")
            }
            Section {
                row("Stats", symbol: "chart.bar.xaxis", color: .purple, page: .stats)
                    .accessibilityIdentifier("settings-stats")
            }
            Section {
                row("Stores & Sync", symbol: "arrow.triangle.2.circlepath", color: .green, page: .sync, value: connectedStores.map { "\($0) connected" })
                row("Statuses", symbol: "list.bullet.rectangle", color: .indigo, page: .statuses)
                row("Connected apps", symbol: "app.connected.to.app.below.fill", color: .teal, page: .connectedApps)
                    .accessibilityIdentifier("settings-connected-apps")
                row("Notifications", symbol: "bell.badge", color: .red, page: .notifications, value: reminders.isOn ? "On" : "Off")
                    .accessibilityIdentifier("settings-notifications")
            }
            Section {
                row("Server", symbol: "server.rack", color: .blue, page: .server, value: host)
                row("Storage", symbol: "internaldrive", color: .orange, page: .storage)
            }
            Section {
                row("About", symbol: "info.circle", color: .gray, page: .about, value: Bundle.appVersion)
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Settings")
        .navigationDestination(for: SettingsPage.self) { page in
            switch page {
            case .account: AccountView()
            case .sync: SyncView()
            case .stats: StatsView()
            case .statuses: StatusesView()
            case .connectedApps: ConnectedAppsView()
            case .notifications: NotificationSettingsView()
            case .server: ServerSettingsView()
            case .storage: StorageSettingsView()
            case .about: AboutView()
            }
        }
        .task { await loadConnectedStores() }
        .task { await reminders.refreshPermission() }
    }

    private var accountHeader: some View {
        HStack(spacing: 14) {
            AvatarView(user: app.user, size: 60)
            VStack(alignment: .leading, spacing: 2) {
                Text(app.user?.displayName ?? "Gamestack").font(.title3)
                Text(accountSubtitle).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .padding(.vertical, 4)
    }

    private func row(_ title: String, symbol: String, color: Color, page: SettingsPage, value: String? = nil) -> some View {
        NavigationLink(value: page) {
            LabeledContent {
                if let value { Text(value).lineLimit(1).foregroundStyle(.secondary) }
            } label: {
                SettingsLabel(title, symbol: symbol, color: color)
            }
        }
        .foregroundStyle(.primary)
    }

    private func loadConnectedStores() async {
        guard let statuses = try? await app.api?.integrations() else { return }
        connectedStores = UnmatchedItem.Store.allCases.filter { StoreCardLogic.card($0, statuses: statuses, user: app.user).isConnected }.count
    }
}

struct ServerSettingsView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        List {
            Section {
                LabeledContent("Address") {
                    Text(app.serverURL.absoluteString).textSelection(.enabled).multilineTextAlignment(.trailing)
                }
            } footer: { Text("Gamestack keeps your library on this server.") }
            Section {
                Link(destination: app.serverURL) { SettingsLabel("Open web app", symbol: "safari", color: .blue) }
                    .foregroundStyle(.primary)
                ChangeServerButton(title: "Change server…", inSettings: true)
                    .foregroundStyle(.primary)
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Server")
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct StorageSettingsView: View {
    @State private var cacheBytes = AppSession.shared.configuration.urlCache?.currentDiskUsage ?? 0
    @State private var cacheCleared = false

    var body: some View {
        List {
            Section {
                LabeledContent("Cover cache", value: ByteCountFormatter.string(fromByteCount: Int64(cacheBytes), countStyle: .file))
            } footer: { Text("Covers are cached on this device, up to 512 MB, so the library opens quickly.") }
            Section {
                Button(cacheCleared ? "Cache cleared" : "Clear cover cache", role: .destructive, action: clearCache)
                    .disabled(cacheCleared)
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Storage")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func clearCache() {
        AppSession.shared.configuration.urlCache?.removeAllCachedResponses()
        ImageLoader.shared.clearMemory()
        cacheBytes = 0
        cacheCleared = true
    }
}

struct AboutView: View {
    @Environment(AppModel.self) private var app
    @State private var serverVersion: String?

    var body: some View {
        List {
            Section {
                LabeledContent("App version", value: Bundle.appVersion).accessibilityIdentifier("app-version")
                LabeledContent("Server version", value: serverVersion ?? "Unknown").accessibilityIdentifier("server-version")
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("About")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: app.serverURL) { serverVersion = try? await app.api?.health().version }
    }
}
