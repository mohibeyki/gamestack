import XCTest

@MainActor
final class LibraryTests: GamestackUITestCase {
    func testBoardLoadsWithCovers() {
        launch()
        expect(tile(1013), "The first Wishlist game should be on the board")
        XCTAssertTrue(app.navigationBars["All games"].exists)
        showSidebar()
        // Sidebar counts: seeded Playlist has 6 games.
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
}
