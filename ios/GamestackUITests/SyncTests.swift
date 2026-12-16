import XCTest

/// The Sync store cards, the PlayStation connection sheet and the Steam wishlist switch. The Account actions are in AccountTests.
@MainActor
final class SyncTests: GamestackUITestCase {
    /// A switch in a Form row spans the whole row; its knob sits a fixed distance from the trailing edge, whatever the row width.
    private func flip(_ toggle: XCUIElement) {
        toggle.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: toggle.frame.width - 40, dy: toggle.frame.height / 2)).tap()
    }

    private func importWishlist() -> Bool? {
        ((Backend.call("GET", "/integrations").json as? [String: Any])?["steam"] as? [String: Any])?["import_wishlist"] as? Bool
    }

    func testStoreCardsPlayStationSheetAndWishlistSwitch() throws {
        try XCTSkipIf(importWishlist() == nil, "The server does not report steam.import_wishlist")
        addTeardownBlock { Backend.call("PUT", "/integrations/steam/settings", body: ["import_wishlist": true]) }
        launch(destination: "sync")
        XCTAssertEqual(expect(element("store-state-steam")).label, "Connected")
        XCTAssertEqual(element("store-state-psn").label, "Not connected")
        XCTAssertFalse(expect(element("sync-steam")).isEnabled, "The seeded server has no IGDB keys, so syncing is off")

        let toggle = expect(app.switches["wishlist-toggle"])
        XCTAssertEqual(toggle.value as? String, "1")
        flip(toggle)
        waitUntil { self.importWishlist() == false }
        XCTAssertEqual(app.switches["wishlist-toggle"].value as? String, "0")
        flip(app.switches["wishlist-toggle"])
        waitUntil { self.importWishlist() == true }

        let connect = app.buttons["Connect PlayStation"]
        reveal(connect)
        connect.tap()
        expect(app.navigationBars["Connect PlayStation"])
        expect(app.staticTexts["PlayStation has no public sign-in for apps, so you hand Gamestack a one-time code from your own browser session."])
        element("connection-save").tap()
        expect(app.staticTexts["Paste your NPSSO code first."])
        app.buttons["Cancel"].tap()
        waitUntil { !self.app.navigationBars["Connect PlayStation"].exists }

        for store in ["gog", "nintendo", "xbox"] {
            reveal(element("store-card-\(store)"))
            expect(element("store-card-\(store)"), "No \(store) card")
        }
        XCTAssertEqual(element("store-state-xbox").label, "Not set up")
        let line = app.staticTexts["12 wishlisted on Steam, 7 added · 2 not matched to IGDB"]
        reveal(line) // the History section is below the stores and unmatched titles
        expect(line, timeout: 15)
    }
}
