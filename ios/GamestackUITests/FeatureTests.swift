import XCTest

/// Pick for me, time to beat, Upcoming, Year in review, multi-select with undo, removal, the activity panels and the
/// Steam wishlist switch. The seeded data comes from ios/Tools/uitest_backend.py.
@MainActor
final class FeatureTests: GamestackUITestCase {
    private let playlistNames = ["Hades", "Hollow Knight", "Elden Ring", "Baldur's Gate 3", "Nier: Automata", "Persona 5 Royal"]

    /// Where a tile sits in reading order (rows first), for "A comes before B".
    private func position(_ igdbId: Int) -> (row: Int, column: Int) {
        let frame = tile(igdbId).frame
        return (Int((frame.minY / 20).rounded()), Int(frame.minX.rounded()))
    }

    private func isBefore(_ a: Int, _ b: Int) -> Bool {
        let (p, q) = (position(a), position(b))
        return p.row != q.row ? p.row < q.row : p.column < q.column
    }

    // MARK: Pick for me and time to beat

    func testPickForMe() {
        launch()
        expect(tile(1013))
        chooseFromMore("Pick for me")
        let title = expect(element("pick-title"))
        expect(app.staticTexts["FROM YOUR PLAYLIST"])
        let first = title.label
        XCTAssertTrue(playlistNames.contains(first), "\(first) is not an unfinished Playlist game")
        shot("pick-for-me")

        element("pick-another").tap()
        waitUntil(5, "Another should show a different game") { self.element("pick-title").label != first }

        // The seeded Playlist has no game under 10 hours.
        app.switches["pick-short"].tap()
        expect(element("pick-empty"))
        XCTAssertFalse(element("pick-open").isEnabled)
        app.switches["pick-short"].tap()
        let again = expect(element("pick-title")).label

        element("pick-open").tap()
        expect(app.navigationBars[again].firstMatch, "Open game should show \(again)")
        XCTAssertFalse(element("pick-title").exists, "The sheet should be gone")
    }

