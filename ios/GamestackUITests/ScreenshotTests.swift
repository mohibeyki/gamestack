import XCTest

/// Captures every main screen (light and dark, accessibility text size, landscape) as attachments of the test result;
/// with `TEST_RUNNER_GAMESTACK_SHOT_DIR=<dir>` they are also written there as PNGs, named `<device>-<mode>-<screen>`.
/// They assert only that each screen renders; they are for looking at.
@MainActor
final class ScreenshotTests: GamestackUITestCase {
    private var device: String { isPad ? "ipad" : "iphone" }

    private func settle() { RunLoop.current.run(until: Date().addingTimeInterval(1.2)) }

    private func capture(_ screen: String, mode: String, destination: String = "library", game: Int = 0, dark: Bool = false,
                         textSize: String? = nil, ready: String? = nil, then: (() -> Void)? = nil) {
        launch(destination: destination, game: game, dark: dark, textSize: textSize)
        if let ready { expect(app.staticTexts[ready].firstMatch.exists ? app.staticTexts[ready].firstMatch : element(ready), timeout: 15) }
        then?()
        settle()
        shot("\(device)-\(mode)-\(screen)")
        app.terminate()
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
        capture("detail-not-in-library", mode: mode, game: Backend.card(9001) == nil ? 9001 : 9002, dark: dark, textSize: textSize,
                ready: "Released") { }
        capture("stats", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games")
        capture("stats-lower", mode: mode, destination: "stats", dark: dark, textSize: textSize, ready: "Games") {
            self.app.swipeUp(velocity: .slow); self.app.swipeUp(velocity: .slow)
        }
        capture("achievements", mode: mode, destination: "achievements", dark: dark, textSize: textSize, ready: "Achievements")
        capture("sync", mode: mode, destination: "sync", dark: dark, textSize: textSize, ready: "Sync")
        capture("settings", mode: mode, destination: "settings", dark: dark, textSize: textSize, ready: "Settings")
        capture("statuses", mode: mode, destination: "settings", dark: dark, textSize: textSize, ready: "Settings") {
            self.app.staticTexts["Statuses"].firstMatch.tap()
            self.expect(self.app.navigationBars["Statuses"])
        }
    }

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
        capture("landscape-library", mode: "light", ready: "tile-1013")
        capture("landscape-detail", mode: "light", game: 1001, ready: "Stores")
        capture("landscape-stats", mode: "light", destination: "stats", ready: "Games")
        capture("landscape-library", mode: "dark", dark: true, ready: "tile-1013")
    }
}
