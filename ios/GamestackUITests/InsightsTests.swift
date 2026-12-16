import XCTest

/// Upcoming, Stats and Year in review.
@MainActor
final class InsightsTests: GamestackUITestCase {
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
}
