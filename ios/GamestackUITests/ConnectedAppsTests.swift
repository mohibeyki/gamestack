import XCTest

@MainActor
final class ConnectedAppsTests: GamestackUITestCase {
    func testOpenFromSettings() {
        launch(destination: "settings")
        expect(element("settings-connected-apps")).tap()
        expect(app.navigationBars["Connected apps"])
        expect(element("mcp-url"))
        expect(element("copy-mcp-url"))
        reveal(app.staticTexts["No changes yet."])
        expect(app.staticTexts["No apps connected yet."])
    }
}
