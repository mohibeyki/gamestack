import SwiftUI

/// Who is signed in: name, sign-in methods (link and unlink), connected stores, sign out and delete account.
struct AccountView: View {
    typealias Store = UnmatchedItem.Store

    @Environment(AppModel.self) private var app
    @Environment(\.webAuthenticationSession) private var webAuthentication
    @State private var integrations: IntegrationStatuses?
    @State private var available: [String] = []
    @State private var name = ""
    @State private var notice: String?
    @State private var error: String?
    @State private var loadError: String?
    @State private var busy = false
    @State private var confirmingSignOut = false
    @State private var deleting = false
    @State private var unlinking: String?
    @State private var connecting: Store?
    @State private var disconnecting: Store?

    var body: some View {
        Form {
            if let user = app.user {
                header(user)
                if let notice { Section { StatusMessage(notice, .success).accessibilityIdentifier("account-notice") } }
                if let error { Section { StatusMessage(error, .error).accessibilityIdentifier("account-error") } }
                if let loadError {
                    Section {
                        Label(loadError, systemImage: "exclamationmark.triangle").foregroundStyle(Color.errorText)
                        Button("Try again") { Task { await load() } }.accessibilityIdentifier("account-retry")
                    }
                }
                displayName(user)
                signInMethods(user)
                connectedAccounts(user)
                Section {
                    Button("Sign out", role: .destructive) { confirmingSignOut = true }
                        .accessibilityIdentifier("sign-out")
                } footer: {
                    if let url = app.serverURL { Link("Manage your account on the web", destination: url) }
                }
                Section {
                    Button("Delete account…", role: .destructive) { deleting = true }.accessibilityIdentifier("delete-account")
                } footer: { Text("This deletes your whole library (board, notes, ratings, store progress) and every saved connection, and cannot be undone.") }
            } else {
                ContentUnavailableView("No sign-in on this server", systemImage: "person.crop.circle.badge.checkmark",
                                       description: Text("This server runs without accounts, so there is nothing to sign in to."))
            }
        }
        .navigationTitle("Account")
        .task { await load() }
        .refreshable { await load() }
        .confirmationDialog("Sign out of this server?", isPresented: $confirmingSignOut, titleVisibility: .visible) {
            Button("Sign out", role: .destructive) { Task { await app.signOut() } }
        } message: { Text("Your library stays on the server.") }
        .confirmationDialog("Unlink \(unlinking.map(ProviderStyle.label) ?? "")?", isPresented: Binding(get: { unlinking != nil }, set: { if !$0 { unlinking = nil } }),
                            titleVisibility: .visible, presenting: unlinking) { provider in
            Button("Unlink \(ProviderStyle.label(provider))", role: .destructive) { Task { await unlink(provider) } }
        } message: { _ in Text("You can link it again later.") }
        .disconnectConfirmation($disconnecting) { result in
            switch result {
            case .done(let message): notice = message; error = nil; await load(); await app.refreshSession()
            case .failed(let message): error = message; notice = nil
            }
        }
        .sheet(item: $connecting) { store in
            ConnectionSheet(store: store, configured: AccountLogic.connection(store, statuses: integrations, user: app.user).connected,
                            gogLoginURL: integrations?.gog?.loginUrl.flatMap(URL.init(string:))) { message in
                connecting = nil
                notice = message
                error = nil
                await load()
                await app.refreshSession()
            }
        }
        .sheet(isPresented: $deleting) {
            if let user = app.user { DeleteAccountSheet(name: user.displayName) }
        }
    }

    private func header(_ user: AuthUser) -> some View {
        Section {
            HStack(spacing: 14) {
                AsyncImage(url: user.avatarUrl.flatMap(URL.init(string:))) { image in
                    image.resizable().scaledToFill()
                } placeholder: {
                    Image(systemName: "person.crop.circle.fill").resizable().foregroundStyle(.secondary)
                }
                .frame(width: 56, height: 56)
                .clipShape(Circle())
                .accessibilityHidden(true)
                VStack(alignment: .leading) {
                    Text(user.displayName).font(.title3.bold())
                    if user.isAdmin { Text("You are an admin.").font(.footnote).foregroundStyle(.secondary) }
                }
            }
        }
    }

    private func displayName(_ user: AuthUser) -> some View {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return Section("Display name") {
            TextField("Name", text: $name).accessibilityIdentifier("display-name")
                .onChange(of: name) { _, new in if new.count > 40 { name = String(new.prefix(40)) } }
                .submitLabel(.done)
            Button("Save") { Task { await rename(trimmed) } }
                .disabled(busy || trimmed.isEmpty || trimmed == user.displayName)
                .accessibilityIdentifier("save-name")
        }
    }

    private func signInMethods(_ user: AuthUser) -> some View {
        Section {
            ForEach(AccountLogic.signInProviders, id: \.self) { provider in
                let linked = user.providers[provider] ?? nil
                let unavailable = provider == "xbox" ? integrations?.service?.xbox?.message : "Not available on this server"
                if linked != nil || available.contains(provider) || unavailable != nil {
                    providerRow(provider, linked: linked, user: user, unavailable: unavailable)
                }
            }
        } header: { Text("Sign-in methods") } footer: {
            Text("Link more than one to sign in either way. Accounts are never merged: a Discord, Steam or Xbox account that already belongs to another user can’t be linked here. Xbox also syncs your Xbox games and achievements.")
        }
    }

