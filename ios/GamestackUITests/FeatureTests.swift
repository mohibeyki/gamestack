import XCTest

/// Pick for me, time to beat, Upcoming, Year in review, multi-select with undo, hide and removal and the activity panels. The seeded data comes from ios/Tools/uitest_backend.py.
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

    // MARK: Library tools

    func testPickForMeShortFilterAndSort() {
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

        chooseFromMore("Pick for me")
        let title = expect(element("pick-title"))
        expect(app.staticTexts["FROM YOUR PLAYLIST"])
        let first = title.label
        XCTAssertTrue(playlistNames.contains(first), "\(first) is not an unfinished Playlist game")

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

    // MARK: Upcoming

    func testUpcoming() {
        launch(destination: "upcoming")
        expect(app.navigationBars["Upcoming"])
        let released = expect(element("upcoming-1015"))
        XCTAssertTrue(released.label.contains("In library · Wishlist"), released.label)
        expect(app.staticTexts["Out now"].firstMatch)
        XCTAssertTrue(expect(element("upcoming-1028")).label.contains("In library"), "a library game IGDB does not list")
        XCTAssertFalse(element("upcoming-7004").exists, "Switch is not one of the connected stores' platforms")

        expect(element("upcoming-1014"))
        element("upcoming-platforms").tap()
        expect(app.buttons["Switch"].firstMatch).tap()
        expect(element("upcoming-7004"))
        element("upcoming-platforms").tap()
        expect(app.buttons["Reset"].firstMatch).tap()
        waitUntil { !self.element("upcoming-7004").exists }

        expect(element("upcoming-add-7001")).tap()
        waitUntil { self.element("upcoming-7001").label.contains("In library · Wishlist") }
        waitUntil { !self.element("upcoming-add-7001").exists }
        XCTAssertEqual(Backend.status(of: 7001), "Wishlist")

        reveal(element("upcoming-7003"))
        XCTAssertTrue(expect(element("upcoming-7002")).label.contains(String(Calendar.current.component(.year, from: .now) + 1)))
        XCTAssertTrue(expect(element("upcoming-7003")).label.contains("TBA"))
        expect(app.staticTexts["Next year and later"].firstMatch)
        expect(app.staticTexts["TBA"].firstMatch)

        app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast)
        expect(element("upcoming-1015")).tap()
        expect(app.navigationBars["Tunic"].firstMatch)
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

        app.buttons["review-year-picker"].tap()
        expect(visibleButton(String(year))).tap()
        waitUntil { self.element("review-year").label == String(year) }
    }

    // MARK: Select, bulk move, undo, hide, remove

    func testSelectionBulkMoveUndoHideAndRemove() throws {
        try XCTSkipUnless(Backend.supportsRemoval, "The server at \(Backend.baseURL) cannot remove games from the library (no DELETE /cards/{id})")
        let spare = 9002
        if let card = Backend.card(spare) { Backend.call("DELETE", "/cards/\(card.id)") }
        XCTAssertTrue(Backend.addGame(spare))
        let hideIds = [1013, 1014].compactMap { Backend.card($0)?.id }
        XCTAssertEqual(hideIds.count, 2)
        launch()
        expect(tile(1013))
        let wishlistBefore = Backend.column("Wishlist")!.cards.map(\.igdbId)
        XCTAssertTrue(wishlistBefore.contains(1014) && wishlistBefore.contains(1015))

        chooseFromMore("Select")
        tile(1013).tap()
        tile(1015).tap()
        XCTAssertEqual(expect(element("selection-count")).label, "2 selected")
        element("selection-move").tap()
        expect(visibleButton("Owned")).tap()
        waitUntil { Backend.status(of: 1013) == "Owned" && Backend.status(of: 1015) == "Owned" }
        XCTAssertEqual(Backend.status(of: 1014), "Wishlist")
        let owned = Backend.column("Owned")!.cards.map(\.igdbId)
        XCTAssertEqual(Array(owned.suffix(2)), [1013, 1015], "Cards are appended in the order shown")
        expect(app.staticTexts["Moved 2 games to Owned"])
        XCTAssertFalse(element("selection-count").exists, "Select mode ends after the move")

        app.buttons["toast-undo"].tap()
        waitUntil(15, "Wishlist is \(Backend.column("Wishlist")!.cards.map(\.igdbId)), expected \(wishlistBefore)") {
            Backend.column("Wishlist")!.cards.map(\.igdbId) == wishlistBefore
        }
        XCTAssertEqual(Backend.column("Owned")!.cards.map(\.igdbId), Array(owned.dropLast(2)))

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
