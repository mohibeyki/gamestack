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

    /// The same wording as the web sign-in page.
    private static let failureMessages = [
        "invite_required": "Sign-up is by invitation only. Ask the owner for an invite link.",
        "invite_invalid": "That invite link is no longer valid: it was used, has expired or was revoked. Ask for a new one.",
        "state_mismatch": "That sign-in expired or was started in a different browser. Try again.",
        "denied": "Sign-in was cancelled.",
        "discord_error": "Discord didn’t answer properly. Try again in a moment.",
        "steam_error": "Steam didn’t confirm the sign-in. Try again in a moment.",
        "xbox_error": "Xbox didn’t confirm the sign-in. Try again in a moment.",
        "xbox_no_profile": "That Microsoft account has no Xbox profile yet. Create a gamertag at xbox.com, then try again.",
        "xbox_no_region": "Xbox Live is not available in the country of that Microsoft account.",
        "xbox_adult_verification": "That Microsoft account needs adult or age verification before Xbox Live works. Finish it at xbox.com.",
        "xbox_child_account": "That is a child account. Add it to a Microsoft family and let an adult allow Xbox Live, then try again.",
    ]

    static func message(forFailure code: String?) -> String {
        code.flatMap { failureMessages[$0] } ?? "Sign-in failed. Try again."
    }
}
