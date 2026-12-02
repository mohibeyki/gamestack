import XCTest

/// The Account screen against a backend started with `--accounts` (the real OAuth web sheet is not covered).
@MainActor
final class AccountTests: GamestackUITestCase {
    private static let name = "Ada Tester"

    override func setUpWithError() throws {
        try XCTSkipIf(Backend.sessionToken == nil, "Start the backend with --accounts and pass TEST_RUNNER_GAMESTACK_UITEST_TOKEN.")
        try super.setUpWithError()
        addTeardownBlock { Backend.call("PATCH", "/me", api: "/api/auth", body: ["display_name": Self.name]) }
    }

    func testSignedInUserAndProviders() {
        launch(destination: "account")
        expect(app.staticTexts[Self.name].firstMatch)
        XCTAssertTrue(expect(element("unlink-discord")).exists)
        expect(element("link-steam"))
        XCTAssertFalse(element("link-discord").exists)
        shot("account-accounts-mode")
    }

    func testLastSignInMethodCannotBeUnlinked() {
        launch(destination: "account")
        XCTAssertFalse(expect(element("unlink-discord")).isEnabled)
        expect(app.staticTexts["This is your only sign-in method."])
    }

    func testRenameSavesAndShows() {
        launch(destination: "account")
        let field = expect(element("display-name"))
        XCTAssertFalse(element("save-name").isEnabled)
        field.tap()
        field.typeText(" Jr")
        XCTAssertTrue(element("save-name").isEnabled)
        element("save-name").tap()
        expect(element("account-notice"))
        waitUntil { Self.serverName() == "\(Self.name) Jr" }
    }

    func testDeleteNeedsTheTypedName() {
        launch(destination: "account")
        let delete = element("delete-account")
        reveal(delete)
        delete.tap()
        let field = expect(element("delete-confirm"))
        let confirm = element("delete-confirm-button")
        XCTAssertFalse(confirm.isEnabled)
        field.tap()
        field.typeText("Ada")
        XCTAssertFalse(confirm.isEnabled)
        field.typeText(" Tester")
        XCTAssertTrue(confirm.isEnabled)
        shot("delete-account")
        app.buttons["Cancel"].tap()
        waitUntil { !self.element("delete-confirm").exists }
        XCTAssertEqual(Self.serverName(), Self.name)
    }

    private static func serverName() -> String? {
        ((Backend.call("GET", "/me", api: "/api/auth").json as? [String: Any])?["user"] as? [String: Any])?["display_name"] as? String
    }
}
