// Runtime proof for the three flows a code scan cannot run. See docs/RUNTIME-PROOF.md.
//
// 1. Add this file to a UI testing target.
// 2. Set the values in the scheme (Test, Arguments, Environment Variables), or in the shell with TEST_RUNNER_ in front.
// 3. Use a throwaway account. The deletion test deletes it.
//
// A value you leave out makes its test fail, so an unfinished setup never reads as a pass.

import XCTest

final class RuntimeProofTests: XCTestCase {
    /// Seconds to wait for a result. Raise PROOF_WAIT when the server is slow or a person has to answer a system prompt.
    private let wait = TimeInterval(ProcessInfo.processInfo.environment["PROOF_WAIT"] ?? "") ?? 20
    private var app: XCUIApplication!

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
        app = XCUIApplication()
        app.launch()
    }

    /// Apple 5.1.1(v). Signs in, deletes the account inside the app, then proves the same login no longer works.
    func testAccountDeletion() throws {
        let gone = try value("PROOF_LOGIN_FAILED_TEXT")
        try signIn()
        try follow(value("PROOF_DELETE_PATH"))
        try see(value("PROOF_SIGNED_OUT_TEXT"), "The app did not return to its signed out screen after the deletion")
        proof("account-deletion-1-signed-out")

        app.terminate()
        app.launch()
        try signIn(expecting: gone)
        proof("account-deletion-2-login-refused")
    }

    /// Apple 3.1.1. Taps Restore Purchases and waits for the result the app shows.
    /// The result must come from the tap, so the test fails when it is already on screen before it.
    func testRestorePurchases() throws {
        if set("PROOF_RESTORE_NEEDS_LOGIN") { try signIn() }
        let result = try value("PROOF_RESTORED_TEXT")
        try follow(value("PROOF_RESTORE_PATH")) {
            XCTAssertFalse(self.element(result).waitForExistence(timeout: 3), "\"\(result)\" is on screen before the tap, so it cannot prove the button works")
        }
        see(result, "The app did not show that the purchase came back")
        proof("restore-purchases")
    }

    /// Apple 4.8. Proves the button is there, can be tapped and opens Apple's own sheet. A person finishes the sign in.
    func testSignInWithApple() throws {
        let label = try value("PROOF_APPLE_BUTTON")
        if set("PROOF_LOGIN_PATH"), !element(label).waitForExistence(timeout: 5) { try follow(value("PROOF_LOGIN_PATH")) }
        let button = tappable(label)
        XCTAssertTrue(button.waitForExistence(timeout: wait), "No \"\(label)\" button on the login screen")
        XCTAssertTrue(button.isHittable, "The Sign in with Apple button is covered or off screen")
        XCTAssertFalse(systemAlert.exists, "A system alert is open before the tap. Answer it once, then run the test again")
        proof("sign-in-with-apple-1-button")
        button.tap()
        XCTAssertTrue(appleSheetOpens(), "Nothing from Apple opened after the tap")
        proof("sign-in-with-apple-2-sheet")
        if systemAlert.exists { systemAlert.buttons.firstMatch.tap() }  // or it covers the next test
    }

    // MARK: Helpers

    private func set(_ name: String) -> Bool {
        !(ProcessInfo.processInfo.environment[name] ?? "").isEmpty
    }

    private func value(_ name: String) throws -> String {
        let text = ProcessInfo.processInfo.environment[name] ?? ""
        return try XCTUnwrap(text.isEmpty ? nil : text, "Set \(name), see docs/RUNTIME-PROOF.md")
    }

    /// The first element with this accessibility identifier or visible label.
    private func element(_ name: String) -> XCUIElement {
        app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier == %@ OR label == %@", name, name))
            .firstMatch
    }

    /// The element to tap. A button wins over a title with the same words.
    private func tappable(_ name: String) -> XCUIElement {
        let button = app.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@", name, name)).firstMatch
        return button.exists ? button : element(name)
    }

    /// A text field by its identifier, its label or the grey text inside it.
    private func field(_ name: String) -> XCUIElement {
        let match = NSPredicate(format: "identifier == %@ OR label == %@ OR placeholderValue == %@", name, name, name)
        let places = [app.textFields, app.secureTextFields, app.searchFields, app.textViews].map { $0.matching(match).firstMatch }
        return places.first { $0.exists } ?? places[0]
    }

    private func see(_ text: String, _ problem: String) {
        let end = Date().addingTimeInterval(wait)
        while !element(text).waitForExistence(timeout: 2), Date() < end { _ = closeSavePassword() }
        XCTAssertTrue(element(text).exists, "\(problem). Waited for \"\(text)\"")
    }

    /// Taps each step of a path such as "Settings > Account > Delete account > Delete".
    /// A step such as "Confirm=DELETE" or "Password=$PASSWORD" types into that field instead.
    private func follow(_ path: String, beforeLast check: () -> Void = {}) throws {
        let steps = path.components(separatedBy: ">").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        for (index, step) in steps.enumerated() {
            if let equals = step.firstIndex(of: "=") {
                let text = String(step[step.index(after: equals)...])
                let name = String(step[..<equals])
                scroll { self.field(name) }
                try type(text == "$PASSWORD" ? value("PROOF_PASSWORD") : text, into: name)
                continue
            }
            scroll { self.tappable(step) }
            let target = tappable(step)
            XCTAssertTrue(target.exists && target.isHittable, "Could not reach \"\(step)\" in \"\(path)\"")
            if index == steps.count - 1 { check() }
            target.tap()
        }
    }

    /// Scrolls down until the element can be tapped. Gives up after six swipes, and the caller then fails.
    private func scroll(to target: () -> XCUIElement) {
        for swipe in 0..<6 {
            let end = Date().addingTimeInterval(swipe == 0 ? 5 : 1)
            repeat {
                if target().exists, target().isHittable { return }
                _ = closeSavePassword()
                RunLoop.current.run(until: Date().addingTimeInterval(0.2))
            } while Date() < end
            if !closeKeyboard() { app.swipeUp() }
        }
    }

    /// A keyboard can cover the button under a form. Return closes it, and true means it is gone.
    private func closeKeyboard() -> Bool {
        guard app.keyboards.firstMatch.exists else { return false }
        let done = app.toolbars.buttons.matching(NSPredicate(format: "label IN {'Done', 'Close'}")).firstMatch
        if done.exists { done.tap() } else { app.typeText("\n") }
        return !app.keyboards.firstMatch.waitForExistence(timeout: 1)
    }

    /// iOS covers the app with its own "Save Password?" sheet after a sign in. Set PROOF_NOT_NOW when the device is not in English.
    private func closeSavePassword() -> Bool {
        let name = set("PROOF_NOT_NOW") ? ProcessInfo.processInfo.environment["PROOF_NOT_NOW"]! : "Not Now"
        let places = [app.sheets, app.alerts, XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts]
        for button in places.map({ $0.buttons[name].firstMatch }) where button.exists && button.isHittable {
            button.tap()
            return true
        }
        return false
    }

    private func signIn(expecting result: String? = nil) throws {
        let email = try value("PROOF_EMAIL"), password = try value("PROOF_PASSWORD"), emailField = try value("PROOF_EMAIL_FIELD")
        if set("PROOF_LOGIN_PATH"), !field(emailField).waitForExistence(timeout: 5) { try follow(value("PROOF_LOGIN_PATH")) }
        type(email, into: emailField)
        try type(password, into: value("PROOF_PASSWORD_FIELD"))
        try follow(value("PROOF_LOGIN_BUTTON")) {
            if let result { XCTAssertFalse(self.element(result).exists, "\"\(result)\" is on screen before the login, so it proves nothing") }
        }
        if let result {
            see(result, "The deleted account was not refused")
        } else {
            try see(value("PROOF_SIGNED_IN_TEXT"), "The test account could not sign in")
        }
    }

    /// Replaces what the field holds, then checks what arrived. A wrong login would be refused for the wrong reason.
    private func type(_ text: String, into name: String) {
        let end = Date().addingTimeInterval(wait)
        while !field(name).waitForExistence(timeout: 2), Date() < end { _ = closeSavePassword() }
        let box = field(name)
        XCTAssertTrue(box.exists, "No field named \"\(name)\"")
        box.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.5)).tap()
        let old = box.value as? String ?? ""
        if !old.isEmpty, old != box.placeholderValue {
            box.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: old.count))
        }
        box.typeText(text)
        let now = box.value as? String ?? ""
        let arrived = box.elementType == .secureTextField ? now.count == text.count : now == text
        XCTAssertTrue(arrived, "The field \"\(name)\" does not hold what the test typed")
    }

    private var systemAlert: XCUIElement {
        XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch
    }

    /// Apple draws the sheet outside the app, so the app itself never lists it. Without an Apple Account iOS shows an alert that names it.
    private func appleSheetOpens() -> Bool {
        let sheet = XCUIApplication(bundleIdentifier: "com.apple.AuthKitUIService")
        let end = Date().addingTimeInterval(wait)
        while Date() < end {
            if sheet.state == .runningForeground || (systemAlert.exists && systemAlert.label.contains("Apple")) { return true }
            RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        }
        return false
    }

    /// Keeps a screenshot in the test result, also for a test that passes.
    private func proof(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }
}
