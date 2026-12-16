import SwiftUI

/// Settings > Server: enter the address of a Gamestack server (your own, or the default) and check it answers. Switching signs you out.
struct ServerSetupView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    @State private var address = ""
    @State private var checking = false
    @State private var error: String?
    @FocusState private var focused: Bool

    private var isDefault: Bool { app.serverURL == ServerURL.production }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Server address", text: $address, prompt: Text(ServerURL.production.absoluteString))
                        .textContentType(.URL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focused)
                        .submitLabel(.go)
                        .onSubmit { Task { await connect(address) } }
                        .accessibilityIdentifier("server-address")
                } footer: {
                    if let error {
                        Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Color.errorText)
                    } else {
                        Text("Changing the server signs you out. Use an https:// address.")
                    }
                }
                Section {
                    Button { Task { await connect(address) } } label: {
                        HStack {
                            Text(checking ? "Checking…" : "Connect")
                            if checking { Spacer(); ProgressView() }
                        }
                    }
                    .disabled(checking || address.trimmingCharacters(in: .whitespaces).isEmpty)
                    if !isDefault {
                        Button("Use \(ServerURL.production.host() ?? "the default server")") { Task { await connect(ServerURL.production.absoluteString) } }
                            .disabled(checking)
                    }
                }
            }
            .navigationTitle("Server")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .onAppear { address = app.serverURL.absoluteString }
        }
    }

    private func connect(_ text: String) async {
        checking = true
        error = nil
        defer { checking = false }
        do {
            try await app.changeServer(to: text)
            dismiss()
        } catch {
            self.error = error.userMessage
        }
    }
}

/// A button that opens the server sheet.
struct ChangeServerButton: View {
    let title: String
    var inSettings = false
    @State private var showing = false

    var body: some View {
        Button { showing = true } label: {
            if inSettings { SettingsLabel(title, symbol: "server.rack", color: .gray) } else { Label(title, systemImage: "server.rack") }
        }
            .accessibilityIdentifier("change-server")
            .sheet(isPresented: $showing) { ServerSetupView() }
    }
}
