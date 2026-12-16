import XCTest

@MainActor
final class DetailTests: GamestackUITestCase {
    func testEditingAGamePersists() {
        func target(_ id: Int) -> String? {
            let board = Backend.call("GET", "/board").json as? [String: Any]
            let cards = (board?["columns"] as? [[String: Any]] ?? []).flatMap { $0["cards"] as? [[String: Any]] ?? [] }
            return cards.first { $0["igdb_id"] as? Int == id }?["target"] as? String
        }
        XCTAssertNil(target(1005), "The seed has no target on Stardew Valley")
        addTeardownBlock { Backend.call("PATCH", "/cards/\(Backend.card(1005)?.id ?? 0)", body: ["target": NSNull()]) }
        launch(game: 1005)
        expect(app.buttons["4 stars"]).tap()
        // The Clear button appears at once, without waiting for the server round trip.
        expect(app.buttons["Clear"], timeout: 3)
        waitUntil { Backend.card(1005)?.rating == 4 }
        app.buttons["Clear"].tap()
        waitUntil(3) { !self.app.buttons["Clear"].exists }
        waitUntil { Backend.card(1005)?.rating == nil }

        expect(app.switches["Finish date"]).tap()
        waitUntil { Backend.card(1005)?.finishDate != nil }
        expect(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Finished on'")).firstMatch)
        app.switches["Finish date"].tap()
        waitUntil { Backend.card(1005)?.finishDate == nil }

        let picker = element("target-picker")
        reveal(picker)
        func choose(_ label: String) {
            expect(picker).tap()
            visibleButton(label).tap()
        }
        choose("Beat it")
        waitUntil { target(1005) == "beat" }
        choose("None")
        waitUntil { target(1005) == nil }
        choose("100% it")
        waitUntil { target(1005) == "complete" }

        let editor = expect(element("notes-editor"))
        reveal(editor)
        editor.tap()
        editor.typeText("Autosaved by the UI test")
        expect(element("notes-saved"), timeout: 8, "No Saved indicator after typing")
        XCTAssertEqual(Backend.card(1005)?.notes, "Autosaved by the UI test")

        app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast)
        expect(app.buttons["Status, Owned"]).tap()
        expect(visibleButton("Playlist")).tap()
        waitUntil { Backend.status(of: 1005) == "Playlist" }
        expect(app.buttons["Status, Playlist"])
    }

    func testAchievementsSectionAndHiddenReveal() {
        launch(game: 1001)
        let header = expect(app.staticTexts["Achievements"].firstMatch)
        reveal(header)
        reveal(app.staticTexts["Escaped!"]) // the Target section pushes the list further down
        expect(app.staticTexts["Escaped!"])
        expect(element("playtime-history")) // game 1001 has snapshots, so the chart is above the list
        reveal(app.staticTexts["Hidden achievement"]) // the playtime chart pushes the list further down
        expect(app.staticTexts["Hidden achievement"], "Hidden achievements must be masked")
        XCTAssertFalse(app.staticTexts["The Real Ending"].exists)
        let reveal = app.switches["Reveal hidden achievements"]
        self.reveal(reveal)
        reveal.tap()
        expect(app.staticTexts["The Real Ending"], "Revealing should show the real name")
    }

    func testAddToLibraryThenRemoveFromGameDetail() throws {
        try XCTSkipUnless(Backend.supportsRemoval, "The server at \(Backend.baseURL) cannot remove games from the library (no DELETE /cards/{id})")
        let candidates = [9001, 9002].filter { Backend.card($0) == nil }
        let id = try XCTUnwrap(candidates.first, "Both spare games are already in the library; restart the seeded backend")
        launch(game: id)
        let add = expect(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Add to library'")).firstMatch)
        add.tap()
        expect(visibleButton("Wishlist")).tap()
        waitUntil { Backend.status(of: id) == "Wishlist" }
        expect(app.buttons["Status, Wishlist"], "The detail should switch to the status picker")

        let remove = element("remove-from-library")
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
