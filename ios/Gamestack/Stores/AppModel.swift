import Foundation
import Observation

/// What the sidebar can select.
enum Destination: Hashable {
    case library(columnId: Int?) // nil = All
    case stats
    case achievements
    case sync
    case settings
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
    var destination: Destination? = .library(columnId: nil)
    /// Set when a request says the profile is gone (401); the UI then shows the picker.
    var notice: String?

    init(defaults: UserDefaults = .standard, session: URLSession = AppModel.makeSession()) {
        self.defaults = defaults
        self.session = session
        serverURL = defaults.string(forKey: Key.server).flatMap(ServerURL.normalize)
        let id = defaults.integer(forKey: Key.profile)
        profileId = id > 0 ? id : nil
        #if DEBUG
        // Screenshot helper: `defaults write <bundle id> debugDestination stats|sync|settings|achievements`.
        switch defaults.string(forKey: "debugDestination") {
        case "stats": destination = .stats
        case "sync": destination = .sync
        case "settings": destination = .settings
        case "achievements": destination = .achievements
        default: break
        }
        #endif
    }

    /// A session with a generous on-disk URLCache, so covers survive relaunches and scrolling is smooth.
    static func makeSession() -> URLSession {
        let config = URLSessionConfiguration.default
        config.urlCache = URLCache(memoryCapacity: 64 << 20, diskCapacity: 512 << 20)
        config.requestCachePolicy = .useProtocolCachePolicy
        config.waitsForConnectivity = false
        return URLSession(configuration: config)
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
        destination = .library(columnId: nil)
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
