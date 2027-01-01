import XCTest

@MainActor
final class HomeTests: GamestackUITestCase {
    func testAGameOnSaleShowsItsPriceAndTakesATargetPrice() throws {
        func targetPrice() -> Int? {
            let detail = Backend.call("GET", "/games/1015").json as? [String: Any]
            return (detail?["card"] as? [String: Any])?["target_price_cents"] as? Int
        }
        launch(destination: "home")
        expect(element("on-sale-1015"), "Tunic is on the Wishlist and 75% off")
        XCTAssertTrue(element("on-sale-1015").label.contains("-75%"), element("on-sale-1015").label)
        XCTAssertFalse(element("on-sale-1014").exists, "Hades II has a price but no discount")
        element("on-sale-all").tap()
        expect(app.navigationBars["Wishlist"].firstMatch)
        expect(tile(1015), "Tunic is on sale")
        XCTAssertFalse(tile(1014).exists, "Only games on sale are listed")
        (isPad ? app.windows.firstMatch : app.tabBars.firstMatch).buttons["Home"].firstMatch.tap()
        element("on-sale-1015").tap()
        expect(app.navigationBars["Tunic"].firstMatch)
        XCTAssertTrue(expect(element("steam-price")).label.hasPrefix("$7.49, was $29.99, ends "), element("steam-price").label)
        element("target-price").tap()
        element("target-price").typeText("5")
        app.toolbars.buttons["Done"].firstMatch.tap()
        waitUntil { targetPrice() == 500 }
        app.navigationBars.buttons.firstMatch.tap()
        expect(app.navigationBars["Home"].firstMatch)
        waitUntil(10, "The price is above the target") { !self.element("on-sale-1015").exists }
    }

    func testHomeSectionsHideAndTabs() throws {
        let hades = try XCTUnwrap(Backend.card(1001))
        let sekiro = try XCTUnwrap(Backend.card(1016))
        let playing = try XCTUnwrap(Backend.column("Playing"))
        Backend.call("PATCH", "/cards/\(sekiro.id)/move", body: ["target_column_id": playing.id])
        launch(destination: "home")
        expect(app.navigationBars["Home"].firstMatch)
        expect(tile(1001), "Hades was played yesterday")
        expect(tile(1001)).press(forDuration: 1.2)
        expect(visibleButton("Hide")).tap()
        waitUntil { Backend.hiddenIds().contains(hades.id) }
        waitUntil { !self.tile(1001).exists }
        expect(app.staticTexts["Hid Hades"])
        if !isPad { XCTAssertLessThanOrEqual(element("toast").frame.maxY, app.tabBars.firstMatch.frame.minY, "The toast covers the tabs") }
        element("toast-undo").tap()
        waitUntil { !Backend.hiddenIds().contains(hades.id) }
        waitUntil { self.tile(1001).exists }
        expect(element("out-now-1015"), "Tunic is on the Wishlist and came out 6 days ago")
        XCTAssertFalse(element("out-now-1014").exists, "Hades II comes out in 9 days")
        XCTAssertFalse(element("out-now-1013").exists, "Outer Wilds has only a quarter")
        element("out-now-1015").tap()
        expect(app.navigationBars["Tunic"].firstMatch)
        app.navigationBars.buttons.firstMatch.tap()
        expect(app.navigationBars["Home"].firstMatch)

        XCTAssertFalse(tile(1013).exists, "A Wishlist game is not played")
        XCTAssertTrue(element("home-summary").label.contains("endless"), element("home-summary").label)
        if element("show-all-playing").exists { element("show-all-playing").tap() }
        reveal(tile(1016))
        expect(tile(1016), "A game in Playing is pinned even when not played lately")
        XCTAssertTrue(tile(1016).label.contains("pinned"), tile(1016).label)
        let endless = expect(app.staticTexts["Endless"].firstMatch, "Baldur's Gate 3 has an endless target")
        reveal(tile(1012))
        XCTAssertTrue(tile(1012).exists)
        XCTAssertTrue(endless.exists)

        let tabs = isPad ? app.windows.firstMatch : app.tabBars.firstMatch
        for label in ["Home", "Library", "Upcoming", "Play together", "Settings"] { XCTAssertTrue(tabs.buttons[label].exists, "No \(label) tab") }
        tabs.buttons["Library"].firstMatch.tap()
        expect(app.navigationBars["All games"].firstMatch)
        tabs.buttons["Play together"].firstMatch.tap()
        expect(app.navigationBars["Play together"].firstMatch)
        tabs.buttons["Home"].firstMatch.tap()
        expect(app.navigationBars["Home"].firstMatch)
        XCTAssertFalse(tabs.buttons["More"].exists, "Every tab has its own place in the tab bar")
        tabs.buttons["Settings"].firstMatch.tap()
        app.buttons["settings-stats"].firstMatch.tap()
        expect(app.navigationBars["Stats"].firstMatch)
        app.buttons["stats-achievements-link"].firstMatch.tap()
        expect(app.navigationBars["Achievements"].firstMatch)
        app.navigationBars.buttons.firstMatch.tap()
        app.buttons["stats-progress-link"].firstMatch.tap()
        expect(app.navigationBars["Progress"].firstMatch)
        tabs.buttons["Home"].firstMatch.tap()
        tabs.buttons["Settings"].firstMatch.tap()
        app.staticTexts["Stores & Sync"].firstMatch.tap()
        expect(app.switches["wishlist-toggle"], "The Sync screen should open")
        tabs.buttons["Home"].firstMatch.tap()
        tabs.buttons["Settings"].firstMatch.tap()
        expect(app.navigationBars["Settings"].firstMatch, "Settings reopens at its list, not on the old Sync page")
    }

    func testAWidgetLinkOpensTheGameEvenWhenTheLastTabWasNotHome() {
        launch(destination: "stats", openGame: 1001)
        expect(app.navigationBars["Hades"].firstMatch)
    }

    func testUpNextIsPinnedFromTheGameAndReorderedFromHome() throws {
        func queue() -> [Int] {
            let cards = (Backend.call("GET", "/up-next").json as? [String: Any])?["cards"] as? [[String: Any]] ?? []
            return cards.compactMap { $0["igdb_id"] as? Int }
        }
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
}
