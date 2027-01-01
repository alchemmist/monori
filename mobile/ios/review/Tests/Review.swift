import XCTest
final class Review: XCTestCase {
    @MainActor func testDemo() throws {
        let app = XCUIApplication(bundleIdentifier: "io.monori.app.debug")
        app.launchArguments += ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        continueAfterFailure = false
        app.launch()
        let open = app.buttons["Open demo"].firstMatch
        XCTAssertTrue(open.waitForExistence(timeout: 12))
        XCTAssertTrue(open.wait(for: \.isHittable, toEqual: true, timeout: 10))
        open.tap()
        // A newly booted WebView can expose the button before accepting touches.
        if !open.waitForNonExistence(timeout: 4), open.isHittable, open.isEnabled {
            open.tap()
        }
        let add = app.buttons["Add transaction"].firstMatch
        XCTAssertTrue(add.waitForExistence(timeout: 12))
        XCTAssertTrue(app.staticTexts["Dashboard"].firstMatch.waitForExistence(timeout: 10))
        add.tap()
        let amount = app.textFields.firstMatch
        XCTAssertTrue(amount.waitForExistence(timeout: 5))
        amount.tap()
        amount.typeText("100,50")
        sleep(2)
        app.buttons["Save"].firstMatch.tap()
        sleep(2)
        // iPhone 17 portrait: the demo menu is not exposed as a button in WKWebView.
        let dockY = add.frame.midY / app.frame.height
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.89, dy: dockY)).tap()
        let transactions = app.links["Transactions"].firstMatch
        XCTAssertTrue(transactions.waitForExistence(timeout: 5))
        transactions.tap()
        let expense = app.buttons.matching(NSPredicate(format: "label CONTAINS '100.50'")).firstMatch
        XCTAssertTrue(expense.waitForExistence(timeout: 10))
    }
}
