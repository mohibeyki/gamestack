import XCTest

/// Home ("Now playing"), the tab navigation and hidden games.
@MainActor
final class HomeTests: GamestackUITestCase {
    func testHomeShowsRecentGamesAndTheEndlessSection() {
        launch(destination: "home")
        expect(app.navigationBars["Now playing"].firstMatch)
        expect(tile(1001), "Hades was played yesterday")
        XCTAssertFalse(tile(1016).exists, "Sekiro was last played 90 days ago")
        XCTAssertFalse(tile(1013).exists, "A Wishlist game is not played")
        let endless = expect(app.staticTexts["Endless"].firstMatch, "Baldur's Gate 3 has an endless target")
        reveal(tile(1012))
        XCTAssertTrue(tile(1012).exists)
        XCTAssertTrue(endless.exists)
        XCTAssertTrue(element("home-summary").label.contains("endless"), element("home-summary").label)
        shot("home")
    }

    func testAGameInPlayingIsPinnedEvenWhenNotPlayedLately() throws {
        let card = try XCTUnwrap(Backend.card(1016))
        let playing = try XCTUnwrap(Backend.column("Playing"))
        Backend.call("PATCH", "/cards/\(card.id)/move", body: ["target_column_id": playing.id])
        launch(destination: "home")
        reveal(tile(1016))
        expect(tile(1016))
        XCTAssertTrue(tile(1016).label.contains("pinned"), tile(1016).label)
    }

    func testHideFromHomeAndUndo() throws {
        let card = try XCTUnwrap(Backend.card(1001))
        launch(destination: "home")
        expect(tile(1001)).press(forDuration: 1.2)
        expect(visibleButton("Hide")).tap()
        waitUntil { Backend.hiddenIds().contains(card.id) }
        waitUntil { !self.tile(1001).exists }
        expect(app.staticTexts["Hid Hades"])
        element("toast-undo").tap()
        waitUntil { !Backend.hiddenIds().contains(card.id) }
        waitUntil { self.tile(1001).exists }
    }

    func testTabsFollowTheWeb() {
        launch(destination: "home")
        let tabs = isPad ? app.windows.firstMatch : app.tabBars.firstMatch
        expect(tabs)
        for label in ["Home", "Library", "Upcoming", "Stats"] { XCTAssertTrue(tabs.buttons[label].exists, "No \(label) tab") }
        tabs.buttons["Library"].firstMatch.tap()
        expect(app.navigationBars["All games"].firstMatch)
        tabs.buttons["Stats"].firstMatch.tap()
        expect(app.navigationBars["Stats"].firstMatch)
        tabs.buttons["Home"].firstMatch.tap()
        expect(app.navigationBars["Now playing"].firstMatch)
        if !isPad { // the rest of the tabs are under More
            tabs.buttons["More"].firstMatch.tap()
            for label in ["Achievements", "Progress", "Settings"] { expect(app.staticTexts[label].firstMatch, "No \(label) under More") }
            app.staticTexts["Settings"].firstMatch.tap()
            app.staticTexts["Stores & Sync"].firstMatch.tap()
            expect(app.switches["wishlist-toggle"], "The Sync screen should open")
        }
    }
}
