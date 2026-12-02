import SwiftUI

/// Who is signed in, the sign-in methods linked to the account and the connected stores. Connecting a store stays in the web app for now.
struct AccountView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @State private var confirmingSignOut = false

    var body: some View {
        Form {
            if let user = app.user {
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
                            if user.isAdmin { Text("Admin").font(.footnote).foregroundStyle(.secondary) }
                        }
                    }
                }
                Section {
                    ForEach(user.linkedProviders, id: \.name) { item in
                        let expired = item.name == "xbox" && library.integrations?.xbox?.needsReconnect == true
                        LabeledContent {
                            Text(expired ? "Expired" : item.account.name).foregroundStyle(expired ? .orange : .secondary)
                        } label: {
                            Label(ProviderStyle.label(item.name), systemImage: ProviderStyle.symbol(item.name))
                        }
                    }
                } header: { Text("Sign-in methods") } footer: {
                    if library.integrations?.xbox?.needsReconnect == true { Text("Sign in with Xbox again on the web to renew your Xbox connection.") }
                }
                Section("Stores") {
                    storeRow("PlayStation", systemImage: "gamecontroller", connection: user.connections?.psn)
                    storeRow("GOG", systemImage: "shippingbox", connection: user.connections?.gog)
                    storeRow("Nintendo", systemImage: "gamecontroller.fill", connection: user.connections?.nintendo)
                }
                Section {
                    Button("Sign out", role: .destructive) { confirmingSignOut = true }
                        .accessibilityIdentifier("sign-out")
                } footer: {
                    if let url = app.serverURL { Link("Manage your account on the web", destination: url) }
                }
            } else {
                ContentUnavailableView("No sign-in on this server", systemImage: "person.crop.circle.badge.checkmark",
                                       description: Text("This server runs without accounts, so there is nothing to sign in to."))
            }
        }
        .navigationTitle("Account")
        .confirmationDialog("Sign out of this server?", isPresented: $confirmingSignOut, titleVisibility: .visible) {
            Button("Sign out", role: .destructive) { Task { await app.signOut() } }
        } message: { Text("Your library stays on the server.") }
    }

    private func storeRow(_ name: String, systemImage: String, connection: StoreConnection?) -> some View {
        LabeledContent {
            if let connection {
                Text(connection.needsReconnect == true ? "Needs reconnecting" : connection.accountName ?? "Connected")
                    .foregroundStyle(connection.needsReconnect == true ? .orange : .secondary)
            } else {
                Text("Not connected").foregroundStyle(.secondary)
            }
        } label: {
            Label(name, systemImage: systemImage)
        }
    }
}
