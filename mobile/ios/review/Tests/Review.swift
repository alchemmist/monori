import XCTest

@MainActor
final class Review: XCTestCase {
    private func tap(_ element: XCUIElement) {
        let ready = NSPredicate(format: "exists == true AND enabled == true AND hittable == true")
        wait(for: [expectation(for: ready, evaluatedWith: element)], timeout: 12)
        element.tap()
    }

    private func capture(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    func testServerRequiresConsent() {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "io.monori.app.debug")
        app.launchArguments += ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
        tap(app.buttons["Open demo"])
        tap(app.buttons["Menu · DEMO"])
        tap(app.buttons["Exit demo"])
        let address = app.textFields.firstMatch
        tap(address)
        address.typeText("example.invalid")
        tap(app.buttons["Connect"].firstMatch)
        let approval = app.alerts["Trust this server?"]
        XCTAssertTrue(approval.waitForExistence(timeout: 8))
        XCTAssertTrue(approval.staticTexts["https://example.invalid"].exists)
        capture("Server approval")
        tap(approval.buttons["Cancel"])
        XCTAssertTrue(app.staticTexts["Could not complete the request."].waitForExistence(timeout: 5))
    }

    func testDemo() {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "io.monori.app.debug")
        app.launchArguments += ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
        tap(app.buttons["Open demo"])
        XCTAssertTrue(app.staticTexts["Dashboard"].firstMatch.waitForExistence(timeout: 10))
        capture("Dashboard")
        tap(app.buttons["Add transaction"])
        let amount = app.textFields["Amount"]
        tap(amount)
        amount.typeText("100,50")
        capture("Keyboard")
        tap(app.buttons["Save"])
        tap(app.buttons["Menu · DEMO"])
        XCTAssertTrue(app.links["Transactions"].waitForExistence(timeout: 5))
        capture("Menu")
        tap(app.links["Transactions"])
        let expense = app.buttons.matching(NSPredicate(format: "label CONTAINS '100.50'")).firstMatch
        XCTAssertTrue(expense.waitForExistence(timeout: 10))
        capture("Ledger")
    }
}
