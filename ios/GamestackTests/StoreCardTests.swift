import Foundation
import Testing
@testable import Gamestack

private func statuses(_ json: String) throws -> IntegrationStatuses { try APIClient.decode(IntegrationStatuses.self, from: Data(json.utf8)) }
private func run(_ json: String) throws -> SyncRun { try APIClient.decode(SyncRun.self, from: Data(json.utf8)) }
private func user(steam: Bool = true, xbox: Bool = false, discord: Bool = true) throws -> AuthUser {
    func provider(_ on: Bool, _ name: String) -> String { on ? #"{"id":"1","name":"\#(name)","avatar_url":null,"linked_at":"2026-11-01T10:00:00+00:00"}"# : "null" }
    let json = #"{"id":1,"display_name":"Ada","is_admin":false,"providers":{"discord":\#(provider(discord, "AdaD")),"steam":\#(provider(steam, "AdaS")),"xbox":\#(provider(xbox, "AdaX"))}}"#
    return try APIClient.decode(AuthUser.self, from: Data(json.utf8))
}

private let ready = #""service":{"igdb":{"configured":true},"steam":{"configured":true},"xbox":{"configured":true}}"#

@MainActor
struct AuthCallbackTests {
    @Test func codeLinkCodeAndError() throws {
        #expect(AuthCallback(try #require(URL(string: "gamestack://auth?code=abc"))) == .signIn(code: "abc"))
        #expect(AuthCallback(try #require(URL(string: "gamestack://auth?link_code=xyz"))) == .linkCode("xyz"))
        #expect(AuthCallback(try #require(URL(string: "gamestack://auth?error=already_linked"))) == .failed(code: "already_linked"))
        #expect(AuthCallback(try #require(URL(string: "gamestack://auth"))) == .failed(code: nil))
    }

    @Test func linkErrorsHaveWords() {
        for code in ["already_linked", "provider_linked", "sign_in_required", "link_code_invalid", "wrong_user"] {
            #expect(SignInView.message(forFailure: code, fallback: "x") != "x")
        }
        #expect(SignInView.message(forFailure: "nope", fallback: "Linking failed. Try again.") == "Linking failed. Try again.")
    }

    @Test func linkTicketGoesInTheLoginURL() async throws {
        let client = APIClient(baseURL: try #require(URL(string: "http://h:1")), sessionToken: "tok")
        let request = try client.makeRequest("GET", "/api/auth/xbox/login", query: [URLQueryItem(name: "link", value: "1"), URLQueryItem(name: "native", value: "1"), URLQueryItem(name: "ticket", value: "t1")])
        #expect(request.url?.absoluteString == "http://h:1/api/auth/xbox/login?link=1&native=1&ticket=t1")
    }
}

struct StoreCardStateTests {
    @Test func steamWithoutAccountsUsesTheSteamId() throws {
        let s = try statuses(#"{"psn":{"configured":false},"steam":{"configured":true,"steam_id_hint":"••••1234"},\#(ready)}"#)
        let card = StoreCardLogic.card(.steam, statuses: s, user: nil)
        #expect(card == StoreCardInfo(state: .connected, identity: "SteamID ••••1234"))
        #expect(StoreCardLogic.actions(.steam, card) == [.sync, .configure("Configure")])
    }

    @Test func steamWithAccountsIsLinkedOrNot() throws {
        let linked = try statuses(#"{"psn":{"configured":false},"steam":{"configured":true,"linked":true},\#(ready)}"#)
        let card = StoreCardLogic.card(.steam, statuses: linked, user: try user())
        #expect(card.identity == "Linked as AdaS")
        #expect(StoreCardLogic.actions(.steam, card) == [.sync])
        let unlinked = try statuses(#"{"psn":{"configured":false},"steam":{"configured":false,"linked":false},\#(ready)}"#)
        let open = StoreCardLogic.card(.steam, statuses: unlinked, user: try user(steam: false))
        #expect(open.state == .unlinked)
        #expect(StoreCardLogic.actions(.steam, open) == [.link("Link Steam")])
    }

    @Test func steamKeyMissingOnTheServer() throws {
        let s = try statuses(#"{"psn":{"configured":false},"steam":{"configured":false},"service":{"igdb":{"configured":true},"steam":{"configured":false,"message":"Set STEAM_API_KEY in .env"}}}"#)
        let card = StoreCardLogic.card(.steam, statuses: s, user: nil)
        #expect(card.state == .unavailable)
        #expect(card.warning == "Set STEAM_API_KEY in .env")
        #expect(StoreCardLogic.actions(.steam, card).isEmpty)
    }

    @Test func xboxStates() throws {
        let off = try statuses(#"{"psn":{"configured":false},"steam":{"configured":false},"xbox":{"configured":false},\#(ready)}"#)
        #expect(StoreCardLogic.card(.xbox, statuses: off, user: try user(xbox: true)).state == .unlinked)
        #expect(StoreCardLogic.actions(.xbox, StoreCardLogic.card(.xbox, statuses: off, user: try user())) == [.link("Link Xbox")])
        let expired = try statuses(#"{"psn":{"configured":false},"steam":{"configured":false},"xbox":{"configured":false,"gamertag":"Tag","needs_reconnect":true},\#(ready)}"#)
        let card = StoreCardLogic.card(.xbox, statuses: expired, user: try user(xbox: true))
        #expect(card.state == .reconnect)
        #expect(card.identity == "Linked as Tag")
        #expect(StoreCardLogic.actions(.xbox, card) == [.link("Reconnect")])
        let none = StoreCardLogic.card(.xbox, statuses: off, user: nil)
        #expect(none.state == .unavailable)
        #expect(none.warning == "Xbox needs sign-in, which this server has turned off.")
    }

    @Test func tokenStoresConnectReconnectConfigure() throws {
        let s = try statuses(#"{"psn":{"configured":true,"online_id":"ada_ps","expires_at":"2026-12-05T00:00:00+00:00"},"steam":{"configured":false},"gog":{"configured":false,"needs_reconnect":true},"nintendo":{"configured":false},\#(ready)}"#)
        let now = try #require(DateParsing.date("2026-12-02T00:00:00+00:00"))
        let psn = StoreCardLogic.card(.psn, statuses: s, user: nil, now: now)
        #expect(psn.identity == "Signed in as ada_ps")
        #expect(psn.warning == "Sign-in expires in 3 days")
        #expect(StoreCardLogic.actions(.psn, psn) == [.sync, .configure("Configure")])
        #expect(StoreCardLogic.actions(.gog, StoreCardLogic.card(.gog, statuses: s, user: nil)) == [.configure("Reconnect")])
        #expect(StoreCardLogic.actions(.nintendo, StoreCardLogic.card(.nintendo, statuses: s, user: nil)) == [.configure("Connect")])
    }

    @Test func expiryHintWording() {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        func iso(_ days: Double) -> String { Date(timeInterval: days * 86400, since: now).formatted(.iso8601) }
        #expect(StoreCardLogic.expiryHint(iso(20), now: now) == nil)
        #expect(StoreCardLogic.expiryHint(iso(1), now: now) == "Sign-in expires in 1 day")
        #expect(StoreCardLogic.expiryHint(iso(-1), now: now) == "Sign-in has expired")
        #expect(StoreCardLogic.expiryHint(nil, now: now) == nil)
    }

    @Test func syncLineAndAgo() throws {
        let now = try #require(DateParsing.date("2026-12-02T12:00:00+00:00"))
        let done = try run(#"{"id":1,"platform":"steam","status":"completed","started_at":"2026-12-02T09:50:00+00:00","finished_at":"2026-12-02T10:00:00+00:00","summary":{}}"#)
        #expect(StoreCardLogic.syncLine(lastRun: done, count: 31, now: now) == "Synced 2 hours ago · 31 in your library")
        let failed = try run(#"{"id":2,"platform":"steam","status":"failed","started_at":"2026-12-02T09:50:00+00:00","summary":{}}"#)
        #expect(StoreCardLogic.syncLine(lastRun: failed, count: 0, now: now) == "Last sync failed")
        #expect(StoreCardLogic.syncLine(lastRun: nil, count: 0, now: now) == "Not synced yet")
        #expect(StoreCardLogic.syncedAgo(now, now: now) == "just now")
        #expect(StoreCardLogic.syncedAgo(now.addingTimeInterval(-60), now: now) == "1 minute ago")
        #expect(StoreCardLogic.syncedAgo(now.addingTimeInterval(-86400 * 3), now: now) == "3 days ago")
        #expect(StoreCardLogic.needsMatchLabel(1) == "1 needs a match")
        #expect(StoreCardLogic.needsMatchLabel(4) == "4 need a match")
    }

    @Test func lastRunSkipsRunningOnes() throws {
        let runs = [try run(#"{"id":3,"platform":"gog","status":"running","summary":{}}"#), try run(#"{"id":2,"platform":"gog","status":"completed","summary":{}}"#)]
        #expect(StoreCardLogic.lastRun(of: .gog, in: runs)?.id == 2)
        #expect(StoreCardLogic.lastRun(of: .steam, in: runs) == nil)
    }

    @Test func runNotesShowWishlistAndSkippedSources() throws {
        let r = try run(#"{"id":1,"platform":"steam","status":"completed","summary":{"note":"Rate limited","wishlist_items":12,"wishlist_added":7,"skipped_sources":[{"source":"played","error":"timeout"}]}}"#)
        let notes = StoreCardLogic.runNotes(r)
        #expect(notes.map(\.text) == ["Rate limited", "12 wishlisted on Steam, 7 added", "Played list unavailable: timeout"])
        #expect(notes.map(\.isWarning) == [false, false, true])
    }

    @Test func igdbMissingBlocksSync() throws {
        #expect(StoreCardLogic.canSync(try statuses(#"{"psn":{"configured":false},"steam":{"configured":false},"service":{"igdb":{"configured":false},"steam":{"configured":true}}}"#)) == false)
        #expect(StoreCardLogic.canSync(try statuses(#"{"psn":{"configured":false},"steam":{"configured":false}}"#)))
    }
}

struct SyncProgressTests {
    @Test func stageAndCounts() throws {
        let working = try run(#"{"id":1,"platform":"xbox","status":"running","summary":{},"progress":{"stage":"Reading titles","done":12,"total":40}}"#)
        #expect(SyncProgress.stageText(working) == "Reading titles 12/40")
        #expect(SyncProgress.text(working) == "Xbox: Reading titles 12/40")
        #expect(SyncProgress.count(working)?.done == 12)
        let queued = try run(#"{"id":2,"platform":"gog","status":"queued","summary":{}}"#)
        #expect(SyncProgress.stageText(queued) == "Waiting to start")
        #expect(SyncProgress.count(queued) == nil)
        let started = try run(#"{"id":3,"platform":"gog","status":"running","summary":{},"progress":{"done":0,"total":0}}"#)
        #expect(SyncProgress.stageText(started) == "Working")
    }

    @Test func labelNamesTheRunningOneAndHowManyWait() throws {
        let queued = try run(#"{"id":2,"platform":"steam","status":"queued","summary":{}}"#)
        let running = try run(#"{"id":3,"platform":"xbox","status":"running","summary":{}}"#)
        #expect(SyncProgress.label([queued, running]) == "Xbox sync +1")
        #expect(SyncProgress.label([queued]) == "Steam sync")
        #expect(SyncProgress.label([]) == nil)
        #expect(SyncProgress.spoken([queued, running]) == "Steam: Waiting to start; Xbox: Working")
    }
}

struct AccountLogicTests {
    @Test func lastSignInMethodStays() throws {
        #expect(AccountLogic.canUnlink(try user(steam: false, discord: true)) == false)
        #expect(AccountLogic.canUnlink(try user(steam: true, discord: true)))
        #expect(AccountLogic.canUnlink(try user(steam: false, xbox: true, discord: false)) == false)
    }

    @Test func providerLine() throws {
        let u = try user()
        #expect(AccountLogic.providerLine(u.providers["steam"] ?? nil).hasPrefix("AdaS · linked "))
        #expect(AccountLogic.providerLine(nil) == "Not linked")
    }

    @Test func connectionRows() throws {
        let s = try statuses(#"{"psn":{"configured":true,"online_id":"ada_ps"},"steam":{"configured":false},"gog":{"configured":false,"needs_reconnect":true},\#(ready)}"#)
        let psn = AccountLogic.connection(.psn, statuses: s, user: nil)
        #expect(psn.connected && psn.summary == "Connected as ada_ps")
        let gog = AccountLogic.connection(.gog, statuses: s, user: nil)
        #expect(gog.needsReconnect && gog.summary == "Sign-in expired. Reconnect to keep syncing.")
        let nintendo = AccountLogic.connection(.nintendo, statuses: s, user: nil)
        #expect(!nintendo.connected && nintendo.summary == "Not connected")
    }
}

struct ConnectionGuideTests {
    @Test func inputChecks() throws {
        let psn = try #require(ConnectionGuide.make(.psn))
        #expect(psn.problem(with: " ", store: .psn, configured: false) == "Paste your NPSSO code first.")
        #expect(psn.problem(with: "abc", store: .psn, configured: true) == nil)
        let steam = try #require(ConnectionGuide.make(.steam))
        #expect(steam.problem(with: "123", store: .steam, configured: false) != nil)
        #expect(steam.problem(with: "", store: .steam, configured: true) == nil)
        #expect(steam.problem(with: "76561198000000000", store: .steam, configured: false) == nil)
        #expect(ConnectionGuide.make(.xbox) == nil)
    }

    @Test func gogStepLinksTheLoginPage() throws {
        let url = try #require(URL(string: "https://auth.gog.com/auth?x=1"))
        #expect(try #require(ConnectionGuide.make(.gog, gogLoginURL: url)).steps[0] == "Open [the GOG sign-in page](https://auth.gog.com/auth?x=1) and log in.")
        #expect(try #require(ConnectionGuide.make(.gog)).steps[0] == "Open the GOG sign-in page and log in.")
        #expect(ConnectionGuide.success("GOG", account: "ada") == "Connected to GOG as ada.")
        #expect(ConnectionGuide.success("GOG", account: nil) == "Connected to GOG.")
    }

    @Test func onlyNintendoWarnsAboutPlaytimeThatCannotComeBack() {
        #expect(StorePurge.message("Nintendo").hasSuffix("Nintendo playtime older than about 12 months cannot be restored."))
        #expect(StorePurge.message("GOG").hasSuffix("that you have not changed."))
    }
}