    func testShortFilterAndShortestToBeatSort() {
        launch()
        expect(tile(1013))
        app.buttons["Filter"].tap()
        expect(visibleButton("Short (< 10 h)")).tap()
        // Neon White (5 h), Celeste and Portal 2 (8 h) are under 10 hours; Hades is 22 h and Return of the Obra Dinn exactly 10.
        expect(tile(1028))
        expect(tile(1002))
        waitUntil { !self.tile(1001).exists }
        XCTAssertFalse(tile(1020).exists, "10 h is not short")
        XCTAssertFalse(tile(1014).exists, "Hades II has no time to beat yet")
        shot("filter-short")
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

    // MARK: Upcoming

    func testUpcomingGroupsLibraryBadgeAndOpensAGame() {
        launch(destination: "upcoming")
        expect(app.navigationBars["Upcoming"])
        let released = expect(element("upcoming-1015"))
        XCTAssertTrue(released.label.contains("In library · Wishlist"), released.label)
        expect(app.staticTexts["Out now"].firstMatch)
        XCTAssertTrue(expect(element("upcoming-1028")).label.contains("In library"), "a library game IGDB does not list")
        XCTAssertFalse(element("upcoming-7004").exists, "Switch is not one of the connected stores' platforms")
        shot("upcoming")
        released.tap()
        expect(app.navigationBars["Tunic"].firstMatch)
    }

    func testUpcomingLaterGroupsEndWithNextYearAndTba() {
        launch(destination: "upcoming")
        reveal(element("upcoming-7003"))
        XCTAssertTrue(expect(element("upcoming-7002")).label.contains(String(Calendar.current.component(.year, from: .now) + 1)))
        XCTAssertTrue(expect(element("upcoming-7003")).label.contains("TBA"))
        expect(app.staticTexts["Next year and later"].firstMatch)
        expect(app.staticTexts["TBA"].firstMatch)
    }

    func testUpcomingPlatformsMenuChangesTheList() {
        launch(destination: "upcoming")
        expect(element("upcoming-1014"))
        element("upcoming-platforms").tap()
        expect(app.buttons["Switch"].firstMatch).tap()
        expect(element("upcoming-7004"))
        element("upcoming-platforms").tap()
        expect(app.buttons["Reset"].firstMatch).tap()
        waitUntil { !self.element("upcoming-7004").exists }
    }

    func testUpcomingAddToWishlistMarksTheGameInLibrary() {
        launch(destination: "upcoming")
        expect(element("upcoming-add-7001")).tap()
        waitUntil { self.element("upcoming-7001").label.contains("In library · Wishlist") }
        waitUntil { !self.element("upcoming-add-7001").exists }
        XCTAssertEqual(Backend.status(of: 7001), "Wishlist")
    }

    // MARK: Stats and year in review

    func testStatsAndYearInReview() throws {
        launch(destination: "stats")
        expect(app.staticTexts["Games"].firstMatch, timeout: 15)
        let stats = try XCTUnwrap(Backend.call("GET", "/stats").json as? [String: Any])
        let hours = try XCTUnwrap((stats["backlog"] as? [String: Any])?["hours"] as? Double)
        let backlog = app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH 'Backlog hours'")).firstMatch
        reveal(backlog)
        XCTAssertTrue(backlog.label.contains("\(Int(hours.rounded())) h"), backlog.label)
        let recent = app.staticTexts["Recent activity"].firstMatch
        reveal(recent)
        expect(recent)
        expect(app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH 'Last 7 days'")).firstMatch)
        shot("stats-activity")

        let link = element("year-in-review-link")
        reveal(link)
        link.tap()
        let year = Calendar.current.component(.year, from: .now)
        XCTAssertEqual(expect(element("review-year")).label, String(year))

        app.buttons["review-year-picker"].tap()
        expect(visibleButton("2025")).tap()
        waitUntil { self.element("review-year").label == "2025" }
        expect(app.staticTexts["Finished in 2025"])
        // The big number matches the server.
        let review = try XCTUnwrap(Backend.call("GET", "/review/2025").json as? [String: Any])
        let finished = try XCTUnwrap((review["finished"] as? [String: Any])?["count"] as? Int)
        expect(app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH %@", "Finished, \(finished),")).firstMatch)
        expect(app.staticTexts["Month by month"])
        shot("year-in-review-2025")

        app.buttons["review-year-picker"].tap()
        expect(visibleButton(String(year))).tap()
        waitUntil { self.element("review-year").label == String(year) }
    }

    // MARK: Sync: Steam wishlist

    /// A switch in a Form row spans the whole row; its knob sits a fixed distance from the trailing edge, whatever the row width.
    private func flip(_ toggle: XCUIElement) {
        toggle.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: toggle.frame.width - 40, dy: toggle.frame.height / 2)).tap()
    }

    func testSyncShowsWishlistResultAndSwitch() throws {
        func importWishlist() -> Bool? {
            ((Backend.call("GET", "/integrations").json as? [String: Any])?["steam"] as? [String: Any])?["import_wishlist"] as? Bool
        }
        try XCTSkipIf(importWishlist() == nil, "The server does not report steam.import_wishlist")
        addTeardownBlock { Backend.call("PUT", "/integrations/steam/settings", body: ["import_wishlist": true]) }
        launch(destination: "sync")
        let toggle = app.switches["wishlist-toggle"]
        expect(toggle)
        XCTAssertEqual(toggle.value as? String, "1")
        shot("sync-wishlist")
        flip(toggle)
        waitUntil { importWishlist() == false }
        XCTAssertEqual(app.switches["wishlist-toggle"].value as? String, "0")
        flip(app.switches["wishlist-toggle"])
        waitUntil { importWishlist() == true }
        let line = app.staticTexts["12 wishlisted on Steam, 7 added · 2 not matched to IGDB"]
        reveal(line) // the History section is below the stores and unmatched titles
        expect(line, timeout: 15)
    }

    // MARK: Select, bulk move, undo, remove

    func testSelectBulkMoveAndUndo() {
        launch()
        expect(tile(1013))
        let wishlistBefore = Backend.column("Wishlist")!.cards.map(\.igdbId)
        XCTAssertTrue(wishlistBefore.contains(1014) && wishlistBefore.contains(1015))

        chooseFromMore("Select")
        tile(1013).tap()
        tile(1015).tap()
        XCTAssertEqual(expect(element("selection-count")).label, "2 selected")
        shot("selection")
        element("selection-move").tap()
        expect(visibleButton("Owned")).tap()
        waitUntil { Backend.status(of: 1013) == "Owned" && Backend.status(of: 1015) == "Owned" }
        XCTAssertEqual(Backend.status(of: 1014), "Wishlist")
        let owned = Backend.column("Owned")!.cards.map(\.igdbId)
        XCTAssertEqual(Array(owned.suffix(2)), [1013, 1015], "Cards are appended in the order shown")
        expect(app.staticTexts["Moved 2 games to Owned"])
        XCTAssertFalse(element("selection-count").exists, "Select mode ends after the move")
        shot("bulk-move-toast")

        app.buttons["toast-undo"].tap()
        waitUntil(15, "Wishlist is \(Backend.column("Wishlist")!.cards.map(\.igdbId)), expected \(wishlistBefore)") {
            Backend.column("Wishlist")!.cards.map(\.igdbId) == wishlistBefore
        }
        XCTAssertEqual(Backend.column("Owned")!.cards.map(\.igdbId), Array(owned.dropLast(2)))
    }

    func testRemoveSelectedFromLibrary() throws {
        try XCTSkipUnless(Backend.supportsRemoval, "The server at \(Backend.baseURL) cannot remove games from the library (no DELETE /cards/{id})")
        let id = 9002
        if let card = Backend.card(id) { Backend.call("DELETE", "/cards/\(card.id)") }
        XCTAssertTrue(Backend.addGame(id))
        launch()
        expect(tile(id))
        chooseFromMore("Select")
        tile(id).tap()
        element("selection-remove").tap()
        shot("remove-confirm")
        expect(visibleButton("Remove from library")).tap()
        waitUntil { Backend.card(id) == nil }
        waitUntil { !self.tile(id).exists }
        expect(app.staticTexts["Removed 1 game from your library"])

        app.buttons["toast-undo"].tap()
        waitUntil(15, "The game should be back in Wishlist") { Backend.status(of: id) == "Wishlist" }
        waitUntil { self.tile(id).exists }
    }

    func testRemoveFromGameDetail() throws {
        try XCTSkipUnless(Backend.supportsRemoval, "The server at \(Backend.baseURL) cannot remove games from the library (no DELETE /cards/{id})")
        let id = 9001
        if let card = Backend.card(id) { Backend.call("DELETE", "/cards/\(card.id)") }
        XCTAssertTrue(Backend.addGame(id))
        launch(game: id)
        let remove = element("remove-from-library")
        expect(remove)
        reveal(remove)
        remove.tap()
        // The confirmation's button sits above the one that opened it (the Hide button now shares the row).
        let buttons = app.buttons.matching(NSPredicate(format: "label == %@", "Remove from library"))
        expect(buttons.element(boundBy: 1))
        buttons.allElementsBoundByIndex.min { $0.frame.minY < $1.frame.minY }?.tap()
        waitUntil { Backend.card(id) == nil }
        expect(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Add to library'")).firstMatch, "The game should offer Add to library again")
    }
}
