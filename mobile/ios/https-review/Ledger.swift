import XCTest

@MainActor
final class Ledger: XCTestCase {
    let app = XCUIApplication(bundleIdentifier: "io.monori.app.debug")
    func shot(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }
    func tap(_ element: XCUIElement) {
        let ready = NSPredicate(format: "exists == true AND enabled == true AND hittable == true")
        wait(for: [expectation(for: ready, evaluatedWith: element)], timeout: 10)
        element.tap()
    }
    private func submitAmount(_ value: String) {
        let amount = app.textFields["Amount"]
        let entered = NSPredicate(format: "value == %@", value)
        wait(for: [expectation(for: entered, evaluatedWith: amount)], timeout: 15)
        if app.keyboards.firstMatch.exists && app.buttons["Done"].exists && app.buttons["Done"].isHittable {
            tap(app.buttons["Done"])
            XCTAssertTrue(app.keyboards.firstMatch.waitForNonExistence(timeout: 10))
        }
        let save = app.buttons["Save"]
        tap(save)
        // Observe the original submission only. Never tap again on a slow runner.
        XCTAssertTrue(save.waitForNonExistence(timeout: 50))
    }

    private func connect() {
        let address = app.textFields.firstMatch
        XCTAssertTrue(address.waitForExistence(timeout: 10))
        if !(address.value as? String ?? "").contains("49241") {
            tap(address)
            address.typeText("localhost:49241")
        }
        tap(app.buttons["Connect"].firstMatch)
        let alert = app.alerts["Trust this server?"]
        XCTAssertTrue(alert.staticTexts["https://localhost:49241"].waitForExistence(timeout: 5))
        tap(alert.buttons["Connect"])
        XCTAssertTrue(app.buttons["Register"].waitForExistence(timeout: 8))

    }

    private func credentials(_ username: String, _ secret: String) {
        let email = app.textFields.firstMatch
        tap(email)
        email.typeText(username)
        let password = app.secureTextFields.firstMatch
        tap(password)
        password.typeText(secret)
    }

    func testRegistration() {
        continueAfterFailure = false
        app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
        let username = "ios\(Int(Date().timeIntervalSince1970))@example.org"
        let secret = UUID().uuidString
        connect()
        shot("Login")
        tap(app.buttons["Register"])
        shot("Register")
        credentials(username, secret)
        tap(app.buttons["Create account"])
        let ready = app.buttons["Menu"].waitForExistence(timeout: 10)
        shot("Account")
        XCTAssertTrue(ready)
        for (kind, value) in [("Expense", "100,50"), ("Income", "200.01")] {
            tap(app.buttons["Add transaction"])
            if kind == "Income" { tap(app.descendants(matching: .any)[kind].firstMatch) }
            let amount = app.textFields["Amount"]
            tap(amount)
            amount.typeText(value)
            submitAmount(value)
        }
        for page in ["Budget", "Accounts", "Rules", "Categories", "Settings", "Transactions"] {
            tap(app.buttons["Menu"])
            tap(app.links[page])
            XCTAssertTrue(app.buttons["Menu"].waitForExistence(timeout: 5))
            shot(page)
        }
        let expense = app.buttons.matching(NSPredicate(format: "label CONTAINS '100.50'")).firstMatch
        tap(expense)
        tap(app.buttons["Edit transaction"])
        shot("Edit")
        let amount = app.textFields["Amount"]
        XCTAssertTrue(amount.waitForExistence(timeout: 5))
        amount.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 5))
        amount.typeText("15,25")
        submitAmount("15,25")
        let changed = app.buttons.matching(NSPredicate(format: "label CONTAINS '15.25'")).firstMatch
        XCTAssertTrue(changed.waitForExistence(timeout: 8))
        shot("Edited")
        tap(changed)
        tap(app.buttons["Edit transaction"])
        if app.keyboards.firstMatch.exists && app.buttons["Done"].exists { tap(app.buttons["Done"]) }
        let remove = app.buttons["Delete transaction"]
        if !remove.isHittable { app.swipeUp() }
        tap(remove)
        shot("Confirm")
        tap(app.buttons["Delete"])
        XCTAssertTrue(app.buttons["Delete"].waitForNonExistence(timeout: 8))
        XCTAssertFalse(changed.exists)
        shot("Removed")
        let income = app.buttons.matching(NSPredicate(format: "label CONTAINS '200.01'")).firstMatch
        XCTAssertTrue(income.waitForExistence(timeout: 5))
        let search = app.searchFields.firstMatch
        tap(search)
        search.typeText("missing")
        XCTAssertTrue(income.waitForNonExistence(timeout: 5))
        shot("Filtered")
        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: 10))
        app.activate()
        XCTAssertTrue(app.buttons["Open demo"].waitForExistence(timeout: 10))
        XCTAssertFalse(income.exists)
        shot("Locked")
        connect()
        credentials(username, UUID().uuidString)
        tap(app.buttons["Sign in"])
        XCTAssertTrue(app.staticTexts["Sign-in failed. Check your email and password."].waitForExistence(timeout: 8))
        XCTAssertFalse((app.secureTextFields.firstMatch.value as? String ?? "").contains("•"))
        shot("Denied")
        app.terminate()
        app.launch()
        connect()
        credentials(username, secret)
        tap(app.buttons["Sign in"])
        tap(app.buttons["Menu"])
        tap(app.links["Transactions"])
        XCTAssertTrue(income.waitForExistence(timeout: 10))
        XCTAssertFalse(changed.exists)
        shot("Restored ledger")
        tap(app.buttons["Menu"])
        tap(app.links["Sign out"])
        XCTAssertTrue(app.buttons["Open demo"].waitForExistence(timeout: 8))
        connect()
        tap(app.buttons["Register"])
        credentials("other-" + username, UUID().uuidString)
        tap(app.buttons["Create account"])
        tap(app.buttons["Menu"])
        tap(app.links["Transactions"])
        XCTAssertTrue(app.searchFields.firstMatch.waitForExistence(timeout: 8))
        XCTAssertFalse(income.exists)
        shot("Second account")
        tap(app.buttons["Menu"])
        tap(app.links["Sign out"])
        tap(app.buttons["Open demo"])
        tap(app.buttons["Menu · DEMO"])
        tap(app.links["Transactions"])
        XCTAssertTrue(app.searchFields.firstMatch.waitForExistence(timeout: 8))
        XCTAssertFalse(income.exists)
        shot("Isolated demo")
    }
}
