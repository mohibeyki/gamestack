import XCTest

@MainActor
final class LibraryTests: GamestackUITestCase {
    func testBrowseStatusesStoreBadgesDragToReorderAndSearch() {
        launch()
        expect(tile(1013), "The first Wishlist game should be on the board")
        XCTAssertTrue(app.navigationBars["All games"].exists)
        showSidebar()
        XCTAssertTrue(element("sidebar-status-Playlist").label.contains("6"), "Playlist row reads \(element("sidebar-status-Playlist").label)")
        element("sidebar-status-Completed").tap()
        expect(app.navigationBars["Completed"].firstMatch)
        expect(tile(1002), "Celeste is on Steam and GOG")
        XCTAssertTrue(tile(1002).label.contains("on Steam, GOG"), "Celeste reads \(tile(1002).label)")
        expect(tile(1008), "Bloodborne is on PlayStation only")
        XCTAssertFalse(tile(1008).label.contains(" on "), "Bloodborne reads \(tile(1008).label)")
        openStatus("Playlist")
        expect(tile(1001))
        XCTAssertFalse(tile(1002).exists, "Celeste is Completed, not Playlist")
        // Drag a cover onto another cover of the same status: the dragged one goes in front (before_card_id).
        let before = Backend.column("Playlist")!.cards.map(\.igdbId)
        XCTAssertGreaterThanOrEqual(before.count, 3)
        // Grab the last card and drop it on its neighbour, so both are on screen without scrolling.
        let last = before[before.count - 1], neighbour = before[before.count - 2]
        expect(tile(neighbour)); expect(tile(last))
        reveal(tile(last), onScreen: true)
        dragCover(tile(last), onto: tile(neighbour))
        var expected = Array(before.dropLast())
        expected.insert(last, at: expected.count - 1)
        waitUntil(15, "Order on the server is \(Backend.column("Playlist")!.cards.map(\.igdbId)), expected \(expected)") {
            Backend.column("Playlist")!.cards.map(\.igdbId) == expected
        }

        let search = app.searchFields.firstMatch
        expect(search).tap()
        search.typeText("nier")
        expect(tile(1023))
        waitUntil { !self.tile(1001).exists }
        search.buttons["Clear text"].tap()
        expect(tile(1001))
    }
}
