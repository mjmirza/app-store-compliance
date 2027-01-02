# Runtime proof. Account deletion, Restore Purchases, Sign in with Apple

<!-- freshness: 60d -->

A code scan can find a delete button. It cannot tap it. These free flows run your real app on a simulator or a test device and prove three things reviewers try by hand. Copy them into your project, set a few names, and run them on the build you submit.

| Flow | Apple rule | It passes only when |
|---|---|---|
| Account deletion | 5.1.1(v), also Google Play's account deletion policy | The deletion is done inside the app, the app returns to its signed out screen, and the same login is then refused |
| Restore Purchases | 3.1.1 | The purchase is not on screen before the tap on the restore button, and is after it |
| Sign in with Apple | 4.8 | The button is on the login screen, can be tapped, and opens Apple's own sheet. The Maestro flow only takes a picture after the tap |

The account deletion flow signs in a second time on purpose. An app that only signs the user out looks the same as one that deletes the account, until the old login is tried again.

## Pick one

| | XCUITest | Maestro |
|---|---|---|
| File | [RuntimeProofTests.swift](../templates/runtime-proof/RuntimeProofTests.swift) | [three YAML files](../templates/runtime-proof/maestro/) |
| Runs on | iOS | iOS simulator and Android |
| Needs | Xcode | [Maestro](https://docs.maestro.dev), which is free and open source, and Java |
| How far we tested it | Run on an iOS 27.2 simulator against a small sample app. Each flow passed on a working app and failed on a broken one | Run with Maestro 2.14.0 on an iOS 27.2 simulator against the same kind of sample app. Each flow passed on a working app and failed on a broken one. Not run on Android yet |

## XCUITest

1. In Xcode add a UI Testing Bundle target if you have none, and add `RuntimeProofTests.swift` to it.
2. Create a throwaway account. The deletion flow deletes it, so make a new one for each run.
3. Set the values below in the scheme under Test, Arguments, Environment Variables. From the shell, put `TEST_RUNNER_` in front of each name.
4. Erase the simulator, because a deleted app can leave its login in the keychain. Then run one test at a time. The deletion test uses up the account, so a restore test that needs a login wants another one.

With a test plan, set the values in the plan under Configurations, Environment Variables. A scheme or plan you share holds the password you type into it, so keep that one out of git.

```
export TEST_RUNNER_PROOF_EMAIL="throwaway@example.com" TEST_RUNNER_PROOF_PASSWORD="the test password"
xcodebuild test -scheme YourApp -destination 'platform=iOS Simulator,name=iPhone 17' \
  -only-testing:YourAppUITests/RuntimeProofTests/testAccountDeletion
```

A name is the accessibility identifier of the element, its label, or the grey text inside a field.

A step in a path is a tap. A step with `=` types instead. `Type DELETE=DELETE` types DELETE into the field named Type DELETE, and `Password=$PASSWORD` types the test password when the app asks for it again.

| Value | What to put in it | Needed for |
|---|---|---|
| `PROOF_EMAIL`, `PROOF_PASSWORD` | The throwaway account | Deletion, and Restore behind a login |
| `PROOF_EMAIL_FIELD`, `PROOF_PASSWORD_FIELD`, `PROOF_LOGIN_BUTTON` | The names of the two fields and the button | Deletion, and Restore behind a login |
| `PROOF_LOGIN_PATH` | The taps to the login screen, if it is not the first one, such as `Get started > Log in` | Optional |
| `PROOF_SIGNED_IN_TEXT` | A text only a signed in user sees | Deletion, and Restore behind a login |
| `PROOF_DELETE_PATH` | Every tap, such as `Settings > Account > Delete account > Delete` | Deletion |
| `PROOF_SIGNED_OUT_TEXT` | A text only the signed out screen shows | Deletion |
| `PROOF_LOGIN_FAILED_TEXT` | The message for a login that does not exist | Deletion |
| `PROOF_RESTORE_PATH` | The taps to the restore button, such as `Settings > Restore Purchases` | Restore |
| `PROOF_RESTORED_TEXT` | A text that shows only while the purchase is active | Restore |
| `PROOF_RESTORE_NEEDS_LOGIN` | `1` when the restore button sits behind a login | Optional |
| `PROOF_APPLE_BUTTON` | The name of the Sign in with Apple button | Sign in with Apple |
| `PROOF_WAIT` | Seconds to wait for a result, 20 if you leave it out | Optional |
| `PROOF_NOT_NOW` | The button that closes the system's Save Password sheet, when the device is not in English | Optional |

A value you leave out makes its test fail and names the value, so an unfinished setup never reads as a pass. Each test keeps one or two screenshots of its key moments in the test result, also when it passes.

Restore needs something to restore. Use a device signed in with a sandbox Apple Account that already owns the product. iOS can ask for that account's password after the tap, so raise `PROOF_WAIT` and type it in yourself.

An app with StoreKit 2 often has the purchase back right after the launch. The test then fails and says the text was on screen before the tap, because it cannot prove the button works. Check that button by hand.

The XCUITest does not handle a login in a browser, a one-time code, or an app that creates an account on login. An app that deletes the account some days later fails the deletion test, although Apple accepts a reasonable delay. Write such a case in your review notes.

## Maestro

1. Create a throwaway account. The deletion flow really deletes it, so never use your own or a customer's account. Make a new one for each run.
2. Copy the three files from `templates/runtime-proof/maestro/` and change every line marked `EDIT`.
3. Use a simulator, an emulator or a spare test device. `clearKeychain` empties the whole iOS keychain of that device.
4. Run one flow at a time.

```
maestro test -e APP_ID=com.example.app -e EMAIL=throwaway@example.com -e PASSWORD=the-test-password account-deletion.yaml
```

On the iOS simulator, Password AutoFill can get in the way of typing into a password field. If the password stays empty, turn AutoFill off in the simulator's Settings. The Sign in with Apple flow takes a screenshot after the tap and does not read Apple's sheet, so look at the picture or use the XCUITest.

## Write the result down

Copy [the readiness template](../templates/app-review-readiness.json) to `.app-review-readiness.json` in your app folder if you have none, and set these on the day you ran the flows.

- `account_deletion_device_test` to `pass` only when the deletion flow passed on a real device and you checked in your backend that the account, its sessions and its data are gone, except what you tell users you keep. The flow alone is not enough. A `fail` blocks the submit.
- `iap_reachable_by_reviewer` stays a check for a person. The restore flow does not prove a reviewer can find the purchase.

## What these flows do not prove

- That the account is deleted and not only switched off. Both refuse the login. Check it in your backend.
- That the data is gone from your servers, your backups and your SDK vendors. Check that in your backend.
- That Sign in with Apple finishes. A person signs in once on a real device. Deleting such an account must also revoke its token, see [Apple's note on revoking tokens](https://developer.apple.com/documentation/technotes/tn3194-handling-account-deletions-and-revoking-tokens-for-sign-in-with-apple).
- That the web deletion page Google Play asks for works. Open its address in a browser with the app removed.
- Anything about a build you did not run. Run them again on the build you submit.
