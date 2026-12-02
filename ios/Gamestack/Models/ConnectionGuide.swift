import Foundation

/// The words of a store's connection sheet, from the web's `psnmodal.tsx`. Steps are Markdown.
struct ConnectionGuide {
    let title: String
    let intro: String
    let steps: [String]
    let field: String
    let placeholder: String
    let empty: String
    let note: String

    static func make(_ store: UnmatchedItem.Store, gogLoginURL: URL? = nil, nintendoLoginURL: URL? = nil, nintendoLoginError: String? = nil) -> ConnectionGuide? {
        switch store {
        case .psn:
            ConnectionGuide(
                title: "PlayStation",
                intro: "PlayStation has no public sign-in for apps, so you hand Gamestack a one-time code from your own browser session.",
                steps: [
                    "Sign in at [playstation.com](https://www.playstation.com) in your browser.",
                    "Then open [ca.account.sony.com/api/v1/ssocookie](https://ca.account.sony.com/api/v1/ssocookie).",
                    "Copy the `npsso` value (pasting the whole page text is fine) and paste it below.",
                ],
                field: "NPSSO code", placeholder: "Paste NPSSO", empty: "Paste your NPSSO code first.",
                note: "Gamestack swaps the code for an expiring sign-in and does not keep the NPSSO itself, so you will need to reconnect from time to time. This uses an unofficial PlayStation API that may stop working.")
        case .gog:
            ConnectionGuide(
                title: "GOG",
                intro: "GOG has no public API for apps, so you sign in on GOG's own page and hand Gamestack the one-time code it ends with.",
                steps: [
                    "Open \(gogLoginURL.map { "[the GOG sign-in page](\($0.absoluteString))" } ?? "the GOG sign-in page") and log in.",
                    "You land on a mostly blank page. Copy its address (or just the value after `code=`).",
                    "Paste it below.",
                ],
                field: "Code or redirect URL", placeholder: "Paste code or URL", empty: "Paste the code or the redirect URL first.",
                note: "Gamestack swaps the code for a sign-in and does not keep the code itself. Only your owned games and their titles are synced. This uses GOG's unofficial Galaxy sign-in, which may stop working.")
        case .nintendo:
            ConnectionGuide(
                title: "Nintendo",
                intro: "Nintendo has no public API for apps, so you sign in on Nintendo's own page and hand Gamestack the link of its Select this account button.",
                steps: [
                    "Open \(nintendoLoginURL.map { "[the Nintendo login page](\($0.absoluteString))" } ?? (nintendoLoginError == nil ? "the Nintendo login page (loading…)" : "the Nintendo login page (unavailable)")) and sign in.",
                    "On the **Select this account** page, touch and hold the button and choose **Copy Link**. Do not tap it.",
                    "Paste the copied link below.",
                ],
                field: "Copied link", placeholder: "Paste the copied link (npf…://auth#session_token_code=…)", empty: "Paste the copied link first.",
                note: "\(nintendoLoginError.map { "\($0). " } ?? "")The console must be paired with the Nintendo Switch Parental Controls app. Nintendo only records playtime from the day it was paired, so a new connection may show no games yet. Gamestack keeps the sign-in (not the link) encrypted, so it will not ask again. This uses an unofficial Nintendo API that may stop working.")
        case .steam:
            ConnectionGuide(
                title: "Steam",
                intro: "This server has no sign-in, so enter your SteamID yourself. The Steam Web API key is set on the server.",
                steps: [],
                field: "SteamID64", placeholder: "17-digit SteamID64", empty: "Enter your 17-digit SteamID64.",
                note: "Your Steam game details must be visible to the Steam Web API.")
        case .xbox:
            nil
        }
    }

    /// The message when the input cannot be right, or nil. A saved Steam ID may stay blank.
    func problem(with input: String, store: UnmatchedItem.Store, configured: Bool) -> String? {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        if store == .steam {
            if text.isEmpty, configured { return nil }
            return text.count == 17 && text.allSatisfy(\.isNumber) ? nil : empty
        }
        return text.isEmpty ? empty : nil
    }

    static func success(_ title: String, account: String?) -> String {
        account.map { "Connected to \(title) as \($0)." } ?? "Connected to \(title)."
    }
}
