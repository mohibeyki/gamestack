import AuthenticationServices
import SwiftUI

enum ProviderStyle {
    static func label(_ provider: String) -> String { provider.capitalized }

    static func symbol(_ provider: String) -> String {
        switch provider {
        case "steam": "gamecontroller"
        case "discord": "bubble.left.and.bubble.right"
        case "xbox": "xbox.logo"
        default: "person.badge.key"
        }
    }
}

/// Sign in with a provider the server offers, in the system web sign-in sheet. The server ends the flow at `gamestack://auth?code=...`.
struct SignInView: View {
    static let callbackScheme = "gamestack"

    @Environment(AppModel.self) private var app
    @Environment(\.webAuthenticationSession) private var webAuthentication
    let providers: [String]

    @State private var working = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            VStack(spacing: 24) {
                Spacer()
                Image(systemName: "gamecontroller.fill")
                    .font(.system(size: 56))
                    .foregroundStyle(.tint)
                    .accessibilityHidden(true)
                Text("Sign in to Gamestack").font(.title.bold())
                if let message = error ?? app.notice {
                    Label(message, systemImage: "exclamationmark.triangle.fill")
                        .font(.subheadline)
                        .foregroundStyle(error == nil ? Color.secondary : Color.red)
                        .multilineTextAlignment(.center)
                }
                VStack(spacing: 12) {
                    ForEach(providers, id: \.self) { provider in
                        Button { Task { await signIn(with: provider) } } label: {
                            Label("Continue with \(ProviderStyle.label(provider))", systemImage: ProviderStyle.symbol(provider))
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.large)
                        .disabled(working)
                        .accessibilityIdentifier("signin-\(provider)")
                    }
                    if providers.isEmpty {
                        Text("This server offers no sign-in method.").foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: 360)
                if working { ProgressView() }
                Spacer()
                Button("Change server", systemImage: "server.rack") { app.disconnect() }
                    .font(.footnote)
            }
            .padding()
            .frame(maxWidth: .infinity)
        }
    }

    private func signIn(with provider: String) async {
        guard let api = app.api else { return }
        working = true
        error = nil
        defer { working = false }
        do {
            let result = try await webAuthentication.authenticate(using: try api.nativeLoginURL(provider: provider), callbackURLScheme: Self.callbackScheme)
            let items = URLComponents(url: result, resolvingAgainstBaseURL: false)?.queryItems ?? []
            guard let code = items.first(where: { $0.name == "code" })?.value else {
                error = Self.message(forFailure: items.first { $0.name == "error" }?.value)
                return
            }
            try await app.signIn(withCode: code)
        } catch ASWebAuthenticationSessionError.canceledLogin {
        } catch {
            self.error = error.userMessage
        }
    }

    static func message(forFailure code: String?) -> String {
        switch code {
        case "denied": "Sign-in was cancelled."
        case "invite_required", "invite_invalid": "This server needs an invite. Ask its owner for an invite link."
        case "state_mismatch": "The sign-in did not finish in this browser. Try again."
        default: "Sign-in failed. Try again."
        }
    }
}
