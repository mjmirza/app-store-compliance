// Runtime proof for the three flows a code scan cannot run. See docs/RUNTIME-PROOF.md.
//
// 1. Add this file to a UI testing target.
// 2. Set the values in the scheme (Test, Arguments, Environment Variables), or in the shell with TEST_RUNNER_ in front.
// 3. Use a throwaway account. The deletion test deletes it.
//
// A value you leave out makes its test fail, so an unfinished setup never reads as a pass.

import XCTest

final class RuntimeProofTests: XCTestCase {
    private let wait: TimeInterval = 20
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
    /// Run it on a fresh install with a StoreKit configuration or a sandbox account that already owns the product.
    func testRestorePurchases() throws {
        if set("PROOF_RESTORE_NEEDS_LOGIN") { try signIn() }
        let result = try value("PROOF_RESTORED_TEXT")
        XCTAssertFalse(element(result).exists, "\"\(result)\" is on screen before the restore, so it cannot prove one")
        try follow(value("PROOF_RESTORE_PATH"))
        see(result, "The app did not show that the purchase came back")
        proof("restore-purchases")
    }

    /// Apple 4.8. Proves the button is there, can be tapped and opens Apple's own sheet. A person finishes the sign in.
    func testSignInWithApple() throws {
        let label = try value("PROOF_APPLE_BUTTON")
        let button = element(label)
        XCTAssertTrue(button.waitForExistence(timeout: wait), "No \"\(label)\" button on the first screen")
        XCTAssertTrue(button.isHittable, "The Sign in with Apple button is covered or off screen")
        proof("sign-in-with-apple-1-button")
        button.tap()
        XCTAssertTrue(appleSheetOpens(), "Nothing from Apple opened after the tap")
        proof("sign-in-with-apple-2-sheet")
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

    private func see(_ text: String, _ problem: String) {
        let end = Date().addingTimeInterval(wait)
        while !element(text).waitForExistence(timeout: 2), Date() < end { _ = closeSavePassword() }
        XCTAssertTrue(element(text).exists, "\(problem). Waited for \"\(text)\"")
    }

    /// Taps each step of a path such as "Settings > Account > Delete account > Delete".
    private func follow(_ path: String) {
        for step in path.components(separatedBy: ">").map({ $0.trimmingCharacters(in: .whitespaces) }) where !step.isEmpty {
            let target = element(step)
            var swipes = 0
            while !(target.waitForExistence(timeout: swipes == 0 ? 5 : 1) && target.isHittable), swipes < 6 {
                if closeSavePassword() { continue }
                app.swipeUp()
                swipes += 1
            }
            XCTAssertTrue(target.exists && target.isHittable, "Could not reach \"\(step)\" in \"\(path)\"")
            target.tap()
        }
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
        let email = try value("PROOF_EMAIL"), password = try value("PROOF_PASSWORD")
        if set("PROOF_LOGIN_PATH") { try follow(value("PROOF_LOGIN_PATH")) }
        try type(email, into: value("PROOF_EMAIL_FIELD"))
        try type(password, into: value("PROOF_PASSWORD_FIELD"))
        try follow(value("PROOF_LOGIN_BUTTON"))
        if let result {
            see(result, "The deleted account was not refused")
        } else {
            try see(value("PROOF_SIGNED_IN_TEXT"), "The test account could not sign in")
        }
    }

    private func type(_ text: String, into name: String) {
        let field = element(name)
        XCTAssertTrue(field.waitForExistence(timeout: wait), "No field named \"\(name)\"")
        field.tap()
        field.typeText(text)
    }

    /// Apple draws the sheet outside the app, so the app itself never lists it.
    private func appleSheetOpens() -> Bool {
        let sheet = XCUIApplication(bundleIdentifier: "com.apple.AuthKitUIService")
        let alert = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch
        let end = Date().addingTimeInterval(wait)
        while Date() < end {
            if sheet.state == .runningForeground || alert.exists { return true }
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
