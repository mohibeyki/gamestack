import Foundation

struct ConnectedApps: Decodable, Sendable {
    let mcpUrl: String
    var apps: [ConnectedApp]
    let changes: [AppChange]
}

struct ConnectedApp: Decodable, Identifiable, Sendable {
    let id: Int
    let name: String
    let verified: Bool
    let access: String
    let createdAt: String
    var lastUsedAt: String?
    var redirectHost: String?

    var accessLabel: String { access == "write" ? "Read and change" : "Read only" }

    var lastUsedText: String {
        guard let date = DateParsing.date(lastUsedAt) else { return "Never used" }
        return "Last used \(date.formatted(.relative(presentation: .named)))"
    }
}

struct AppChange: Decodable, Identifiable, Sendable {
    let id: Int
    let app: String
    let summary: String
    let createdAt: String

    var relativeTime: String { DateParsing.date(createdAt)?.formatted(.relative(presentation: .named)) ?? "" }
}
