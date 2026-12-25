import SwiftUI

struct ConnectedAppsView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @State private var connected: ConnectedApps?
    @State private var loadError: Error?
    @State private var revoking: ConnectedApp?

    var body: some View {
        List {
            if let connected {
                address(connected.mcpUrl)
                apps(connected.apps)
                changes(connected.changes)
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Connected apps")
        .navigationBarTitleDisplayMode(.inline)
        .overlay {
            if connected == nil {
                if let loadError { ErrorStateView(error: loadError) { Task { await load() } } } else { ProgressView() }
            }
        }
        .task { await load() }
        .refreshable { await load() }
    }

    @ViewBuilder private func address(_ url: String) -> some View {
        Section {
            CopyRows(value: url, identifier: "mcp-url")
        } footer: {
            Text("Add this address as a connector in Claude or any app that supports MCP.")
        }
        Section {
            CopyRows(value: "claude mcp add --transport http gamestack \(url)", identifier: "claude-code-command")
        } footer: {
            Text("For Claude Code, run this command.")
        }
    }

    private func apps(_ apps: [ConnectedApp]) -> some View {
        Section("Apps") {
            if apps.isEmpty { Text("No apps connected yet.").foregroundStyle(.secondary) }
            ForEach(apps) { item in
                row(item)
                    .swipeActions(edge: .trailing) {
                        Button("Revoke") { revoking = item }.tint(.red)
                    }
                    .contextMenu {
                        Button("Revoke", systemImage: "xmark.circle", role: .destructive) { revoking = item }
                    }
                    .confirmationDialog(
                        "Revoke \(item.name)?", isPresented: Binding(get: { revoking?.id == item.id }, set: { if !$0 { revoking = nil } }),
                        titleVisibility: .visible
                    ) {
                        Button("Revoke", role: .destructive) { Task { await revoke(item) } }
                    } message: {
                        Text("It loses access to your library at once.")
                    }
            }
        }
    }

    private func row(_ item: ConnectedApp) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(item.name)
            if let host = item.redirectHost {
                Text("Returns to \(host)")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if !item.verified {
                Label("Unverified app", systemImage: "exclamationmark.shield")
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }
            Group {
                Text(item.accessLabel)
                Text(item.lastUsedText)
            }
            .font(.footnote)
            .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("connected-app-\(item.name)")
    }

    private func changes(_ changes: [AppChange]) -> some View {
        Section("Recent changes") {
            if changes.isEmpty { Text("No changes yet.").foregroundStyle(.secondary) }
            ForEach(changes) { change in
                VStack(alignment: .leading, spacing: 3) {
                    Text(change.summary)
                    Text("\(change.app) · \(change.relativeTime)")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                .accessibilityElement(children: .combine)
            }
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            connected = try await api.connectedApps()
            loadError = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if connected == nil { loadError = error } else { library.actionError = error.userMessage }
        }
    }

    private func revoke(_ item: ConnectedApp) async {
        guard let api = app.api else { return }
        do {
            try await api.revokeConnectedApp(id: item.id)
        } catch APIError.notFound {
        } catch {
            app.handle(error)
            library.actionError = error.userMessage
            return
        }
        withAnimation { connected?.apps.removeAll { $0.id == item.id } }
    }
}

private struct CopyRows: View {
    let value: String
    let identifier: String
    @State private var copied = false

    var body: some View {
        Text(value)
            .font(.callout.monospaced())
            .lineLimit(1)
            .truncationMode(.middle)
            .textSelection(.enabled)
            .accessibilityIdentifier(identifier)
        Button(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc") {
            UIPasteboard.general.string = value
            copied = true
        }
        .accessibilityIdentifier("copy-\(identifier)")
        .task(id: copied) {
            guard copied, (try? await Task.sleep(for: .seconds(2))) != nil else { return }
            copied = false
        }
    }
}
