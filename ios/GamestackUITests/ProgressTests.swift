import XCTest

/// The Progress screen against the seeded backend: Ada has goals (8 finished, 3 platinums), two 100% Steam games, a PSN
/// platinum, games past the halfway mark and unfinished games with a time to beat.
@MainActor
final class ProgressTests: GamestackUITestCase {
    private func goals() -> [String: Any]? { Backend.call("GET", "/goals").json as? [String: Any] }

    func testProgressSectionsGoalSheetTargetsAndMaybeFinished() {
        let before = goals()
        addTeardownBlock {
            let finished = (before?["finished"] as? [String: Any])?["goal"] ?? NSNull()
            let platinums = (before?["platinums"] as? [String: Any])?["goal"] ?? NSNull()
            Backend.call("PUT", "/goals", body: ["goal_finished_per_year": finished, "goal_platinums_per_year": platinums])
        }
        let card = Backend.card(1022)
        XCTAssertNotNil(card, "The seed has Control")
        XCTAssertNil(card?.finishDate)
        addTeardownBlock { Backend.call("PATCH", "/cards/\(card?.id ?? 0)", body: ["finish_date": NSNull()]) }
        launch(destination: "progress")
        expect(app.navigationBars["Progress"].firstMatch)

        expect(element("progress-goals"))
        expect(element("goal-finished"))
        expect(element("goal-platinums"))
        expect(element("progress-almost"))
        expect(element("progress-almost-1004"), "Hollow Knight is 2 of 3")
        for section in ["progress-wins", "progress-pace", "progress-trophies", "progress-badges"] {
            let header = element(section)
            expect(header)
            reveal(header)
        }
        reveal(element("progress-trophy-1008"))
        expect(element("progress-trophy-1008"), "The Bloodborne platinum")
        expect(element("progress-trophy-1002"), "Celeste at 100%")
        reveal(element("badge-finisher"))
        expect(element("badge-finisher"))

        let targets = expect(element("progress-targets"))
        reveal(targets)
        expect(element("progress-target-1004"), "Hollow Knight has a beat target")
        expect(element("progress-target-1002"), "Celeste has a complete target")
        let cold = element("progress-cold")
        reveal(cold)
        expect(cold)
        let row = expect(element("progress-cold-1016"), "Sekiro has gone cold")
        XCTAssertTrue(row.label.contains("Last played 90 days ago"), row.label)
        XCTAssertTrue(row.label.contains("h played"), row.label)
        let pace = expect(element("progress-pace"))
        reveal(pace)
        let verdict = expect(element("progress-burndown-verdict"))
        XCTAssertTrue(verdict.label.hasPrefix("Backlog "), verdict.label)
        expect(element("progress-burndown"))
        let maybe = element("progress-maybe")
        reveal(maybe)
        expect(maybe)
        // The seed has several played-out games, so Control (the least over) is behind "Show all".
        let showAll = element("progress-maybe-show-all")
        reveal(showAll)
        showAll.tap()
        expect(element("progress-maybe-1022"), "Control is played past its main story")
        let button = element("progress-maybe-finish-1022")
        reveal(button)
        button.tap()
        waitUntil { Backend.card(1022)?.finishDate != nil }
        waitUntil { !self.element("progress-maybe-1022").exists }

        // Set the finished goal and see the row change.
        app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast)
        let edit = element("goals-edit")
        expect(edit).tap()
        let field = app.textFields["goal-finished-field"]
        expect(field).tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 3) + "5")
        element("goals-save").tap()
        waitUntil { ((self.goals()?["finished"] as? [String: Any])?["goal"] as? Int) == 5 }
        expect(app.staticTexts["goal-finished"].exists ? app.staticTexts["goal-finished"] : element("goal-finished"))

        // A game row opens the game detail.
        reveal(element("progress-almost-1004"))
        element("progress-almost-1004").tap()
        expect(app.navigationBars["Hollow Knight"].firstMatch)
    }
}
