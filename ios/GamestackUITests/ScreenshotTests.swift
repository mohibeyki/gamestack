import XCTest

/// Captures every main screen (light and dark, accessibility text size, landscape) as attachments of the test result;
/// with `TEST_RUNNER_GAMESTACK_SHOT_DIR=<dir>` they are also written there as PNGs, named `<device>-<mode>-<screen>`.
/// They assert only that each screen renders; they are for looking at, and they take minutes, so they run only when
/// `SHOTS=<dir>` is set (`SHOTS=/tmp/shots just ios-uitest`).
@MainActor
final class ScreenshotTests: GamestackUITestCase {
    override func setUpWithError() throws {
        try XCTSkipIf((ProcessInfo.processInfo.environment["GAMESTACK_SHOT_DIR"] ?? "").isEmpty, "Set SHOTS=<dir> to capture screenshots")
        try super.setUpWithError()
    }

    private var device: String { isPad ? "ipad" : "iphone" }

    private func settle() { RunLoop.current.run(until: Date().addingTimeInterval(1.2)) }

    private func capture(_ screen: String, mode: String, destination: String = "library", game: Int = 0, dark: Bool = false,
                         textSize: String? = nil, ready: String? = nil, then: (() -> Void)? = nil) {
        launch(destination: destination, game: game, dark: dark, textSize: textSize)
        if let ready {
            // "tile-..." means any cover; the first one on All games depends on what other tests added.
            let target = ready.hasPrefix("tile-")
                ? app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'tile-'")).firstMatch
                : app.staticTexts[ready].firstMatch
            expect(target, timeout: 15)
        }
        then?()
        settle()
        shot("\(device)-\(mode)-\(screen)")
        app.terminate()
    }

    private func openReview() {
        let link = element("year-in-review-link")
        expect(link)
        reveal(link)
        link.tap()
        expect(element("review-year"))
        RunLoop.current.run(until: Date().addingTimeInterval(1))
    }

    private func detailActions(mode: String, dark: Bool, textSize: String? = nil) {
        capture("detail-actions", mode: mode, game: 1001, dark: dark, textSize: textSize, ready: "Stores") {
            self.reveal(self.element("remove-from-library"))
        }
    }

    private func allScreens(mode: String, dark: Bool, textSize: String? = nil) {
        capture("library", mode: mode, dark: dark, textSize: textSize, ready: "tile-1013")
        capture("library-playlist", mode: mode, dark: dark, textSize: textSize, ready: "tile-1013") {
            self.openStatus("Playlist")
            self.expect(self.tile(1001))
        }
        capture("sidebar", mode: mode, dark: dark, textSize: textSize, ready: "tile-1013") { self.showSidebar() }
        capture("detail", mode: mode, game: 1001, dark: dark, textSize: textSize, ready: "Stores")
        capture("detail-lower", mode: mode, game: 1001, dark: dark, textSize: textSize, ready: "Stores") {
            self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow)
        }
        detailActions(mode: mode, dark: dark, textSize: textSize)
        let spare = Backend.card(9001) == nil ? 9001 : 9002
        capture("detail-not-in-library", mode: mode, game: spare, dark: dark, textSize: textSize, ready: "Seed Studio")
        capture("stats", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games")
        capture("stats-lower", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games") {
            self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow)
        }
        capture("stats-activity", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games") {
            self.reveal(self.app.staticTexts["Recent activity"].firstMatch)
        }
        capture("review", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games") {
            self.openReview()
        }
        capture("review-lower", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games") {
            self.openReview()
            self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow)
        }
        capture("upcoming", mode: mode, destination: "upcoming", dark: dark, textSize: textSize, ready: "Upcoming")
        capture("pick", mode: mode, dark: dark, textSize: textSize, ready: "tile-1013") {
            self.chooseFromMore("Pick for me")
            self.expect(self.element("pick-title"))
        }
        capture("selection", mode: mode, dark: dark, textSize: textSize, ready: "tile-1013") {
            self.chooseFromMore("Select")
            self.tile(1013).tap(); self.tile(1015).tap()
        }
        capture("progress", mode: mode, destination: "progress", dark: dark, textSize: textSize, ready: "Almost there")
        capture("progress-lower", mode: mode, destination: "progress", dark: dark, textSize: textSize, ready: "Almost there") {
            self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow)
        }
        capture("achievements", mode: mode, destination: "achievements", dark: dark, textSize: textSize, ready: "Achievements")
        capture("sync", mode: mode, destination: "sync", dark: dark, textSize: textSize, ready: "Sync")
        capture("settings", mode: mode, destination: "settings", dark: dark, textSize: textSize, ready: "Settings")
        capture("statuses", mode: mode, destination: "settings", dark: dark, textSize: textSize, ready: "Settings") {
            self.app.staticTexts["Statuses"].firstMatch.tap()
            self.expect(self.app.navigationBars["Statuses"])
        }
    }

    private func settingsPages(mode: String, dark: Bool) {
        capture("settings2-main", mode: mode, destination: "settings", dark: dark, ready: "Settings")
        for (page, destination) in [("Stores & Sync", "sync"), ("Server", "server"), ("Storage", "storage"), ("About", "about"), ("Statuses", "statuses")] {
            capture("settings2-\(destination)", mode: mode, destination: "settings", dark: dark, ready: "Settings") {
                self.app.staticTexts[page].firstMatch.tap()
                self.settle()
            }
        }
        capture("settings2-account", mode: mode, destination: "account", dark: dark, ready: "Account")
    }

    private func statsWithTabs(mode: String, dark: Bool) {
        capture("stats-tabs", mode: mode, destination: "stats", dark: dark, ready: "Achievements")
    }

    func testStatsWithTabsLight() { statsWithTabs(mode: "light", dark: false) }
    func testStatsWithTabsDark() { statsWithTabs(mode: "dark", dark: true) }

    func testSettingsPagesLight() { settingsPages(mode: "light", dark: false) }
    func testSettingsPagesDark() { settingsPages(mode: "dark", dark: true) }

    func testDetailActionsLight() { detailActions(mode: "light", dark: false) }
    func testDetailActionsDark() { detailActions(mode: "dark", dark: true) }

    func testScreensLight() { allScreens(mode: "light", dark: false) }
    func testScreensDark() { allScreens(mode: "dark", dark: true) }

    func testAccessibilityTextSize() {
        let size = "UICTContentSizeCategoryAccessibilityXXL"
        capture("library", mode: "axxxl", dark: false, textSize: size, ready: "tile-1013")
        capture("detail", mode: "axxxl", game: 1001, textSize: size, ready: "Stores")
        capture("detail-lower", mode: "axxxl", game: 1001, textSize: size, ready: "Stores") {
            self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow)
        }
        capture("stats", mode: "axxxl", destination: "stats", textSize: size, ready: "Games")
        capture("sidebar", mode: "axxxl", textSize: size, ready: "tile-1013") { self.showSidebar() }
    }

    func testLandscape() {
        XCUIDevice.shared.orientation = .landscapeLeft
        landscapeShots = true
        capture("landscape-library", mode: "light", ready: "tile-1013")
        capture("landscape-detail", mode: "light", game: 1001, ready: "Stores")
        capture("landscape-stats", mode: "light", destination: "stats", ready: "Games")
        capture("landscape-library", mode: "dark", dark: true, ready: "tile-1013")
    }
}
