import XCTest

final class NotificationTests: GamestackUITestCase {
    func testReleaseRemindersStartOff() {
        launch(destination: "settings")
        let row = element("settings-notifications")
        reveal(row, onScreen: true)
        expect(row).tap()
        let toggle = app.switches["release-reminders"]
        expect(toggle)
        XCTAssertEqual(toggle.value as? String, "0")
        shot("notifications")
    }
}