    private func providerRow(_ provider: String, linked: LinkedProvider?, user: AuthUser, unavailable: String?) -> some View {
        let expired = provider == "xbox" && integrations?.xbox?.needsReconnect == true
        let canUnlink = AccountLogic.canUnlink(user)
        return VStack(alignment: .leading, spacing: 8) {
            Label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(ProviderStyle.label(provider)).font(.body.weight(.medium))
                    Text(AccountLogic.providerLine(linked)).font(.footnote).foregroundStyle(.secondary)
                    if expired { Text("Sign-in expired. Reconnect to keep syncing.").font(.footnote).foregroundStyle(Color.warningText) }
                    if linked != nil && !canUnlink { Text("This is your only sign-in method.").font(.footnote).foregroundStyle(.secondary) }
                }
            } icon: { Image(systemName: ProviderStyle.symbol(provider)) }
            ReflowStack {
                if linked != nil, expired {
                    Button("Reconnect", systemImage: "arrow.clockwise") { Task { await link(provider) } }
                        .accessibilityLabel("Reconnect \(ProviderStyle.label(provider))")
                        .accessibilityIdentifier("reconnect-\(provider)")
                }
                if linked != nil {
                    Button("Unlink", systemImage: "link.badge.minus") { unlinking = provider }
                        .disabled(busy || !canUnlink)
                        .accessibilityLabel("Unlink \(ProviderStyle.label(provider))")
                        .accessibilityIdentifier("unlink-\(provider)")
                } else if available.contains(provider) {
                    Button("Link", systemImage: "link") { Task { await link(provider) } }
                        .buttonStyle(.borderedProminent)
                        .accessibilityLabel("Link \(ProviderStyle.label(provider))")
                        .accessibilityIdentifier("link-\(provider)")
                } else if let unavailable {
                    Text(unavailable).font(.footnote).foregroundStyle(.secondary)
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
        }
        .padding(.vertical, 2)
    }

    private func connectedAccounts(_ user: AuthUser) -> some View {
        Section {
            ForEach([Store.psn, .gog, .nintendo]) { store in
                let row = AccountLogic.connection(store, statuses: integrations, user: user)
                VStack(alignment: .leading, spacing: 8) {
                    Label {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(store.label).font(.body.weight(.medium))
                            Text(integrations == nil ? "Checking…" : row.summary).font(.footnote).foregroundStyle(row.needsReconnect ? Color.warningText : .secondary)
                            if let hint = row.hint { Text(hint).font(.footnote).foregroundStyle(Color.warningText) }
                        }
                    } icon: { Image(systemName: store.symbol) }
                    if integrations != nil {
                        ReflowStack {
                            if row.connected {
                                Button("Reconnect", systemImage: "arrow.clockwise") { connecting = store }
                                    .accessibilityLabel("Reconnect \(store.label)")
                                Button("Disconnect", systemImage: "link.badge.minus") { disconnecting = store }
                                    .accessibilityLabel("Disconnect \(store.label)")
                                    .accessibilityIdentifier("disconnect-\(store.rawValue)")
                            } else {
                                Button("Connect", systemImage: "link") { connecting = store }
                                    .buttonStyle(.borderedProminent)
                                    .accessibilityLabel("Connect \(store.label)")
                                    .accessibilityIdentifier("connect-\(store.rawValue)")
                            }
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                    }
                }
                .padding(.vertical, 2)
            }
        } header: { Text("Connected accounts") } footer: { Text("Used to sync your games. These can’t be used to sign in.") }
    }

    private func load() async {
        guard let api = app.api else { return }
        name = app.user?.displayName ?? ""
        do {
            integrations = try await api.integrations()
            available = try await api.authProviders().providers
            loadError = nil
        } catch {
            app.handle(error)
            loadError = "Could not load your connections. \(error.userMessage)"
        }
    }

    private func rename(_ newName: String) async {
        guard let api = app.api else { return }
        busy = true
        defer { busy = false }
        do {
            try await api.rename(to: newName)
            await app.refreshSession()
            name = app.user?.displayName ?? newName
            notice = "Name saved."
            error = nil
        } catch {
            app.handle(error)
            self.error = error.userMessage
            notice = nil
        }
    }

    private func unlink(_ provider: String) async {
        guard let api = app.api else { return }
        busy = true
        defer { busy = false }
        do {
            try await api.unlink(provider: provider)
            await app.refreshSession()
            await load()
            notice = "\(ProviderStyle.label(provider)) unlinked."
            error = nil
        } catch {
            app.handle(error)
            self.error = error.userMessage
            notice = nil
        }
    }

    private func link(_ provider: String) async {
        switch await app.link(provider: provider, using: webAuthentication) {
        case .linked(let message): notice = message; error = nil; await load()
        case .failed(let message): error = message; notice = nil
        case .cancelled: break
        }
    }
}

/// Deleting the account removes the whole library; typing the name guards against a stray tap.
private struct DeleteAccountSheet: View {
    let name: String
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var typed = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("This deletes your whole library (board, notes, ratings, store progress) and every saved connection, and cannot be undone. Export your library from the web app first if you want a copy.")
                }
                Section("Type \(name) to confirm") {
                    TextField("Account name", text: $typed).autocorrectionDisabled().textInputAutocapitalization(.never)
                        .accessibilityIdentifier("delete-confirm")
                }
                if let error { Section { StatusMessage(error, .error) } }
                Section {
                    Button("Delete account", role: .destructive) { Task { await delete() } }
                        .disabled(busy || typed != name)
                        .accessibilityIdentifier("delete-confirm-button")
                }
            }
            .navigationTitle("Delete account")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .interactiveDismissDisabled(busy)
    }

    private func delete() async {
        busy = true
        defer { busy = false }
        do {
            try await app.api?.deleteAccount(confirming: typed)
            dismiss()
            await app.accountDeleted()
        } catch {
            app.handle(error)
            self.error = error.userMessage
        }
    }
}
