import SwiftUI

/// First launch (and Settings > Server): enter the address of the Gamestack server and check it answers.
struct ServerSetupView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    /// Non-nil when shown as a sheet from Settings.
    let onDone: (() -> Void)?

    @State private var address = ""
    @State private var checking = false
    @State private var error: String?
    @FocusState private var focused: Bool

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(spacing: 12) {
                        Image(systemName: "gamecontroller.fill")
                            .font(.system(size: 48))
                            .foregroundStyle(.tint)
                            .accessibilityHidden(true)
                        Text("Connect to Gamestack")
                            .font(.title2.bold())
                        Text("Enter the address of your Gamestack server, for example http://192.168.1.10:8080.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
                }
                Section {
                    TextField("Server address", text: $address, prompt: Text("http://192.168.1.10:8080"))
                        .textContentType(.URL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focused)
                        .submitLabel(.go)
                        .onSubmit { Task { await connect() } }
                        .accessibilityLabel("Server address")
                } footer: {
                    if let error {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(Color.errorText)
                    } else {
                        Text("Gamestack runs on your own network. Use its LAN address, a .local name or a Tailscale name.")
                    }
                }
                Section {
                    Button {
                        Task { await connect() }
                    } label: {
                        HStack {
                            Text(checking ? "Checking…" : "Connect")
                            if checking { Spacer(); ProgressView() }
                        }
                    }
                    .disabled(checking || address.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .navigationTitle(onDone == nil ? "" : "Server")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if onDone != nil {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                }
            }
            .onAppear {
                address = app.serverURL?.absoluteString ?? ""
                focused = !app.hasServer
            }
        }
        .frame(maxWidth: 600)
        .frame(maxWidth: .infinity)
    }

    private func connect() async {
        checking = true
        error = nil
        defer { checking = false }
        do {
            try await app.connect(to: address)
            onDone?()
            if onDone != nil { dismiss() }
        } catch {
            self.error = error.userMessage
        }
    }
}
