import SwiftUI

#if DEBUG

/// A session whose requests all fail like a lost connection; used by the UI tests (`-debugOffline YES`).
private enum DebugOffline {
    private final class Failing: URLProtocol {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func startLoading() { client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet)) }
        override func stopLoading() {}
    }

    static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Failing.self]
        return URLSession(configuration: config)
    }()
}

/// Launch arguments the UI tests and screenshot runs use (Debug builds only; Release has the same names with
/// fixed values, so call sites need no `#if`).
enum Debug {
    private static var defaults: UserDefaults { .standard }

    /// `-debugAppearance dark|light`: launch arguments cannot set the simulator's appearance.
    static var appearance: ColorScheme? { ["dark": ColorScheme.dark, "light": .light][defaults.string(forKey: "debugAppearance") ?? ""] }
    /// `-debugDestination library|stats|progress|sync|settings|achievements|upcoming`.
    static var destination: Destination? { defaults.string(forKey: "debugDestination").flatMap(Destination.init(stored:)) }
    /// `-debugGame <igdb id>`: shows that game's detail instead of the library.
    static var game: Int? { defaults.integer(forKey: "debugGame") > 0 ? defaults.integer(forKey: "debugGame") : nil }
    /// `-debugOpenGame <igdb id>`: opens that game as a Home Screen widget link does, before the library is shown.
    static var openGame: Int? { defaults.integer(forKey: "debugOpenGame") > 0 ? defaults.integer(forKey: "debugOpenGame") : nil }
    /// `-debugSort manual|recent|...`: the sort a window starts with (the UI tests ask for `manual`).
    static var sort: SortKey? { defaults.string(forKey: "debugSort").flatMap(SortKey.init(rawValue:)) }
    /// `-debugSessionToken <token>`: a session to sign in with, for servers that need accounts.
    static var sessionToken: String? { defaults.string(forKey: "debugSessionToken") }
    /// `-debugOffline YES`: every API call fails as if the network were down (covers still load).
    static var offlineSession: URLSession? { defaults.bool(forKey: "debugOffline") ? DebugOffline.session : nil }
    /// `-debugNoAnimations YES`: the UI tests do not wait for transitions.
    static func prepare() { if defaults.bool(forKey: "debugNoAnimations") { UIView.setAnimationsEnabled(false) } }
}
#else
enum Debug {
    static let appearance: ColorScheme? = nil
    static let destination: Destination? = nil
    static let game: Int? = nil
    static let openGame: Int? = nil
    static let sort: SortKey? = nil
    static let sessionToken: String? = nil
    static let offlineSession: URLSession? = nil
    static func prepare() {}
}
#endif
