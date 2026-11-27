import XCTest

/// The Progress screen against the seeded backend: Ada has goals (8 finished, 3 platinums), two 100% Steam games, a PSN
/// platinum, games past the halfway mark and unfinished games with a time to beat.
@MainActor
final class ProgressTests: GamestackUITestCase {
    private func goals() -> [String: Any]? { Backend.call("GET", "/goals").json as? [String: Any] }

    func testProgressSectionsAndGoalSheet() {
        let before = goals()
        addTeardownBlock {
            let finished = (before?["finished"] as? [String: Any])?["goal"] ?? NSNull()
            let platinums = (before?["platinums"] as? [String: Any])?["goal"] ?? NSNull()
            Backend.call("PUT", "/goals", body: ["goal_finished_per_year": finished, "goal_platinums_per_year": platinums])
        }
        launch(destination: "library")
        expect(tile(1013))
        showSidebar()
        element("sidebar-progress").tap()
        expect(app.navigationBars["Progress"].firstMatch)

        expect(element("progress-goals"))
        expect(element("goal-finished"))
        expect(element("goal-platinums"))
        expect(element("progress-almost"))
        expect(element("progress-almost-1004"), "Hollow Knight is 2 of 3")
        shot("progress-top")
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
        shot("progress-bottom")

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
