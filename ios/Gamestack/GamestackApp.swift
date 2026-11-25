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
                #if DEBUG
                // UI tests: `-debugAppearance dark|light` (launch arguments can't reach the simulator's appearance).
                .preferredColorScheme(["dark": ColorScheme.dark, "light": .light][UserDefaults.standard.string(forKey: "debugAppearance") ?? ""])
                #endif
        }
    }
}

/// Server first, then profile, then the library.
struct RootView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library

    var body: some View {
        Group {
            if !app.hasServer {
                ServerSetupView(onDone: nil)
            } else if !app.hasProfile {
                ProfilePickerView()
            } else {
                MainView()
            }
        }
        .animation(.default, value: app.hasServer)
        .animation(.default, value: app.hasProfile)
        .onChange(of: app.profileId) { library.reset() }
        .onChange(of: app.serverURL) { library.reset() }
    }
}
