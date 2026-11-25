import Foundation
import Testing
@testable import Gamestack

struct ServerURLTests {
    @Test func addsSchemeAndStripsSlashes() {
        #expect(ServerURL.normalize("192.168.1.10:8080")?.absoluteString == "http://192.168.1.10:8080")
        #expect(ServerURL.normalize("  http://nas.local:8080/  ")?.absoluteString == "http://nas.local:8080")
        #expect(ServerURL.normalize("https://games.example.ts.net///")?.absoluteString == "https://games.example.ts.net")
    }

    @Test func keepsSubPathAndDropsQuery() {
        #expect(ServerURL.normalize("https://nas/gamestack/?x=1#top")?.absoluteString == "https://nas/gamestack")
    }

    @Test func rejectsNonsense() {
        #expect(ServerURL.normalize("") == nil)
        #expect(ServerURL.normalize("not a url") == nil)
        #expect(ServerURL.normalize("ftp://host") == nil)
        #expect(ServerURL.normalize("http://") == nil)
    }

    @Test func imageUrlsAreHttpsAndLarge() {
        #expect(ServerURL.image("//images.igdb.com/igdb/image/upload/t_thumb/co1.jpg")?.absoluteString
                == "https://images.igdb.com/igdb/image/upload/t_cover_big/co1.jpg")
        #expect(ServerURL.image("http://images.igdb.com/x/t_cover_big/a.jpg")?.scheme == "https")
        #expect(ServerURL.image("https://image.api.playstation.com/a.png", large: false)?.absoluteString == "https://image.api.playstation.com/a.png")
        #expect(ServerURL.image(nil) == nil)
        #expect(ServerURL.image("  ") == nil)
    }

    @Test func profileHeaderAndEncodedIds() throws {
        let client = APIClient(baseURL: URL(string: "http://h:1/base")!, profileId: 7)
        let request = try client.makeRequest("GET", "/api/v1/board")
        #expect(request.value(forHTTPHeaderField: "X-Gamestack-Profile") == "7")
        #expect(request.url?.absoluteString == "http://h:1/base/api/v1/board")
        let item = UnmatchedItem(store: .psn, itemId: "concept:12/3 x", title: "x")
        #expect(client.itemPath(item, "match") == "/api/v1/sync/psn/items/concept:12%2F3%20x/match")
        let anonymous = try APIClient(baseURL: URL(string: "http://h:1")!, profileId: nil).makeRequest("GET", "/api/v1/profiles")
        #expect(anonymous.value(forHTTPHeaderField: "X-Gamestack-Profile") == nil)
    }
}

private func card(
    id: Int, name: String, stores: [StoreSource] = [], rating: Int? = nil, release: String? = nil, dlc: [GameSummary] = []
) -> Card {
    Card(id: id, igdbId: id * 10, position: id, notes: "", userRating: rating, finishDate: nil,
         game: GameSummary(igdbId: id * 10, name: name, releaseDate: release), stores: stores, dlc: dlc)
}

private func store(_ platform: String, minutes: Int? = nil, last: String? = nil, progress: Int? = nil, perfect: Bool = false, platinum: Bool = false) -> StoreSource {
    StoreSource(platform: platform, appId: "1", playtimeForever: minutes, lastPlayedAt: last, trophyProgress: progress,
                platinum: platinum, perfect: perfect)
}

private func board(_ cards: [Card]) -> Board {
    Board(columns: [Column(id: 1, name: "Owned", position: 1, cards: cards)], syncing: nil)
}

struct LibraryLogicTests {
    let cards = [
        card(id: 1, name: "Zelda", stores: [store("Steam", minutes: 600, last: "2026-01-02T00:00:00")], rating: 5, release: "2017-03-03"),
        card(id: 2, name: "alpha", stores: [store("GOG")], release: "2020-01-01"),
        card(id: 3, name: "Brawl", stores: [store("Steam", minutes: 0)], rating: 2),
        card(id: 4, name: "Celeste", stores: [store("PlayStation", minutes: 60, progress: 100, perfect: true, platinum: true)],
             dlc: [GameSummary(igdbId: 1, name: "DLC")]),
        card(id: 5, name: "Dusk"),
    ]

