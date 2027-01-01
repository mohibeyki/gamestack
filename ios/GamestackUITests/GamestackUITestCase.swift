import XCTest

@MainActor
class GamestackUITestCase: XCTestCase {
    var app: XCUIApplication!
    var landscapeShots = false

    var isPad: Bool { UIDevice.current.userInterfaceIdiom == .pad }

    override func setUpWithError() throws {
        continueAfterFailure = false
        try XCTSkipUnless(Backend.isReachable, "No seeded backend at \(Backend.baseURL). Start it with `just ios-uitest` (see ios/Tools/uitest_backend.py).")
        if Backend.sessionToken == nil {
            let token = try XCTUnwrap(Backend.createLibrary(), "The backend at \(Backend.baseURL) cannot seed a library (is it ios/Tools/uitest_backend.py?)")
            Backend.libraryToken = token
            addTeardownBlock {
                Backend.libraryToken = nil
                Backend.deleteLibrary(token)
            }
        }
        MainActor.assumeIsolated { XCUIDevice.shared.orientation = .portrait }
    }

    @discardableResult
    func launch(destination: String = "library", game: Int = 0, openGame: Int = 0, offline: Bool = false, sort: String = "manual", dark: Bool = false, textSize: String? = nil,
                server: String = Backend.baseURL.absoluteString) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-serverURL", server, "-debugDestination", destination, "-debugGame", String(game), "-debugOpenGame", String(openGame),
                                "-debugOffline", offline ? "YES" : "NO", "-debugSort", sort, "-debugNoAnimations", "YES", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        if let token = Backend.requestToken { app.launchArguments += ["-debugSessionToken", token] }
        app.launchArguments += ["-debugAppearance", dark ? "dark" : "light"]
        if let textSize { app.launchArguments += ["-UIPreferredContentSizeCategoryName", textSize] }
        app.launch()
        self.app = app
        return app
    }

    func element(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }
    func tile(_ igdbId: Int) -> XCUIElement { element("tile-\(igdbId)") }

    func visibleButton(_ label: String, timeout: TimeInterval = 8) -> XCUIElement {
        let matches = app.buttons.matching(NSPredicate(format: "label == %@", label))
        _ = matches.firstMatch.exists || matches.firstMatch.waitForExistence(timeout: timeout)
        let count = matches.count
        return count > 1 ? matches.element(boundBy: count - 1) : matches.firstMatch
    }

    @discardableResult
    func expect(_ element: XCUIElement, timeout: TimeInterval = 10, _ message: String = "", file: StaticString = #filePath, line: UInt = #line) -> XCUIElement {
        XCTAssertTrue(element.exists || element.waitForExistence(timeout: timeout), message.isEmpty ? "Missing \(element)" : message, file: file, line: line)
        return element
    }

    func waitUntil(_ timeout: TimeInterval = 10, _ message: String = "", file: StaticString = #filePath, line: UInt = #line, _ condition: () -> Bool) {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end {
            if condition() { return }
            RunLoop.current.run(until: Date().addingTimeInterval(0.25))
        }
        XCTAssertTrue(condition(), message, file: file, line: line)
    }

    func reveal(_ element: XCUIElement, onScreen: Bool = false, maxSwipes: Int = 12) {
        var swipes = 0
        while !(element.exists && (!onScreen || element.isHittable)) && swipes < maxSwipes {
            app.swipeUp()
            swipes += 1
        }
    }

    func chooseFromMore(_ label: String) {
        app.navigationBars.buttons["More"].tap()
        expect(visibleButton(label)).tap()
    }

    func openPlayNext() {
        app.navigationBars.buttons["More"].tap()
        expect(element("open-play-next")).tap()
    }

    func showSidebar() {
        if element("sidebar-all").exists && element("sidebar-all").isHittable { return }
        let back = app.navigationBars.buttons.element(boundBy: 0)
        if !isPad, back.exists, back.isHittable { back.tap() } else {
            for label in ["Show Sidebar", "Toggle Sidebar", "Sidebar"] where app.buttons[label].exists {
                app.buttons[label].tap()
                break
            }
        }
        expect(element("sidebar-all"), "The sidebar did not appear")
    }

    func openStatus(_ name: String) {
        showSidebar()
        element("sidebar-status-\(name)").tap()
        expect(app.navigationBars[name].firstMatch, "\(name) did not open")
    }

    func openAll() {
        showSidebar()
        element("sidebar-all").tap()
        expect(app.navigationBars["All games"].firstMatch)
    }

    func openGame(_ igdbId: Int) {
        let tile = tile(igdbId)
        expect(tile)
        reveal(tile)
        tile.tap()
    }

    func shot(_ name: String) {
        let screenshot = XCUIScreen.main.screenshot()
        let attachment = XCTAttachment(screenshot: screenshot)
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        if let dir = ProcessInfo.processInfo.environment["GAMESTACK_SHOT_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? Self.upright(screenshot.image, landscape: landscapeShots).pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }
}

extension GamestackUITestCase {
    func dragCover(_ source: XCUIElement, onto target: XCUIElement) {
        let from = source.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.35))
        let to = target.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.35))
        from.press(forDuration: 0.7, thenDragTo: to, withVelocity: .slow, thenHoldForDuration: 0.5)
    }
}

extension GamestackUITestCase {
    static func upright(_ image: UIImage, landscape: Bool) -> UIImage {
        let size = image.size
        let flatten = UIGraphicsImageRenderer(size: size).image { _ in image.draw(at: .zero) }
        guard landscape, size.height > size.width else { return flatten }
        let target = CGSize(width: size.height, height: size.width)
        return UIGraphicsImageRenderer(size: target).image { context in
            context.cgContext.translateBy(x: target.width / 2, y: target.height / 2)
            context.cgContext.rotate(by: -.pi / 2)
            flatten.draw(in: CGRect(x: -size.width / 2, y: -size.height / 2, width: size.width, height: size.height))
        }
    }
}
