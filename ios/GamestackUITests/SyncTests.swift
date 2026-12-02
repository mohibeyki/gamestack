import XCTest

/// The Sync store cards, the connection sheets and the Account screen. The Account actions are in AccountTests.
@MainActor
final class SyncTests: GamestackUITestCase {
    func testEveryStoreHasACard() {
        launch(destination: "sync")
        XCTAssertEqual(expect(element("store-state-steam")).label, "Connected")
        XCTAssertEqual(element("store-state-psn").label, "Not connected")
        expect(element("sync-steam"))
        expect(element("wishlist-toggle"))
        expect(app.buttons["Connect PlayStation"])
        shot("sync-cards")
        for store in ["gog", "nintendo", "xbox"] {
            reveal(element("store-card-\(store)"))
            expect(element("store-card-\(store)"), "No \(store) card")
        }
        XCTAssertEqual(element("store-state-xbox").label, "Not set up")
    }

    func testPlayStationSheetChecksTheCodeAndCancels() {
        launch(destination: "sync")
        let connect = app.buttons["Connect PlayStation"]
        reveal(connect)
        connect.tap()
        expect(app.navigationBars["Connect PlayStation"])
        expect(app.staticTexts["PlayStation has no public sign-in for apps, so you hand Gamestack a one-time code from your own browser session."])
        element("connection-save").tap()
        expect(app.staticTexts["Paste your NPSSO code first."])
        shot("connect-playstation")
        app.buttons["Cancel"].tap()
        waitUntil { !self.app.navigationBars["Connect PlayStation"].exists }
    }

    func testNintendoSheetExplainsTheLink() {
        launch(destination: "sync")
        let connect = app.buttons["Connect Nintendo"]
        reveal(connect)
        connect.tap()
        expect(app.navigationBars["Connect Nintendo"])
        expect(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Select this account'")).firstMatch)
        app.buttons["Cancel"].tap()
    }

    func testSyncNowWaitsForIGDBSetup() {
        launch(destination: "sync")
        XCTAssertFalse(expect(element("sync-steam")).isEnabled, "The seeded server has no IGDB keys, so syncing is off")
    }

    func testAccountWithoutSignIn() throws {
        try XCTSkipIf(Backend.sessionToken != nil, "This server has accounts; see AccountTests.")
        launch(destination: "account")
        expect(app.staticTexts["No sign-in on this server"])
    }
}
