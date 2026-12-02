import SwiftUI

@main
struct GamestackApp: App {
    @State private var app: AppModel
    @State private var library: LibraryStore

    init() {
        let model = AppModel()
        _app = State(initialValue: model)
        _library = State(initialValue: LibraryStore(app: model))
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .environment(library)
                .preferredColorScheme(Debug.appearance)
        }
    }
}

/// Server first, then sign-in (when the server needs it), then the library.
struct RootView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library

    var body: some View {
        Group {
            if !app.hasServer {
                ServerSetupView(onDone: nil)
            } else {
                switch app.authState {
                case .checking: ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                case .signedOut(let providers): SignInView(providers: providers)
                case .failed(let message): SessionErrorView(message: message)
                case .ready: MainView()
                }
            }
        }
        .animation(.default, value: app.hasServer)
        .animation(.default, value: app.authState)
        .task(id: app.serverURL) { await app.refreshSession() }
        .onChange(of: app.userId) { library.reset() }
        .onChange(of: app.serverURL) { library.reset() }
    }
}