    private func names(_ entries: [Entry]) -> [String] { entries.map(\.card.game.name) }

    @Test func unknownPlaytimeIsNotUnplayed() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        // Only the Steam game with 0 minutes is unplayed; GOG (nil) and no-store games are unknown.
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.unplayed])) == ["Brawl"])
        #expect(cards[1].hoursPlayed == nil)
        #expect(cards[4].hoursPlayed == nil)
    }

    @Test func storeAndFlagFilters() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.steam])) == ["Zelda", "Brawl"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.gog])) == ["alpha"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.psn, .platinum])) == ["Celeste"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.rated])) == ["Zelda", "Brawl"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.dlc])) == ["Celeste"])
        #expect(names(LibraryLogic.filter(all, search: "", filters: [.steam, .rated, .unplayed])) == ["Brawl"])
    }

    @Test func searchIgnoresCase() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        #expect(names(LibraryLogic.filter(all, search: "  ZEL ", filters: [])) == ["Zelda"])
        #expect(LibraryLogic.filter(all, search: "nothing", filters: []).isEmpty)
    }

    @Test func sorts() {
        let all = LibraryLogic.entries(in: board(cards), columnId: nil)
        #expect(names(LibraryLogic.sort(all, by: .manual)) == ["Zelda", "alpha", "Brawl", "Celeste", "Dusk"])
        #expect(names(LibraryLogic.sort(all, by: .title)) == ["alpha", "Brawl", "Celeste", "Dusk", "Zelda"])
        // Most played: 10h, 1h, 0h, then unknown last in their own order.
        #expect(names(LibraryLogic.sort(all, by: .played)) == ["Zelda", "Celeste", "Brawl", "alpha", "Dusk"])
        #expect(names(LibraryLogic.sort(all, by: .recent)).first == "Zelda")
        #expect(names(LibraryLogic.sort(all, by: .release)).prefix(2) == ["alpha", "Zelda"])
        #expect(names(LibraryLogic.sort(all, by: .rating)).prefix(2) == ["Zelda", "Brawl"])
    }

    @Test func countsFollowFilters() {
        let b = Board(columns: [
            Column(id: 1, name: "Owned", position: 1, cards: Array(cards.prefix(3))),
            Column(id: 2, name: "Done", position: 2, cards: Array(cards.suffix(2))),
        ], syncing: nil)
        let none = LibraryLogic.counts(in: b, search: "", filters: [])
        #expect(none.all == 5)
        #expect(none.byColumn == [1: 3, 2: 2])
        let steam = LibraryLogic.counts(in: b, search: "", filters: [.steam])
        #expect(steam.all == 2)
        #expect(steam.byColumn == [1: 2, 2: 0])
    }

    @Test func columnScopedEntries() {
        let b = Board(columns: [
            Column(id: 1, name: "A", position: 1, cards: [cards[0]]),
            Column(id: 2, name: "B", position: 2, cards: [cards[1]]),
        ], syncing: nil)
        #expect(LibraryLogic.entries(in: b, columnId: 2).map(\.card.id) == [2])
        #expect(LibraryLogic.entries(in: b, columnId: nil).map(\.columnName) == ["A", "B"])
    }

    @Test func playtimeAndProgressHelpers() {
        #expect(cards[0].hoursPlayed == 10)
        #expect(cards[3].trophyProgress == 100)
        #expect(cards[3].hasPlatinum)
        #expect(cards[3].isCompleted)
        #expect(cards[0].storeLabel == "Steam")
        #expect(card(id: 9, name: "x", stores: [store("Steam"), store("PlayStation")]).storeLabel == "Steam + PS")
        #expect(cards[4].storeLabel == "Library")
        #expect(Format.hours(0) == "")
        #expect(Format.hours(2.54) == "2.5h")
        #expect(Format.hours(12.6) == "13h")
        #expect(Format.playtime(minutes: 90) == "1.5 h")
        #expect(Format.playtime(minutes: 60 * 1234) == "1,234 h")
    }

    @Test func timeToBeatText() {
        #expect(Format.timeToBeat(nil) == nil)
        #expect(Format.timeToBeat(TimeToBeat(hastily: 8.5, normally: 12.0, completely: 20.3, count: 14)) == "~12\u{00A0}h main · 20\u{00A0}h complete")
        #expect(Format.timeToBeat(TimeToBeat(hastily: 8.5, normally: nil, completely: nil)) == "~8.5\u{00A0}h main")
        #expect(Format.timeToBeat(TimeToBeat(hastily: nil, normally: nil, completely: 30)) == "~30\u{00A0}h complete")
        #expect(Format.timeToBeat(TimeToBeat(hastily: nil, normally: 5, completely: 5.2)) == "~5\u{00A0}h main")
        #expect(Format.timeToBeat(TimeToBeat()) == nil)
        let g = try? APIClient.decode(GameSummary.self, from: Data(#"{"igdb_id":1,"name":"x","time_to_beat":{"hastily":1.5,"normally":null,"completely":3.0,"count":null}}"#.utf8))
        #expect(g?.timeToBeat?.hastily == 1.5)
    }

    @Test func syncingMessage() {
        #expect(Format.syncingMessage(nil) == nil)
        #expect(Format.syncingMessage([]) == nil)
        #expect(Format.syncingMessage(["steam"]) == "Updating from Steam…")
        #expect(Format.syncingMessage(["steam", "psn", "gog"]) == "Updating from Steam, PlayStation and GOG…")
    }

    @Test func coverFallsBackToStoreArtwork() {
        var c = card(id: 1, name: "x", stores: [StoreSource(platform: "GOG", appId: "1", imageUrl: "https://images.gog-statics.com/a.jpg")])
        #expect(c.coverURL?.absoluteString == "https://images.gog-statics.com/a.jpg")
        c.game.coverUrl = "//images.igdb.com/igdb/image/upload/t_thumb/co.jpg"
        #expect(c.coverURL?.absoluteString == "https://images.igdb.com/igdb/image/upload/t_cover_big/co.jpg")
    }

    @Test func dragPayloadRoundTrips() {
        #expect(DragPayload.cardId(DragPayload.text(cardId: 42)) == 42)
        #expect(DragPayload.cardId("hello") == nil)
    }
}

struct NoticeTests {
    private let now = DateParsing.date("2026-01-10T00:00:00Z")!

    @Test func psnExpiry() {
        func psn(_ expires: String?, configured: Bool = true, reconnect: Bool = false) -> IntegrationStatuses.PSN {
            .init(configured: configured, onlineId: nil, expiresAt: expires, needsReconnect: reconnect)
        }
        #expect(ConnectionNotice.psn(nil, now: now) == nil)
        #expect(ConnectionNotice.psn(psn("2026-03-10T00:00:00+00:00"), now: now) == nil)
        #expect(ConnectionNotice.psn(psn("2026-01-13T00:00:00+00:00"), now: now) == "Your PlayStation sign-in expires in 3 days.")
        #expect(ConnectionNotice.psn(psn("2026-01-11T00:00:00+00:00"), now: now) == "Your PlayStation sign-in expires in 1 day.")
        #expect(ConnectionNotice.psn(psn(nil, reconnect: true), now: now) == "Your PlayStation sign-in has expired.")
        #expect(ConnectionNotice.psn(psn(nil, configured: false), now: now) == nil)
    }

    @Test func gogReconnect() {
        #expect(ConnectionNotice.gog(.init(configured: false, username: nil, needsReconnect: true, loginUrl: nil)) == "Your GOG sign-in has expired.")
        #expect(ConnectionNotice.gog(nil) == nil)
    }

    @Test func dateParsing() {
        #expect(DateParsing.date("2026-11-25T02:51:07.037487") != nil)
        #expect(DateParsing.date("2026-11-25T02:51:07") != nil)
        #expect(DateParsing.date("2026-11-25") != nil)
        #expect(DateParsing.date("2026-11-25T02:51:07+00:00") != nil)
        #expect(DateParsing.date("garbage") == nil)
        #expect(DateParsing.date(nil) == nil)
    }
}

