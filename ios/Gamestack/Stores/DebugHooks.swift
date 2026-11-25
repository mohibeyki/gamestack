#if DEBUG
import Foundation

/// A session whose requests all fail like a lost connection; used by the UI tests (`-debugOffline YES`).
enum DebugOffline {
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
#endif
