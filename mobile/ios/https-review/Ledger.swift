import XCTest

@MainActor
final class Ledger: XCTestCase {
    // A hosted simulator may take the full URLSession resource deadline plus a UI turn.
    private let responseDeadline: TimeInterval = 60
    let app = XCUIApplication(bundleIdentifier: "io.monori.app.debug")
    func shot(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }
    func tap(_ element: XCUIElement) {
        let ready = NSPredicate(format: "exists == true AND enabled == true AND hittable == true")
        wait(for: [expectation(for: ready, evaluatedWith: element)], timeout: responseDeadline)
        element.tap()
    }
    private func finishInput(_ field: XCUIElement, value: String) {
        let entered = NSPredicate(format: "value == %@", value)
        wait(for: [expectation(for: entered, evaluatedWith: field)], timeout: 15)
        let done = app.buttons["Done"]
        // WebKit can expose a disabled toolbar item even while Connect is hittable.
        // Never block the primary action on an unavailable keyboard accessory.
        if app.keyboards.firstMatch.exists && done.waitForExistence(timeout: 3)
            && done.isEnabled && done.isHittable {
            tap(done)
            XCTAssertTrue(app.keyboards.firstMatch.waitForNonExistence(timeout: responseDeadline))
        }
    }

    private func submitAmount(_ value: String) {
        finishInput(app.textFields["Amount"], value: value)
        let save = app.buttons["Save"]
        // WKWebView keeps moving its visual viewport after the keyboard disappears.
        // Sample actual screen geometry before a single press, never replay a write.
        var previous = CGRect.zero
        var stable = 0
        let deadline = Date().addingTimeInterval(responseDeadline)
        while stable < 2 && Date() < deadline {
            RunLoop.current.run(until: Date().addingTimeInterval(0.4))
            guard save.exists && save.isEnabled && save.isHittable else {
                stable = 0
                continue
            }
            let frame = save.frame
            stable = frame == previous && !frame.isEmpty ? stable + 1 : 0
            previous = frame
        }
        XCTAssertEqual(stable, 2)
        save.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        // Observe the original submission only. Never tap again on a slow runner.
        if !save.waitForNonExistence(timeout: responseDeadline) {
            shot("SaveTimeout")
            add(XCTAttachment(string: app.debugDescription))
            XCTFail("Save still visible after one submission; inspect private XCTest attachments")
        }
    }

    private func connect() {
        let address = app.textFields.firstMatch
        XCTAssertTrue(address.waitForExistence(timeout: responseDeadline))
        let host = "localhost:49241"
        let origin = "https://" + host
        // The lock screen restores the normalized HTTPS origin, not the typed host.
        let restored = address.value as? String == origin
        if !restored && address.value as? String != host {
            tap(address)
            address.typeText(host)
        }
        finishInput(address, value: restored ? origin : host)
        tap(app.buttons["Connect"].firstMatch)
        let alert = app.alerts["Trust this server?"]
        XCTAssertTrue(alert.waitForExistence(timeout: responseDeadline))
        XCTAssertTrue(alert.staticTexts[origin].waitForExistence(timeout: 15))
        tap(alert.buttons["Connect"])
        XCTAssertTrue(alert.waitForNonExistence(timeout: 15))
        XCTAssertTrue(app.buttons["Register"].waitForExistence(timeout: responseDeadline))

    }

    private func credentials(_ username: String, _ secret: String) {
        let email = app.textFields.firstMatch
        tap(email)
        email.typeText(username)
        let password = app.secureTextFields.firstMatch
        tap(password)
        password.typeText(secret)
    }

    private func launch() {
        continueAfterFailure = false
        app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
    }

    func testConnection() {
        launch()
        connect()
        shot("Login")
    }

    func testRegistration() {
        launch()
        let username = "ios\(Int(Date().timeIntervalSince1970))@example.org"
        let secret = UUID().uuidString
        connect()
        shot("Login")
        tap(app.buttons["Register"])
        shot("Register")
        credentials(username, secret)
        tap(app.buttons["Create account"])
        let ready = app.buttons["Menu"].waitForExistence(timeout: responseDeadline)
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
            XCTAssertTrue(app.buttons["Menu"].waitForExistence(timeout: 15))
            shot(page)
        }
        let expense = app.buttons.matching(NSPredicate(format: "label CONTAINS '100.50'")).firstMatch
        tap(expense)
        tap(app.buttons["Edit transaction"])
        shot("Edit")
        let amount = app.textFields["Amount"]
        XCTAssertTrue(amount.waitForExistence(timeout: 15))
        amount.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 5))
        amount.typeText("15,25")
        submitAmount("15,25")
        let changed = app.buttons.matching(NSPredicate(format: "label CONTAINS '15.25'")).firstMatch
        XCTAssertTrue(changed.waitForExistence(timeout: responseDeadline))
        shot("Edited")
        tap(changed)
        tap(app.buttons["Edit transaction"])
        if app.keyboards.firstMatch.exists && app.buttons["Done"].exists { tap(app.buttons["Done"]) }
        let remove = app.buttons["Delete transaction"]
        if !remove.isHittable { app.swipeUp() }
        tap(remove)
        shot("Confirm")
        tap(app.buttons["Delete"])
        XCTAssertTrue(app.buttons["Delete"].waitForNonExistence(timeout: responseDeadline))
        XCTAssertFalse(changed.exists)
        shot("Removed")
        let income = app.buttons.matching(NSPredicate(format: "label CONTAINS '200.01'")).firstMatch
        XCTAssertTrue(income.waitForExistence(timeout: 15))
        let search = app.searchFields.firstMatch
        tap(search)
        search.typeText("missing")
        XCTAssertTrue(income.waitForNonExistence(timeout: 15))
        shot("Filtered")
        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: responseDeadline))
        app.activate()
        XCTAssertTrue(app.buttons["Open demo"].waitForExistence(timeout: responseDeadline))
        XCTAssertFalse(income.exists)
        shot("Locked")
        connect()
        credentials(username, UUID().uuidString)
        tap(app.buttons["Sign in"])
        XCTAssertTrue(app.staticTexts["Sign-in failed. Check your email and password."].waitForExistence(timeout: responseDeadline))
        XCTAssertFalse((app.secureTextFields.firstMatch.value as? String ?? "").contains("•"))
        shot("Denied")
        app.terminate()
        app.launch()
        connect()
        credentials(username, secret)
        tap(app.buttons["Sign in"])
        tap(app.buttons["Menu"])
        tap(app.links["Transactions"])
        XCTAssertTrue(income.waitForExistence(timeout: responseDeadline))
        XCTAssertFalse(changed.exists)
        shot("Restored ledger")
        tap(app.buttons["Menu"])
        tap(app.links["Sign out"])
        XCTAssertTrue(app.buttons["Open demo"].waitForExistence(timeout: responseDeadline))
        connect()
        tap(app.buttons["Register"])
        credentials("other-" + username, UUID().uuidString)
        tap(app.buttons["Create account"])
        tap(app.buttons["Menu"])
        tap(app.links["Transactions"])
        XCTAssertTrue(app.searchFields.firstMatch.waitForExistence(timeout: responseDeadline))
        XCTAssertFalse(income.exists)
        shot("Second account")
        tap(app.buttons["Menu"])
        tap(app.links["Sign out"])
        tap(app.buttons["Open demo"])
        tap(app.buttons["Menu · DEMO"])
        tap(app.links["Transactions"])
        XCTAssertTrue(app.searchFields.firstMatch.waitForExistence(timeout: responseDeadline))
        XCTAssertFalse(income.exists)
        shot("Isolated demo")
    }
}
