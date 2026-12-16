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
        XCTAssertFalse(app.staticTexts["Can't reach the server"].exists)
    }

    func testUnreachableServerWithoutCopyShowsErrorState() {
        launch(server: "http://127.0.0.1:9")
        expect(app.staticTexts["Can't reach the server"], timeout: 30)
        XCTAssertTrue(app.buttons["Try again"].exists)
    }
}
