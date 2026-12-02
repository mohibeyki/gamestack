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
        launch(destination: "progress")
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

    /// Seeded: Hollow Knight (beat, in progress), Celeste (complete, met) and Sekiro (played, left alone for 90 days).
    func testTargetsAndGoneColdSections() {
        launch(destination: "progress")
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
        shot("progress-targets-cold")
    }

    func testSetTargetFromGameDetail() {
        func target(_ id: Int) -> String? {
            let board = Backend.call("GET", "/board").json as? [String: Any]
            let cards = (board?["columns"] as? [[String: Any]] ?? []).flatMap { $0["cards"] as? [[String: Any]] ?? [] }
            return cards.first { $0["igdb_id"] as? Int == id }?["target"] as? String
        }
        XCTAssertNil(target(1005), "The seed has no target on Stardew Valley")
        addTeardownBlock { Backend.call("PATCH", "/cards/\(Backend.card(1005)?.id ?? 0)", body: ["target": NSNull()]) }
        launch(game: 1005)
        let picker = element("target-picker")
        reveal(picker)
        func choose(_ label: String) {
            expect(picker).tap()
            visibleButton(label).tap()
        }
        choose("Beat it")
        waitUntil { target(1005) == "beat" }
        shot("target-picker")
        choose("None")
        waitUntil { target(1005) == nil }
        choose("100% it")
        waitUntil { target(1005) == "complete" }
    }

    /// Seeded: Control (Owned) is the last of several played-out games here; it is played for 25 h against a 15 h main story, so it asks "Did you finish these?".
    func testMaybeFinishedAndBurndown() {
        let card = Backend.card(1022)
        XCTAssertNotNil(card, "The seed has Control")
        XCTAssertNil(card?.finishDate)
        addTeardownBlock { Backend.call("PATCH", "/cards/\(card?.id ?? 0)", body: ["finish_date": NSNull()]) }
        launch(destination: "progress")
        let pace = expect(element("progress-pace"))
        reveal(pace)
        let verdict = expect(element("progress-burndown-verdict"))
        XCTAssertTrue(verdict.label.hasPrefix("Backlog "), verdict.label)
        expect(element("progress-burndown"))
        shot("progress-burndown")
        let maybe = element("progress-maybe")
        reveal(maybe)
        expect(maybe)
        // The seed has several played-out games, so Control (the least over) is behind "Show all".
        let showAll = element("progress-maybe-show-all")
        reveal(showAll)
        showAll.tap()
        expect(element("progress-maybe-1022"), "Control is played past its main story")
        shot("progress-maybe")
        let button = element("progress-maybe-finish-1022")
        reveal(button)
        button.tap()
        waitUntil { Backend.card(1022)?.finishDate != nil }
        waitUntil { !self.element("progress-maybe-1022").exists }
    }
}
