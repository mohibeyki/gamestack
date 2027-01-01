import AuthenticationServices
import SwiftUI

enum LinkOutcome: Equatable {
    case linked(String)
    case failed(String)
    case cancelled
}

extension AppModel {
    func link(provider: String, using web: WebAuthenticationSession) async -> LinkOutcome {
        guard let api else { return .cancelled }
        do {
            let url = try await api.linkLoginURL(provider: provider)
            let result = try await web.authenticate(using: url, callbackURLScheme: SignInView.callbackScheme)
            let linkFailed = "Linking failed. Try again."
            switch AuthCallback(result) {
            case .linkCode(let code):
                let linked = try await api.finishLink(code: code)
                await refreshSession()
                return .linked("\(ProviderStyle.label(linked)) linked.")
            case .failed(let code): return .failed(SignInView.message(forFailure: code, fallback: linkFailed))
            case .signIn: return .failed(linkFailed)
            }
        } catch ASWebAuthenticationSessionError.canceledLogin {
            return .cancelled
        } catch APIError.server(_, let code) where code.contains("_") && !code.contains(" ") {
            return .failed(SignInView.message(forFailure: code, fallback: "Linking failed. Try again."))
        } catch {
            handle(error)
            return .failed(error.userMessage)
        }
    }
}

enum ConnectionResult {
    case done(String)
    case failed(String)
}

struct DisconnectConfirmation: ViewModifier {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Binding var store: UnmatchedItem.Store?
    let onResult: (ConnectionResult) async -> Void

    func body(content: Content) -> some View {
        content.confirmationDialog(
            "Disconnect \(store?.label ?? "")?", isPresented: Binding(get: { store != nil }, set: { if !$0 { store = nil } }),
            titleVisibility: .visible, presenting: store
        ) { store in
            Button("Disconnect \(store.label)", role: .destructive) { Task { await disconnect(store) } }
        } message: { store in
            Text(StorePurge.message(store.label))
        }
    }

    private func disconnect(_ store: UnmatchedItem.Store) async {
        do {
            try await app.api?.disconnect(store)
            await library.load(.background)
            await onResult(.done("\(store.label) disconnected."))
        } catch {
            app.handle(error)
            await onResult(.failed(error.userMessage))
        }
    }
}

extension View {
    func disconnectConfirmation(_ store: Binding<UnmatchedItem.Store?>, onResult: @escaping (ConnectionResult) async -> Void) -> some View {
        modifier(DisconnectConfirmation(store: store, onResult: onResult))
    }
}
