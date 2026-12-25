import Foundation
import Observation
import SwiftUI

enum Destination: Hashable {
    case home
    case library(columnId: Int?)
    case hidden
    case upcoming
    case together
    case stats
    case achievements
    case progress
    case sync
    case account
    case connectedApps
    case settings

    private static let names: [(name: String, destination: Destination)] = [
        ("home", .home), ("library", .library(columnId: nil)), ("hidden", .hidden), ("upcoming", .upcoming), ("together", .together), ("stats", .stats),
        ("achievements", .achievements), ("progress", .progress), ("sync", .sync), ("account", .account), ("connected-apps", .connectedApps),
        ("settings", .settings),
    ]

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

enum AppTab: String, CaseIterable, Identifiable {
    case home, library, upcoming, together, settings
    var id: String { rawValue }

    init(_ destination: Destination?) {
        switch destination ?? .library(columnId: nil) {
        case .home: self = .home
        case .library, .hidden: self = .library
        case .upcoming: self = .upcoming
        case .together: self = .together
        case .stats, .achievements, .progress, .sync, .account, .connectedApps, .settings: self = .settings
        }
    }

    var destination: Destination { Destination(stored: rawValue) ?? .home }

    var title: String {
        switch self {
        case .home: "Home"
        case .together: "Play together"
        default: rawValue.capitalized
        }
    }

    var symbol: String {
        switch self {
        case .home: "house"
        case .library: "books.vertical"
        case .upcoming: "calendar"
        case .together: "person.2"
        case .settings: "gearshape"
        }
    }
}

@Observable @MainActor
final class WindowState {
    var destination: Destination? = .home {
        didSet { if let destination, destination.isLibrary { libraryDestination = destination } }
    }
    private(set) var libraryDestination = Destination.library(columnId: nil)
    var tab: AppTab {
        get { AppTab(destination) }
        set { destination = newValue == .library ? libraryDestination : newValue.destination }
    }
    var search = ""
    var filters: Set<FilterKey> = []
    var path = NavigationPath()
    var selecting = false
    var selected: Set<Int> = []
    var anchor: Int?
    var visibleIds: [Int] = []

    func endSelecting() {
        selecting = false
        selected = []
        anchor = nil
    }
}

enum AuthState: Equatable {
    case checking
    case ready(AuthUser?)
    case signedOut(providers: [String])
    case failed(String)
}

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

    private(set) var serverURL: URL
    private(set) var authState: AuthState = .checking
    var notice: String?
    var refreshError: String?
    var pendingGameId: Int?

    init(defaults: UserDefaults = .standard, session: URLSession = AppSession.api, tokens: any SessionTokenStore = KeychainTokenStore()) {
        self.defaults = defaults
        self.session = Debug.offlineSession ?? session
        self.tokens = tokens
        serverURL = defaults.string(forKey: Key.server).flatMap { try? ServerURL.validate($0) } ?? ServerURL.production
        if let token = Debug.sessionToken { tokens.save(token, for: serverURL) }
    }

    var sessionToken: String? { tokens.token(for: serverURL) }

    var api: APIClient? { APIClient(baseURL: serverURL, sessionToken: sessionToken, session: session) }

    var user: AuthUser? {
        if case .ready(let user) = authState { return user }
        return nil
    }

    var userId: Int? {
        guard case .ready = authState else { return nil }
        return user?.id ?? (defaults.object(forKey: Key.user) as? Int)
    }

    func changeServer(to input: String) async throws {
        let url = try ServerURL.validate(input)
        guard url != serverURL else { return }
        try await APIClient(baseURL: url, session: session).health()
        if let oldServer = api { Task { try? await oldServer.logout() } }
        tokens.remove(for: serverURL)
        serverURL = url
        defaults.set(url.absoluteString, forKey: Key.server)
        defaults.removeObject(forKey: Key.user)
        defaults.removeObject(forKey: Key.wasReady)
        notice = nil
        authState = .checking
    }

    func refreshSession() async {
        guard let api else { return }
        refreshError = nil
        do {
            let providers = try await api.authProviders()
            guard providers.needsSignIn else { return setReady(nil) }
            guard sessionToken != nil else { return authState = .signedOut(providers: providers.providers) }
            setReady(try await api.me())
        } catch APIError.signInRequired {
            await endSession(message: nil)
        } catch {
            keepOrFail(error)
        }
    }

    private func keepOrFail(_ error: Error) {
        if case .ready = authState {
            refreshError = error.userMessage
        } else if (error as? APIError)?.isUnreachable == true, defaults.bool(forKey: Key.wasReady) {
            authState = .ready(nil)
        } else {
            authState = .failed(error.userMessage)
        }
    }

    var needsSessionRefresh: Bool {
        guard case .ready(nil) = authState else { return false }
        return defaults.object(forKey: Key.user) != nil
    }

    func signIn(withCode code: String) async throws {
        guard let api else { return }
        tokens.save(try await api.exchangeNativeCode(code), for: serverURL)
        notice = nil
        await refreshSession()
    }

    func signOut() async {
        try? await api?.logout()
        await endSession(message: nil)
    }

    func accountDeleted() async { await endSession(message: "Your account was deleted.") }

    func handle(_ error: Error) {
        guard case .signInRequired(let server)? = error as? APIError, server == serverURL, case .ready = authState else { return }
        Task { await endSession(message: "Your session ended. Sign in again.") }
    }

    private func setReady(_ user: AuthUser?) {
        if let user { defaults.set(user.id, forKey: Key.user) } else { defaults.removeObject(forKey: Key.user) }
        defaults.set(true, forKey: Key.wasReady)
        authState = .ready(user)
    }

    private func endSession(message: String?) async {
        tokens.remove(for: serverURL)
        defaults.removeObject(forKey: Key.user)
        defaults.removeObject(forKey: Key.wasReady)
        notice = message
        let providers = (try? await api?.authProviders())?.providers ?? []
        authState = .signedOut(providers: providers)
    }
}

extension Error {
    var userMessage: String {
        (self as? LocalizedError)?.errorDescription ?? localizedDescription
    }
}
