import Foundation
import Security

protocol SessionTokenStore: Sendable {
    func token(for server: URL) -> String?
    func save(_ token: String, for server: URL)
    func remove(for server: URL)
}

struct KeychainTokenStore: SessionTokenStore {
    private let service = "dev.gamestack.session"

    private func query(_ server: URL) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: server.absoluteString]
    }

    func token(for server: URL) -> String? {
        var request = query(server)
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &result) == errSecSuccess, let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    func save(_ token: String, for server: URL) {
        remove(for: server)
        var item = query(server)
        item[kSecValueData as String] = Data(token.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(item as CFDictionary, nil)
    }

    func remove(for server: URL) {
        SecItemDelete(query(server) as CFDictionary)
    }
}

final class MemoryTokenStore: SessionTokenStore, @unchecked Sendable {
    private let lock = NSLock()
    private var tokens: [URL: String]

    init(_ initial: [URL: String] = [:]) { tokens = initial }

    func token(for server: URL) -> String? { lock.withLock { tokens[server] } }
    func save(_ token: String, for server: URL) { lock.withLock { tokens[server] = token } }
    func remove(for server: URL) { lock.withLock { _ = tokens.removeValue(forKey: server) } }
}
