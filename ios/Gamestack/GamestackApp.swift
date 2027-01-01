import UIKit
import SwiftUI
import UserNotifications

@main
struct GamestackApp: App {
    @State private var app: AppModel
    @State private var library: LibraryStore
    @State private var activity: SyncActivity
    @State private var reminders: ReleaseReminders
    private let reminderTaps: ReminderTapHandler
    @Environment(\.scenePhase) private var scenePhase

    init() {
        Debug.prepare()
        let model = AppModel()
        _app = State(initialValue: model)
        let store = LibraryStore(app: model)
        _library = State(initialValue: store)
        _reminders = State(initialValue: ReleaseReminders(app: model, library: store))
        reminderTaps = ReminderTapHandler { model.pendingGameId = $0 }
        UNUserNotificationCenter.current().delegate = reminderTaps
        _activity = State(initialValue: SyncActivity(app: model))
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .environment(library)
                .environment(activity)
                .environment(reminders)
                .preferredColorScheme(Debug.appearance)
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .active:
                guard case .ready = app.authState else { return }
                if app.needsSessionRefresh { Task { await app.refreshSession() } }
                Task { await library.load(.background) }
                Task {
                    await library.refreshWishlistSections()
                    await library.refreshPlayNext()
                }
                activity.check()
            case .background: activity.stop()
            default: break
            }
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(SyncActivity.self) private var activity
    @Environment(ReleaseReminders.self) private var reminders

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
        .onChange(of: app.serverURL) { library.reset(); activity.reset(); reminders.clear() }
        .onChange(of: app.authState) { _, state in
            if case .signedOut = state { reminders.clear() }
        }
        .onChange(of: library.boardVersion) { reminders.replan() }
    }
}

enum MacWindow {
    private static let minimumSize = CGSize(width: 480, height: 640)

    @MainActor static func keepUsableSize() {
        guard ProcessInfo.processInfo.isiOSAppOnMac else { return }
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            scene.sizeRestrictions?.minimumSize = minimumSize
        }
    }
}
