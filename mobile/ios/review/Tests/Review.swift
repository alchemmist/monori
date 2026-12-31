import XCTest

@MainActor
final class Review: XCTestCase {
    private func tap(_ element: XCUIElement) {
        let ready = NSPredicate(format: "exists == true AND enabled == true AND hittable == true")
        wait(for: [expectation(for: ready, evaluatedWith: element)], timeout: 12)
        element.tap()
    }

    func testDemo() {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "io.monori.app.debug")
        app.launchArguments += ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
        tap(app.buttons["Open demo"])
        XCTAssertTrue(app.staticTexts["Dashboard"].firstMatch.waitForExistence(timeout: 10))
        tap(app.buttons["Add transaction"])
        let amount = app.textFields["Amount"]
        tap(amount)
        amount.typeText("100,50")
        tap(app.buttons["Save"])
        tap(app.buttons["Menu · DEMO"])
        tap(app.links["Transactions"])
        let expense = app.buttons.matching(NSPredicate(format: "label CONTAINS '100.50'")).firstMatch
        XCTAssertTrue(expense.waitForExistence(timeout: 10))
    }
}
