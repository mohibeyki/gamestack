import SwiftUI

#if DEBUG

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

enum Debug {
    private static var defaults: UserDefaults { .standard }

    static var appearance: ColorScheme? { ["dark": ColorScheme.dark, "light": .light][defaults.string(forKey: "debugAppearance") ?? ""] }
    static var destination: Destination? { defaults.string(forKey: "debugDestination").flatMap(Destination.init(stored:)) }
    static var game: Int? { defaults.integer(forKey: "debugGame") > 0 ? defaults.integer(forKey: "debugGame") : nil }
    static var openGame: Int? { defaults.integer(forKey: "debugOpenGame") > 0 ? defaults.integer(forKey: "debugOpenGame") : nil }
    static var sort: SortKey? { defaults.string(forKey: "debugSort").flatMap(SortKey.init(rawValue:)) }
    static var sessionToken: String? { defaults.string(forKey: "debugSessionToken") }
    static var offlineSession: URLSession? { defaults.bool(forKey: "debugOffline") ? DebugOffline.session : nil }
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
