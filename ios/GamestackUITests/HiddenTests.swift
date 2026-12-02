import XCTest

/// Hiding and unhiding games; the seeded library has Untitled Goose Game (1031) hidden.
@MainActor
final class HiddenTests: GamestackUITestCase {
    func testHiddenListAndUnhide() throws {
        let card = try XCTUnwrap(Backend.hiddenIds().first)
        launch()
        XCTAssertFalse(tile(1031).exists)
        showSidebar()
        XCTAssertTrue(element("sidebar-hidden").label.contains("1"), element("sidebar-hidden").label)
        element("sidebar-hidden").tap()
        expect(app.navigationBars["Hidden games"].firstMatch)
        expect(tile(1031)).press(forDuration: 1.2)
        expect(visibleButton("Unhide")).tap()
        waitUntil { !Backend.hiddenIds().contains(card) }
        expect(app.staticTexts["Unhid Untitled Goose Game"])
        expect(app.navigationBars["All games"].firstMatch, "With nothing hidden the Library goes back to All games")
        expect(tile(1031))
    }

    func testHideFromTheTileMenuAndFromTheDetail() throws {
        let card = try XCTUnwrap(Backend.card(1005))
        launch()
        expect(tile(1005)).press(forDuration: 1.2)
        expect(visibleButton("Hide")).tap()
        waitUntil { Backend.hiddenIds().contains(card.id) }
        waitUntil { !self.tile(1005).exists }
        showSidebar()
        element("sidebar-hidden").tap()
        expect(tile(1005)).tap()
        let note = expect(app.staticTexts["Hidden: left out of your lists, stats and Home."])
        XCTAssertTrue(note.exists)
        element("unhide-game").tap()
        waitUntil { !Backend.hiddenIds().contains(card.id) }
        let hide = expect(element("hide-game"))
        reveal(hide)
        hide.tap()
        waitUntil { Backend.hiddenIds().contains(card.id) }
        expect(element("unhide-game"))
    }

    func testBulkHide() throws {
        let ids = [1013, 1014].compactMap { Backend.card($0)?.id }
        XCTAssertEqual(ids.count, 2)
        launch()
        chooseFromMore("Select")
        expect(tile(1013)).tap()
        tile(1014).tap()
        element("selection-hide").tap()
        waitUntil { Set(ids).isSubset(of: Backend.hiddenIds()) }
        expect(app.staticTexts["Hid 2 games"])
    }
}
