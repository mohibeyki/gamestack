import XCTest

@MainActor
final class StatusesTests: GamestackUITestCase {
    private func openStatuses() {
        launch(destination: "settings")
        let row = expect(app.buttons["Statuses"].exists ? app.buttons["Statuses"] : app.staticTexts["Statuses"])
        row.tap()
        expect(app.navigationBars["Statuses"])
    }

    /// The list row of a status (its label reads "Name, count").
    private func row(_ name: String) -> XCUIElement {
        let row = element("status-row-\(name)")
        expect(row, "No row for \(name)")
        return row
    }

    func testCreateRenameAndDeleteStatus() {
        openStatuses()
        app.buttons["Add status"].tap()
        let field = expect(app.alerts.textFields.firstMatch)
        field.typeText("Backlog")
        app.alerts.buttons["Add"].tap()
        expect(app.staticTexts["Backlog"])
        waitUntil { Backend.column("Backlog") != nil }

        // Rename by swipe.
        row("Backlog").swipeLeft()
        expect(app.buttons["Rename"]).tap()
        let rename = expect(app.alerts.textFields.firstMatch)
        rename.tap()
        rename.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 12) + "Someday")
        app.alerts.buttons["Rename"].tap()
        expect(app.staticTexts["Someday"])
        waitUntil { Backend.column("Someday") != nil && Backend.column("Backlog") == nil }

        // Delete (it is empty).
        row("Someday").swipeLeft()
        expect(app.buttons["Delete"]).tap()
        sleep(1)
        shot("statuses-confirm-delete")
        expect(app.staticTexts["Delete Someday?"], "The delete confirmation did not appear")
        visibleButton("Delete").tap()
        waitUntil { Backend.column("Someday") == nil }
        waitUntil { !self.app.staticTexts["Someday"].exists }
    }

    func testStatusWithGamesCannotBeDeleted() {
        openStatuses()
        row("Wishlist").swipeLeft()
        expect(app.buttons["Delete"]).tap()
        expect(app.staticTexts["Delete Wishlist?"])
        visibleButton("Delete").tap()
        expect(app.alerts["Something went wrong"], "A non-empty status must say why it can't be deleted")
        app.alerts.buttons["OK"].tap()
        XCTAssertNotNil(Backend.column("Wishlist"))
    }

    func testReorderStatuses() {
        openStatuses()
        app.buttons["Edit"].tap()
        let handle = expect(app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Reorder Playlist")).firstMatch)
        let target = app.staticTexts["Wishlist"]
        handle.press(forDuration: 0.6, thenDragTo: target, withVelocity: .slow, thenHoldForDuration: 0.5)
        waitUntil(10, "Statuses on the server: \(Backend.board().map(\.name))") {
            Backend.board().map(\.name).first == "Playlist"
        }
        app.buttons["Done"].tap()
    }
}
