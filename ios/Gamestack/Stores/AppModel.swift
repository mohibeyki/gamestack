import Foundation
import Observation
import SwiftUI

/// Where a window is: a tab, and in the Library the status (or the Hidden list) it shows.
enum Destination: Hashable {
    case home
    case library(columnId: Int?) // nil = All
    case hidden
    case upcoming
    case stats
    case achievements
    case progress
    case sync
    case account
    case settings

    private static let names: [(name: String, destination: Destination)] = [
        ("home", .home), ("library", .library(columnId: nil)), ("hidden", .hidden), ("upcoming", .upcoming), ("stats", .stats),
        ("achievements", .achievements), ("progress", .progress), ("sync", .sync), ("account", .account), ("settings", .settings),
    ]

    /// A string form for `@SceneStorage`, so each window reopens where it was.
    var stored: String {
        if case .library(let id?) = self { return "library:\(id)" }
        return Self.names.first { $0.destination == self }?.name ?? "home"
    }

    init?(stored: String) {
        if let match = Self.names.first(where: { $0.name == stored }) { self = match.destination; return }
        guard stored.hasPrefix("library:"), let id = Int(stored.dropFirst("library:".count)) else { return nil }
        self = .library(columnId: id)
    }

    var isLibrary: Bool {
        switch self {
        case .library, .hidden: true
        default: false
        }
    }
}

/// The tabs, in the order the web's navigation lists them (Settings is only in the app).
enum AppTab: String, CaseIterable, Identifiable {
    case home, library, upcoming, stats, achievements, progress, sync, account, settings
    var id: String { rawValue }

    /// No destination is what the status list's selection becomes when its row is left: still the Library.
    init(_ destination: Destination?) {
        switch destination ?? .library(columnId: nil) {
        case .home: self = .home
        case .library, .hidden: self = .library
        case .upcoming: self = .upcoming
        case .stats: self = .stats
        case .achievements: self = .achievements
        case .progress: self = .progress
        case .sync: self = .sync
        case .account: self = .account
        case .settings: self = .settings
        }
    }

    var destination: Destination { Destination(stored: rawValue) ?? .home }

    var title: String { self == .home ? "Home" : rawValue.capitalized }

    var symbol: String {
        switch self {
        case .home: "house"
        case .library: "books.vertical"
        case .upcoming: "calendar"
        case .stats: "chart.bar.xaxis"
        case .achievements: "trophy"
        case .progress: "flag.checkered"
        case .sync: "arrow.triangle.2.circlepath"
        case .account: "person.crop.circle"
        case .settings: "gearshape"
        }
    }
}

/// State that belongs to one window: where it is and what it searches and filters. Two windows of the app
/// can show different statuses at once.
@Observable @MainActor
final class WindowState {
    var destination: Destination? = .home {
        didSet { if let destination, destination.isLibrary { libraryDestination = destination } }
    }
    /// What the Library tab shows when it is opened again.
    private(set) var libraryDestination = Destination.library(columnId: nil)
    var tab: AppTab {
        get { AppTab(destination) }
        set { destination = newValue == .library ? libraryDestination : newValue.destination }
    }
    var search = ""
    var filters: Set<FilterKey> = []
    /// Games pushed on the detail stack; a bound path lets "Pick for me" open its choice.
    var path = NavigationPath()
    /// Multi-select on the library grid.
    var selecting = false
    var selected: Set<Int> = []
    /// The last cover toggled, the start of a Shift-click range.
    var anchor: Int?
    /// The card ids in the order the library shows them (for Shift-click ranges).
    var visibleIds: [Int] = []

    func endSelecting() {
        selecting = false
        selected = []
        anchor = nil
    }
}

enum AuthState: Equatable {
    case checking
    /// The server answers requests: sign-in is off (no user) or the session is valid.
    case ready(AuthUser?)
    case signedOut(providers: [String])
    case failed(String)
}

/// App-wide state: which server, who is signed in, and where the user is. The server is kept in UserDefaults, the session token in the Keychain.
@Observable @MainActor
final class AppModel {
    private enum Key {
        static let server = "serverURL"
        static let user = "userId"
        static let wasReady = "wasReady"
    }

