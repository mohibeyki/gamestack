import XCTest

/// Hiding and unhiding games; the seeded library has Untitled Goose Game (1031) hidden.
@MainActor
final class HiddenTests: GamestackUITestCase {
    func testHiddenListUnhideAndHideFromTileAndDetail() throws {
        let goose = try XCTUnwrap(Backend.hiddenIds().first)
        let stardew = try XCTUnwrap(Backend.card(1005))
        launch()
        XCTAssertFalse(tile(1031).exists)
        expect(tile(1005)).press(forDuration: 1.2)
        expect(visibleButton("Hide")).tap()
        waitUntil { Backend.hiddenIds().contains(stardew.id) }
        waitUntil { !self.tile(1005).exists }
        showSidebar()
        XCTAssertTrue(element("sidebar-hidden").label.contains("2"), element("sidebar-hidden").label)
        element("sidebar-hidden").tap()
        expect(app.navigationBars["Hidden games"].firstMatch)
        expect(tile(1005)).tap()
        expect(app.staticTexts["Hidden: left out of your lists, stats and Home."])
        element("unhide-game").tap()
        waitUntil { !Backend.hiddenIds().contains(stardew.id) }
        let hide = expect(element("hide-game"))
        reveal(hide)
        hide.tap()
        waitUntil { Backend.hiddenIds().contains(stardew.id) }
        expect(element("unhide-game"))
        app.navigationBars.buttons.firstMatch.tap()

        expect(tile(1005)).press(forDuration: 1.2)
        expect(visibleButton("Unhide")).tap()
        waitUntil { !Backend.hiddenIds().contains(stardew.id) }
        expect(tile(1031)).press(forDuration: 1.2)
        expect(visibleButton("Unhide")).tap()
        waitUntil { !Backend.hiddenIds().contains(goose) }
        expect(app.staticTexts["Unhid Untitled Goose Game"])
        expect(app.navigationBars["All games"].firstMatch, "With nothing hidden the Library goes back to All games")
        reveal(tile(1031))
        expect(tile(1031))
    }
}
