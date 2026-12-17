import XCTest

/// Play together: pick people, the ranked list follows, Multiplayer only.
@MainActor
final class TogetherTests: GamestackUITestCase {
    func testPickingAFriendRanksSharedGamesAndMultiplayerOnlyFilters() throws {
        launch(destination: isPad ? "together" : "home")
        if !isPad { expect(element("home-together")).tap() }
        expect(app.navigationBars["Play together"].firstMatch)
        expect(element("together-row-1012"), "Alone, Baldur's Gate 3 is in your own library")
        XCTAssertTrue(element("together-row-1012").label.contains("Owned"), element("together-row-1012").label)

        expect(app.buttons.matching(NSPredicate(format: "label == %@", "Sam")).firstMatch).tap()
        let baldurs = expect(element("together-row-1012"))
        waitUntil { baldurs.label.contains("All 2 own it · Co-op") }

        expect(element("together-row-1001"), "Hades is single player, owned by both")
        let multiplayer = app.switches["together-multiplayer"]
        multiplayer.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: multiplayer.frame.width - 40, dy: multiplayer.frame.height / 2)).tap()
        waitUntil { !self.element("together-row-1001").exists }
        expect(element("together-row-1005"), "Stardew Valley has co-op")
        shot("together-light")
    }
}
