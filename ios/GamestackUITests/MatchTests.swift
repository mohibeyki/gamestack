import XCTest

@MainActor
/// Linking unmatched titles and changing a game's match, by IGDB ID or link (the seeded server has no IGDB keys, so only known IDs work).
final class MatchTests: GamestackUITestCase {
    private let helpText = "Enter an IGDB ID or an IGDB game link like https://www.igdb.com/games/hades"

    private func enterReference(_ text: String) {
        let field = expect(element("igdb-ref-field"))
        field.tap()
        field.typeText(text)
        element("igdb-ref-submit").tap()
    }

    func testUnmatchedTitleLinksByIGDBID() throws {
        let items = (Backend.call("GET", "/sync/steam/unmatched").json as? [String: Any])?["items"] as? [[String: Any]]
        let rowId = "unmatched-" + (try XCTUnwrap(items?.first?["app_id"] as? String))
        launch(destination: "sync")
        let row = element(rowId)
        reveal(row)
        expect(row)
        row.tap()
        expect(element("igdb-ref-field"))
        enterReference("not a game link")
        XCTAssertTrue(expect(element("picker-error")).label.contains(helpText), "The server's message is not shown")
        shot("match-error")
        element("igdb-ref-field").tap()
        element("igdb-ref-field").typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 20))
        enterReference("9001")
        waitUntil { !self.app.navigationBars["Link title"].exists }
        waitUntil { !self.element(rowId).exists }
        XCTAssertNotNil(Backend.card(9001), "The linked game has no card")
    }

    func testChangeMatchOpensTheNewGame() throws {
        launch(game: 1025)
        let change = element("change-match")
        reveal(change)
        change.tap()
        expect(app.navigationBars["Change match"])
        enterReference("9001")
        expect(app.navigationBars["Sifu"], timeout: 15)
        XCTAssertNotNil(Backend.card(9001))
        XCTAssertNil(Backend.card(1025))
        addTeardownBlock { Backend.call("POST", "/games/9001/match", body: ["igdb_id": 1025]) }
    }

    func testChangeMatchShowsTheServerMessage() {
        launch(game: 1025)
        let change = element("change-match")
        reveal(change)
        change.tap()
        enterReference("nonsense")
        XCTAssertTrue(expect(element("picker-error")).label.contains(helpText))
        shot("change-match-error")
    }
}
