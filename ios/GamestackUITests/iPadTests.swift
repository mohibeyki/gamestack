import XCTest

/// Split view with the sidebar: dragging onto a status and the keyboard shortcuts.
@MainActor
final class iPadTests: GamestackUITestCase {
    override func setUpWithError() throws {
        try super.setUpWithError()
        let pad = MainActor.assumeIsolated { UIDevice.current.userInterfaceIdiom == .pad }
        try XCTSkipUnless(pad, "iPad only")
        MainActor.assumeIsolated { XCUIDevice.shared.orientation = .landscapeLeft }
    }

    func testSidebarIsVisibleWithCounts() {
        launch()
        expect(element("sidebar-all"))
        XCTAssertTrue(element("sidebar-status-Playlist").label.contains("6"))
        expect(tile(1013))
        shot("ipad-landscape-library")
    }

    func testDragCoverOntoSidebarStatus() {
        launch()
        openStatus("Wishlist")
        expect(tile(1028))
        let target = element("sidebar-status-Finished")
        expect(target)
        let source = tile(1028)
        source.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.35))
            .press(forDuration: 0.7, thenDragTo: target.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)), withVelocity: .slow, thenHoldForDuration: 0.8)
        waitUntil(15, "Neon White is still in \(Backend.status(of: 1028) ?? "?")") { Backend.status(of: 1028) == "Finished" }
        waitUntil { !self.tile(1028).exists }
    }

    func testCommandNumberShortcutsSwitchStatus() {
        launch()
        expect(tile(1013))
        app.typeKey("2", modifierFlags: .command)
        expect(app.navigationBars["Owned"].firstMatch)
        app.typeKey("3", modifierFlags: .command)
        expect(app.navigationBars["Playlist"].firstMatch)
        app.typeKey("0", modifierFlags: .command)
        expect(app.navigationBars["All games"].firstMatch)
    }

    func testPortraitOpensTheSidebarFromTheToolbar() {
        XCUIDevice.shared.orientation = .portrait
        launch()
        expect(tile(1013))
        showSidebar()
        element("sidebar-status-Owned").tap()
        expect(app.navigationBars["Owned"].firstMatch)
        shot("ipad-portrait-owned")
    }

    /// Cmd-R, Cmd-P and Cmd-Shift-S sit on invisible buttons, so they work before the toolbar's More menu was ever opened.
    func testCommandRRefreshesWithoutOpeningTheMoreMenu() {
        let id = 9001
        if let card = Backend.card(id) { Backend.call("DELETE", "/cards/\(card.id)") }
        launch()
        expect(tile(1013))
        XCTAssertTrue(Backend.addGame(id)) // behind the app's back: only a refresh brings it in
        addTeardownBlock { if let card = Backend.card(id) { Backend.call("DELETE", "/cards/\(card.id)") } }
        XCTAssertFalse(tile(id).exists)
        app.typeKey("r", modifierFlags: .command)
        waitUntil(15, "Cmd-R should have loaded the new game") { self.tile(id).exists }
    }

    func testCommandShiftSStartsSelecting() {
        launch()
        expect(tile(1013))
        app.typeKey("s", modifierFlags: [.command, .shift])
        expect(element("selection-count"))
    }
}
