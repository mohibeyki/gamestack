import XCTest

@MainActor
final class ServerTests: GamestackUITestCase {
    func testSettingsShowVersionsAndRefuseInsecureServers() {
        launch(destination: "settings")
        expect(app.staticTexts["About"].firstMatch).tap()
        XCTAssertFalse(expect(element("app-version")).label.isEmpty)
        XCTAssertTrue(expect(element("server-version")).label.contains("0.2"), "The server version is missing")
        app.navigationBars.buttons["Settings"].tap()
        expect(app.staticTexts["Server"].firstMatch).tap()
        element("change-server").tap()
        let field = expect(element("server-address"))
        field.tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 40) + "http://example.com")
        app.buttons["Connect"].tap()
        expect(app.staticTexts["Use an address that starts with https://."])
        shot("server-refused")
    }
}
