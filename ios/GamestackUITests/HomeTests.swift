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

    func testAWidgetLinkOpensTheGameEvenWhenTheLastTabWasNotHome() {
        launch(destination: "stats", openGame: 1001)
        expect(app.navigationBars["Hades"].firstMatch)
    }

    func testOutNowListsRecentlyReleasedWishlistGamesAndOpensOne() {
        launch(destination: "home")
        expect(element("out-now-1015"), "Tunic is on the Wishlist and came out 6 days ago")
        XCTAssertFalse(element("out-now-1014").exists, "Hades II comes out in 9 days")
        XCTAssertFalse(element("out-now-1013").exists, "Outer Wilds has only a quarter")
        element("out-now-1015").tap()
        expect(app.navigationBars["Tunic"].firstMatch)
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

    func testUpNextIsPinnedFromTheGameAndReorderedFromHome() throws {
        func queue() -> [Int] {
            let cards = (Backend.call("GET", "/up-next").json as? [String: Any])?["cards"] as? [[String: Any]] ?? []
            return cards.compactMap { $0["igdb_id"] as? Int }
        }
        addTeardownBlock { _ = Backend.call("PUT", "/up-next", body: ["card_ids": [Int]()]) }
        let celeste = try XCTUnwrap(Backend.card(1002))
        Backend.call("PUT", "/up-next", body: ["card_ids": [celeste.id]])
        launch(game: 1005)
        expect(element("toggle-up-next")).tap()
        waitUntil { queue() == [1002, 1005] }
        app.terminate()
        launch(destination: "home")
        expect(element("up-next-1002"))
        expect(element("up-next-1005"))
        element("up-next-menu-1005").tap()
        expect(visibleButton("Move up")).tap()
        waitUntil { queue() == [1005, 1002] }
        element("up-next-menu-1005").tap()
        expect(visibleButton("Remove from Up Next")).tap()
        waitUntil { queue() == [1002] }
        waitUntil { !self.element("up-next-1005").exists }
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
        for label in ["Home", "Library", "Upcoming", "Stats", "Settings"] { XCTAssertTrue(tabs.buttons[label].exists, "No \(label) tab") }
        tabs.buttons["Library"].firstMatch.tap()
        expect(app.navigationBars["All games"].firstMatch)
        tabs.buttons["Stats"].firstMatch.tap()
        expect(app.navigationBars["Stats"].firstMatch)
        tabs.buttons["Home"].firstMatch.tap()
        expect(app.navigationBars["Now playing"].firstMatch)
        XCTAssertFalse(tabs.buttons["More"].exists, "Every tab has its own place in the tab bar")
        tabs.buttons["Stats"].firstMatch.tap()
        app.buttons["stats-achievements-link"].firstMatch.tap()
        expect(app.navigationBars["Achievements"].firstMatch)
        app.navigationBars.buttons.firstMatch.tap()
        app.buttons["stats-progress-link"].firstMatch.tap()
        expect(app.navigationBars["Progress"].firstMatch)
        tabs.buttons["Settings"].firstMatch.tap()
        app.staticTexts["Stores & Sync"].firstMatch.tap()
        expect(app.switches["wishlist-toggle"], "The Sync screen should open")
        tabs.buttons["Home"].firstMatch.tap()
        tabs.buttons["Settings"].firstMatch.tap()
        expect(app.navigationBars["Settings"].firstMatch, "Settings reopens at its list, not on the old Sync page")
    }
}
