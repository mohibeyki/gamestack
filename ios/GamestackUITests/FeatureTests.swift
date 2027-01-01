import XCTest

@MainActor
final class FeatureTests: GamestackUITestCase {
    private func position(_ igdbId: Int) -> (row: Int, column: Int) {
        let frame = tile(igdbId).frame
        return (Int((frame.minY / 20).rounded()), Int(frame.minX.rounded()))
    }

    private func isBefore(_ a: Int, _ b: Int) -> Bool {
        let (p, q) = (position(a), position(b))
        return p.row != q.row ? p.row < q.row : p.column < q.column
    }

    func testShortFilterAndSort() {
        launch()
        expect(tile(1013))
        app.buttons["Filter"].tap()
        expect(visibleButton("Short (< 10 h)")).tap()
        expect(tile(1028))
        expect(tile(1002))
        waitUntil { !self.tile(1001).exists }
        XCTAssertFalse(tile(1020).exists, "10 h is not short")
        XCTAssertFalse(tile(1014).exists, "Hades II has no time to beat yet")
        app.buttons["Filter"].tap()
        expect(visibleButton("Clear filters")).tap()

        app.buttons["Sort"].tap()
        let sort = app.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Shortest to beat")).firstMatch
        expect(sort).tap()
        expect(tile(1028))
        expect(tile(1002))
        expect(tile(1009))
        XCTAssertTrue(isBefore(1028, 1002), "5 h comes before 8 h")
        XCTAssertTrue(isBefore(1002, 1009), "equal times are ordered by title (Celeste before Portal 2)")
    }

    func testWhatToPlayNextNotNowAndUndo() {
        launch()
        expect(tile(1013))
        openPlayNext()
        expect(app.navigationBars["What to play next"])
        let first = expect(app.descendants(matching: .any).matching(NSPredicate(format: "identifier MATCHES %@", "suggestion-[0-9]+")).firstMatch)
        let id = first.identifier
        app.buttons.matching(identifier: "suggestion-not-now").firstMatch.tap()
        waitUntil(10, "Not now should set the game aside") { !self.element(id).exists }
        app.buttons["toast-undo"].tap()
        expect(element(id), "Undo should bring the game back")
    }

    func testSelectionBulkMoveUndoHideAndRemove() throws {
        try XCTSkipUnless(Backend.supportsRemoval, "The server at \(Backend.baseURL) cannot remove games from the library (no DELETE /cards/{id})")
        let spare = 9002
        if let card = Backend.card(spare) { Backend.call("DELETE", "/cards/\(card.id)") }
        XCTAssertTrue(Backend.addGame(spare))
        let hideIds = [1013, 1014].compactMap { Backend.card($0)?.id }
        XCTAssertEqual(hideIds.count, 2)
        launch()
        expect(tile(1013))
        let wishlistBefore = Backend.igdbIds(in: "Wishlist")
        XCTAssertTrue(wishlistBefore.contains(1014) && wishlistBefore.contains(1015))

        chooseFromMore("Select")
        tile(1013).tap()
        tile(1015).tap()
        XCTAssertEqual(expect(element("selection-count")).label, "2 selected")
        element("selection-move").tap()
        expect(visibleButton("Owned")).tap()
        waitUntil { Backend.status(of: 1013) == "Owned" && Backend.status(of: 1015) == "Owned" }
        XCTAssertEqual(Backend.status(of: 1014), "Wishlist")
        let owned = Backend.igdbIds(in: "Owned")
        XCTAssertEqual(Array(owned.suffix(2)), [1013, 1015], "Cards are appended in the order shown")
        expect(app.staticTexts["Moved 2 games to Owned"])
        XCTAssertFalse(element("selection-count").exists, "Select mode ends after the move")

        app.buttons["toast-undo"].tap()
        waitUntil(15, "Wishlist is \(Backend.igdbIds(in: "Wishlist")), expected \(wishlistBefore)") {
            Backend.igdbIds(in: "Wishlist") == wishlistBefore
        }
        XCTAssertEqual(Backend.igdbIds(in: "Owned"), Array(owned.dropLast(2)))

        chooseFromMore("Select")
        expect(tile(1013)).tap()
        tile(1014).tap()
        element("selection-hide").tap()
        waitUntil { Set(hideIds).isSubset(of: Backend.hiddenIds()) }
        expect(app.staticTexts["Hid 2 games"])

        expect(tile(spare))
        chooseFromMore("Select")
        tile(spare).tap()
        element("selection-remove").tap()
        expect(visibleButton("Remove from library")).tap()
        waitUntil { Backend.card(spare) == nil }
        waitUntil { !self.tile(spare).exists }
        expect(app.staticTexts["Removed 1 game from your library"])
        app.buttons["toast-undo"].tap()
        waitUntil(15, "The game should be back in Wishlist") { Backend.status(of: spare) == "Wishlist" }
        waitUntil { self.tile(spare).exists }
    }
}