    private let defaults: UserDefaults
    private let session: URLSession
    private let tokens: any SessionTokenStore

    private(set) var serverURL: URL?
    private(set) var authState: AuthState = .checking
    /// Set when a request says the session ended (401); the sign-in screen shows it.
    var notice: String?

    init(defaults: UserDefaults = .standard, session: URLSession = AppSession.shared, tokens: any SessionTokenStore = KeychainTokenStore()) {
        self.defaults = defaults
        self.session = Debug.offlineSession ?? session
        self.tokens = tokens
        serverURL = defaults.string(forKey: Key.server).flatMap(ServerURL.normalize)
        if let token = Debug.sessionToken, let serverURL { tokens.save(token, for: serverURL) }
    }

    var sessionToken: String? { serverURL.flatMap(tokens.token(for:)) }

    var api: APIClient? {
        guard let serverURL else { return nil }
        return APIClient(baseURL: serverURL, sessionToken: sessionToken, session: session)
    }

    var hasServer: Bool { serverURL != nil }

    var user: AuthUser? {
        if case .ready(let user) = authState { return user }
        return nil
    }

    /// The signed-in user's id, remembered across launches so the offline board copy is found while the server is out of reach.
    var userId: Int? {
        guard case .ready = authState else { return nil }
        return user?.id ?? (defaults.object(forKey: Key.user) as? Int)
    }

    /// Validates the address against `/api/v1/health` and stores it only if the server answers.
    func connect(to input: String) async throws {
        guard let url = ServerURL.normalize(input) else { throw APIError.invalidURL }
        try await APIClient(baseURL: url, session: session).health()
        serverURL = url
        defaults.set(url.absoluteString, forKey: Key.server)
        await refreshSession()
    }

    func disconnect() {
        if let serverURL { tokens.remove(for: serverURL) }
        serverURL = nil
        authState = .checking
        defaults.removeObject(forKey: Key.server)
        defaults.removeObject(forKey: Key.user)
        defaults.removeObject(forKey: Key.wasReady)
    }

    /// Asks the server whether sign-in is needed and, with a token, who is signed in.
    func refreshSession() async {
        guard let api else { return }
        do {
            let providers = try await api.authProviders()
            guard providers.needsSignIn else { return setReady(nil) }
            guard sessionToken != nil else { return authState = .signedOut(providers: providers.providers) }
            setReady(try await api.me())
        } catch APIError.signInRequired {
            await endSession(message: nil)
        } catch let error as APIError where error.isUnreachable {
            authState = defaults.bool(forKey: Key.wasReady) ? .ready(nil) : .failed(error.userMessage)
        } catch {
            authState = .failed(error.userMessage)
        }
    }

    func signIn(withCode code: String) async throws {
        guard let api, let serverURL else { return }
        tokens.save(try await api.exchangeNativeCode(code), for: serverURL)
        notice = nil
        await refreshSession()
    }

    func signOut() async {
        try? await api?.logout()
        await endSession(message: nil)
    }

    func accountDeleted() async { await endSession(message: "Your account was deleted.") }

    /// Call from any failed request: a 401 means the session ended, so the sign-in screen comes back.
    func handle(_ error: Error) {
        guard let api = error as? APIError, api == .signInRequired, case .ready = authState else { return }
        Task { await endSession(message: "Your session ended. Sign in again.") }
    }

    private func setReady(_ user: AuthUser?) {
        if let user { defaults.set(user.id, forKey: Key.user) } else { defaults.removeObject(forKey: Key.user) }
        defaults.set(true, forKey: Key.wasReady)
        authState = .ready(user)
    }

    private func endSession(message: String?) async {
        if let serverURL { tokens.remove(for: serverURL) }
        defaults.removeObject(forKey: Key.user)
        defaults.removeObject(forKey: Key.wasReady)
        notice = message
        let providers = (try? await api?.authProviders())?.providers ?? []
        authState = .signedOut(providers: providers)
    }
}

extension Error {
    /// A message fit for the user.
    var userMessage: String {
        (self as? LocalizedError)?.errorDescription ?? localizedDescription
    }
}
