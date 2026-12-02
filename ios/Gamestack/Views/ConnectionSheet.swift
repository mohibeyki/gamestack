import SwiftUI

/// Connect or reconnect PlayStation, GOG or Nintendo (and the SteamID on a server without sign-in): the web's dialogs as a native form.
struct ConnectionSheet: View {
    typealias Store = UnmatchedItem.Store
    let store: Store
    let configured: Bool
    let gogLoginURL: URL?
    let onSaved: (String) async -> Void

    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var input = ""
    @State private var busy = false
    @State private var error: String?
    @State private var nintendoLoginURL: URL?
    @State private var nintendoLoginError: String?
    @State private var disconnecting: Store?

    private var guide: ConnectionGuide? {
        ConnectionGuide.make(store, gogLoginURL: gogLoginURL, nintendoLoginURL: nintendoLoginURL, nintendoLoginError: nintendoLoginError)
    }

    var body: some View {
        NavigationStack {
            if let guide {
                Form {
                    Section { Text(guide.intro) }
                    if !guide.steps.isEmpty {
                        Section("Steps") {
                            ForEach(Array(guide.steps.enumerated()), id: \.offset) { index, step in
                                Label { Text(.init(step)) } icon: { Text("\(index + 1).").monospacedDigit() }
                            }
                        }
                    }
                    Section {
                        SecureField(configured ? "Connected; paste a new code to reconnect" : guide.placeholder, text: $input)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .accessibilityIdentifier("connection-input")
                            .accessibilityLabel(guide.field)
                        PasteButton(payloadType: String.self) { input = $0.first ?? input }
                    } header: { Text(guide.field) } footer: { Text(guide.note) }
                    if let error { Section { Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red) } }
                    if configured && store != .steam {
                        Section {
                            Button("Disconnect", role: .destructive) { disconnecting = store }.disabled(busy)
                        }
                    }
                }
                .navigationTitle("Connect \(guide.title)")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                    ToolbarItem(placement: .confirmationAction) {
                        if busy { ProgressView() } else { Button("Connect & test") { Task { await connect(guide) } }.accessibilityIdentifier("connection-save") }
                    }
                }
                .disconnectConfirmation($disconnecting) { result in
                    switch result {
                    case .done(let message): await onSaved(message)
                    case .failed(let message): error = message
                    }
                }
                .task { if store == .nintendo { await loadNintendoLogin() } }
            }
        }
        .interactiveDismissDisabled(busy)
    }

    private func loadNintendoLogin() async {
        do { nintendoLoginURL = try await app.api?.nintendoLoginURL() }
        catch { nintendoLoginError = error.userMessage }
    }

    private func connect(_ guide: ConnectionGuide) async {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        if let problem = guide.problem(with: text, store: store, configured: configured) { error = problem; return }
        guard let api = app.api else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let account = try await api.connect(store, input: text)
            await onSaved(ConnectionGuide.success(guide.title, account: account))
        } catch {
            app.handle(error)
            self.error = error.userMessage
        }
    }
}
