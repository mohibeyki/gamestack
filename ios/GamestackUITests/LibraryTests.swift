import XCTest

@MainActor
final class LibraryTests: GamestackUITestCase {
    func testBoardLoadsWithCovers() {
        launch()
        expect(tile(1013), "The first Wishlist game should be on the board")
        XCTAssertTrue(app.navigationBars["All games"].exists)
        showSidebar()
        // Sidebar counts: seeded Playlist has 5 games.
        XCTAssertTrue(element("sidebar-status-Playlist").label.contains("6"), "Playlist row reads \(element("sidebar-status-Playlist").label)")
    }

    func testStatusNavigationAndSearch() {
        launch()
        openStatus("Playlist")
        expect(tile(1001))
        XCTAssertFalse(tile(1002).exists, "Celeste is Completed, not Playlist")
        let search = app.searchFields.firstMatch
        expect(search).tap()
        search.typeText("nier")
        expect(tile(1023))
        waitUntil { !self.tile(1001).exists }
        search.buttons["Clear text"].tap()
        expect(tile(1001))
    }

    func testMoveThroughContextMenu() {
        // Without the drag gesture: a long press that starts a drag lift as well keeps XCUITest waiting for the app to settle.
        launch(noDrag: true)
        openStatus("Wishlist")
        expect(tile(1013)).press(forDuration: 1.0)
        expect(visibleButton("Move to")).tap()
        expect(visibleButton("Owned")).tap()
        waitUntil { Backend.status(of: 1013) == "Owned" }
        waitUntil { !self.tile(1013).exists }
    }

    func testEmptyStatusShowsEmptyState() {
        launch()
        openStatus("Not gonna bother")
        // Move the one game out through the backend and reload with the refresh button.
        let owned = Backend.column("Owned")!
        let card = Backend.column("Not gonna bother")!.cards[0]
        Backend.call("PATCH", "/cards/\(card.id)/move", body: ["target_column_id": owned.id])
        app.buttons["Refresh"].tap()
        expect(app.staticTexts["Nothing in Not gonna bother"])
        shot("empty-status")
    }

    /// Drag a cover onto another cover of the same status: the dragged one goes in front (before_card_id).
    func testDragToReorderWithinStatus() {
        launch()
        openStatus("Playlist")
        let before = Backend.column("Playlist")!.cards.map(\.igdbId)
        XCTAssertGreaterThanOrEqual(before.count, 3)
        // Grab the last card and drop it on its neighbour, so both are on screen without scrolling.
        let last = before[before.count - 1], neighbour = before[before.count - 2]
        expect(tile(neighbour)); expect(tile(last))
        reveal(tile(last))
        dragCover(tile(last), onto: tile(neighbour))
        var expected = Array(before.dropLast())
        expected.insert(last, at: expected.count - 1)
        waitUntil(15, "Order on the server is \(Backend.column("Playlist")!.cards.map(\.igdbId)), expected \(expected)") {
            Backend.column("Playlist")!.cards.map(\.igdbId) == expected
        }
        shot("drag-after")
    }

    func testFilterAndSortMenus() {
        launch()
        openStatus("Owned")
        expect(tile(1005))
        app.buttons["Filter"].tap()
        expect(visibleButton("Unplayed")).tap()
        waitUntil { !self.tile(1005).exists }
        expect(tile(1010), "Hi-Fi Rush is unplayed")
        app.buttons["Filter"].tap()
        expect(visibleButton("Clear filters")).tap()
        expect(tile(1005))
        app.buttons["Sort"].tap()
        let title = app.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Title A–Z")).firstMatch
        expect(title, "The sort menu should list Title A–Z")
        title.tap()
        // Alphabetical: Control comes before Cyberpunk, on the same row.
        expect(tile(1022)); expect(tile(1011))
        XCTAssertLessThan(tile(1022).frame.minX, tile(1011).frame.minX)
        XCTAssertEqual(tile(1022).frame.minY, tile(1011).frame.minY, accuracy: 2)
    }
}
