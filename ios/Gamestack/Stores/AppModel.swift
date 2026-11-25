import Foundation
import Observation

/// What the sidebar can select.
enum Destination: Hashable {
    case library(columnId: Int?) // nil = All
    case stats
    case achievements
    case sync
    case settings

    /// A string form for `@SceneStorage`, so each window reopens where it was.
    var stored: String {
        switch self {
        case .library(let id): id.map { "library:\($0)" } ?? "library"
        case .stats: "stats"
        case .achievements: "achievements"
        case .sync: "sync"
        case .settings: "settings"
        }
    }

    init?(stored: String) {
        switch stored {
        case "library": self = .library(columnId: nil)
        case "stats": self = .stats
        case "achievements": self = .achievements
        case "sync": self = .sync
        case "settings": self = .settings
        default:
            guard stored.hasPrefix("library:"), let id = Int(stored.dropFirst("library:".count)) else { return nil }
            self = .library(columnId: id)
        }
    }
}

/// State that belongs to one window: where it is and what it searches and filters. Two windows of the app
/// can show different statuses at once.
@Observable @MainActor
final class WindowState {
    var destination: Destination? = .library(columnId: nil)
    var search = ""
    var filters: Set<FilterKey> = []
}

/// App-wide state: which server, which profile, and where the user is. Persisted in UserDefaults.
@Observable @MainActor
final class AppModel {
    private enum Key {
        static let server = "serverURL"
        static let profile = "profileId"
    }

    private let defaults: UserDefaults
    private let session: URLSession

    private(set) var serverURL: URL?
    private(set) var profileId: Int?
    /// Set when a request says the profile is gone (401); the UI then shows the picker.
    var notice: String?

    init(defaults: UserDefaults = .standard, session: URLSession = AppSession.shared) {
        self.defaults = defaults
        #if DEBUG
        // UI tests: `-debugOffline YES` makes every API call fail as if the network were down (covers still load).
        self.session = defaults.bool(forKey: "debugOffline") ? DebugOffline.session : session
        #else
        self.session = session
        #endif
        serverURL = defaults.string(forKey: Key.server).flatMap(ServerURL.normalize)
        let id = defaults.integer(forKey: Key.profile)
        profileId = id > 0 ? id : nil
    }

    var api: APIClient? {
        guard let serverURL else { return nil }
        return APIClient(baseURL: serverURL, profileId: profileId, session: session)
    }

    var hasServer: Bool { serverURL != nil }
    var hasProfile: Bool { profileId != nil }

    /// Validates the address against `/api/v1/health` and stores it only if the server answers.
    func connect(to input: String) async throws {
        guard let url = ServerURL.normalize(input) else { throw APIError.invalidURL }
        try await APIClient(baseURL: url, profileId: nil, session: session).health()
        if url != serverURL { profileId = nil; defaults.removeObject(forKey: Key.profile) }
        serverURL = url
        defaults.set(url.absoluteString, forKey: Key.server)
    }

    func disconnect() {
        serverURL = nil
        profileId = nil
        defaults.removeObject(forKey: Key.server)
        defaults.removeObject(forKey: Key.profile)
    }

    func select(profile: Profile) {
        profileId = profile.id
        defaults.set(profile.id, forKey: Key.profile)
        notice = nil
    }

    func switchProfile() {
        profileId = nil
        defaults.removeObject(forKey: Key.profile)
    }

    /// Call from any failed request: a stale profile sends the user back to the picker.
    func handle(_ error: Error) {
        if let api = error as? APIError, api == .profileRequired, profileId != nil {
            switchProfile()
            notice = "That profile is gone. Choose who's playing."
        }
    }

    var webURL: URL? { serverURL }
}

extension Error {
    /// A message fit for the user.
    var userMessage: String {
        (self as? LocalizedError)?.errorDescription ?? localizedDescription
    }
}
