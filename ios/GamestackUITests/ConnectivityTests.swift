import XCTest

@MainActor
final class ConnectivityTests: GamestackUITestCase {
    func testOfflineBannerShowsTheCachedBoard() {
        launch()
        expect(tile(1013), "The first launch must load the board (and save the copy)")
        app.terminate()
        // Let the on-disk copy finish writing.
        sleep(1)
        launch(offline: true)
        expect(tile(1013), "The saved board should open at once while offline")
        let banner = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Offline'")).firstMatch
        expect(banner, "The offline banner is missing")
        shot("offline-banner")
        XCTAssertFalse(app.staticTexts["Can't reach the server"].exists)
    }

    func testUnreachableServerWithoutCopyShowsErrorState() {
        launch(server: "http://127.0.0.1:9")
        expect(app.staticTexts["Can't reach the server"], timeout: 30)
        XCTAssertTrue(app.buttons["Try again"].exists)
        shot("unreachable")
    }

    func testAddGameSearchErrorRendersWithoutIGDB() {
        launch()
        expect(tile(1013))
        app.buttons["Add game"].tap()
        let search = expect(app.searchFields.firstMatch)
        search.tap()
        search.typeText("Hades\n")
        // The seeded backend has no IGDB credentials: the sheet must show an error, not hang or crash.
        expect(element("add-game-error"), timeout: 15, "No error shown for a failed IGDB search")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "IGDB")).firstMatch.exists)
        shot("add-game-error")
        (app.buttons["Done"].exists ? app.buttons["Done"] : app.buttons["Close"]).tap()
        expect(tile(1013))
    }
}
