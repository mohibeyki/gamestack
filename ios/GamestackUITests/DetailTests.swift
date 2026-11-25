import XCTest

@MainActor
final class DetailTests: GamestackUITestCase {
    func testRatingEditsOptimisticallyAndPersists() {
        launch(game: 1005)
        let four = expect(app.buttons["4 stars"])
        four.tap()
        shot("rating-after-tap")
        // The Clear button appears at once, without waiting for the server round trip.
        expect(app.buttons["Clear"], timeout: 3)
        waitUntil { Backend.card(1005)?.rating == 4 }
        app.buttons["Clear"].tap()
        waitUntil(3) { !self.app.buttons["Clear"].exists }
        waitUntil { Backend.card(1005)?.rating == nil }
    }

    func testFinishDateToggle() {
        launch(game: 1005)
        let toggle = expect(app.switches["Finish date"])
        toggle.tap()
        waitUntil { Backend.card(1005)?.finishDate != nil }
        shot("finish-after-toggle")
        expect(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Finished on'")).firstMatch)
        app.switches["Finish date"].tap()
        waitUntil { Backend.card(1005)?.finishDate == nil }
    }

    func testNotesAutosaveShowsSaved() {
        launch(game: 1005)
        let editor = expect(element("notes-editor"))
        reveal(editor)
        editor.tap()
        editor.typeText("Autosaved by the UI test")
        expect(element("notes-saved"), timeout: 8, "No Saved indicator after typing")
        XCTAssertEqual(Backend.card(1005)?.notes, "Autosaved by the UI test")
        shot("notes-saved")
    }

    func testShowsStoresTimeToBeatAndDLC() {
        launch(game: 1001)
        expect(app.staticTexts["Hades"].firstMatch)
        expect(app.staticTexts["~22\u{00A0}h main · 45\u{00A0}h complete"])
        expect(app.staticTexts["Stores"])
        expect(app.staticTexts["DLC and expansions"].firstMatch.exists ? app.staticTexts["DLC and expansions"].firstMatch : app.staticTexts["Hades: Cosmetic Pack"])
    }

    func testAchievementsSectionAndHiddenReveal() {
        launch(game: 1001)
        let header = expect(app.staticTexts["Achievements"].firstMatch)
        reveal(header)
        expect(app.staticTexts["Escaped!"])
        reveal(app.staticTexts["Hidden achievement"]) // the playtime chart pushes the list further down
        expect(app.staticTexts["Hidden achievement"], "Hidden achievements must be masked")
        XCTAssertFalse(app.staticTexts["The Real Ending"].exists)
        let reveal = app.switches["Reveal hidden achievements"]
        self.reveal(reveal)
        reveal.tap()
        expect(app.staticTexts["The Real Ending"], "Revealing should show the real name")
    }

    func testAddToLibraryFromGameNotInLibrary() throws {
        let candidates = [9001, 9002].filter { Backend.card($0) == nil }
        let id = try XCTUnwrap(candidates.first, "Both spare games are already in the library; restart the seeded backend")
        launch(game: id)
        let add = expect(app.buttons["Add to library"].firstMatch.exists ? app.buttons["Add to library"].firstMatch : app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Add to library'")).firstMatch)
        add.tap()
        expect(visibleButton("Wishlist")).tap()
        waitUntil { Backend.status(of: id) == "Wishlist" }
        expect(app.buttons["Status, Wishlist"], "The detail should switch to the status picker")
        // The base class removes the added card again when the server can (DELETE /cards/{id}).
    }

    func testChangeStatusFromDetail() {
        launch(game: 1005)
        expect(app.buttons["Status, Owned"]).tap()
        expect(visibleButton("Playlist")).tap()
        waitUntil { Backend.status(of: 1005) == "Playlist" }
        expect(app.buttons["Status, Playlist"])
    }
}
