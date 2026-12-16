import UIKit
import SwiftUI

@main
struct GamestackApp: App {
    @State private var app: AppModel
    @State private var library: LibraryStore
    @State private var activity: SyncActivity
    @Environment(\.scenePhase) private var scenePhase

    init() {
        Debug.prepare()
        let model = AppModel()
        _app = State(initialValue: model)
        _library = State(initialValue: LibraryStore(app: model))
        _activity = State(initialValue: SyncActivity(app: model))
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .environment(library)
                .environment(activity)
                .preferredColorScheme(Debug.appearance)
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .active:
                guard case .ready = app.authState else { return }
                if app.needsSessionRefresh { Task { await app.refreshSession() } }
                Task { await library.load(.background) }
                activity.check()
            case .background: activity.stop()
            default: break
            }
        }
    }
}

/// Sign-in (when the server needs it), then the library.
struct RootView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(SyncActivity.self) private var activity

    var body: some View {
        Group {
            switch app.authState {
            case .checking: ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            case .signedOut(let providers): SignInView(providers: providers)
            case .failed(let message): SessionErrorView(message: message)
            case .ready: MainView()
            }
        }
        .animation(.default, value: app.authState)
        .onAppear {
            MacWindow.keepUsableSize()
            if let game = Debug.openGame { app.pendingGameId = game }
        }
        .onOpenURL { app.pendingGameId = UpNextSharing.gameId(in: $0) ?? app.pendingGameId }
        .task(id: app.serverURL) { await app.refreshSession() }
        .onChange(of: app.userId) { old, _ in
            if old != nil { library.reset() }
            activity.reset()
        }
        .onChange(of: app.serverURL) { library.reset(); activity.reset() }
    }
}

/// A Mac window of the iPad app can be dragged smaller than the layouts allow; this is the smallest it may be.
enum MacWindow {
    private static let minimumSize = CGSize(width: 480, height: 640)

    @MainActor static func keepUsableSize() {
        guard ProcessInfo.processInfo.isiOSAppOnMac else { return }
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            scene.sizeRestrictions?.minimumSize = minimumSize
        }
    }
}
