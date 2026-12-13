import XCTest

final class ConversationUITests: XCTestCase {
    func testDefaultLaunchOffersSupervisorSetupWithoutDisplayingCredential() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launch()

        XCTAssertTrue(app.navigationBars["Mairon chat"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.textFields["supervisor-endpoint"].exists)
        XCTAssertTrue(app.secureTextFields["supervisor-token"].exists)
        XCTAssertTrue(app.textFields["instinct-contact"].exists)
        XCTAssertTrue(app.descendants(matching: .any)["instinct-message"].exists)
        XCTAssertTrue(app.buttons["Save credential in Keychain"].exists)
        XCTAssertTrue(app.staticTexts["live-status"].exists)
        if !app.textFields["supervisor-goal"].exists { app.swipeUp() }
        XCTAssertTrue(app.textFields["supervisor-goal"].exists)
        XCTAssertTrue(app.buttons["Submit to supervisor"].exists)

        let visibleLabels = app.descendants(matching: .any).allElementsBoundByIndex.compactMap(\.label)
        XCTAssertFalse(visibleLabels.contains { $0.localizedCaseInsensitiveContains("authorization: bearer ") })
    }

    private func launch(_ scenario: String) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_FIXTURE_SCENARIO"] = scenario
        app.launch()
        return app
    }

    func testEmptyChatOffersGoalEntry() {
        let app = launch("empty")
        XCTAssertTrue(app.staticTexts["chat-empty"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.textFields["chat-goal"].exists)
        XCTAssertEqual(app.textFields["chat-goal"].placeholderValue, "Fixture goal · local only")
        XCTAssertFalse(app.staticTexts["chat-denied"].exists)
    }

    func testAmbiguousRequestDoesNotSendAndRequiresAttachOrCreate() {
        let app = launch("ambiguity")
        XCTAssertTrue(app.staticTexts["chat-ambiguity"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["chat-attach"].exists)
        XCTAssertTrue(app.buttons["chat-create"].exists)
        XCTAssertFalse(app.buttons["chat-send"].exists)
        app.buttons["chat-attach"].tap()
        XCTAssertTrue(app.staticTexts["chat-work-id"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["chat-ambiguity"].exists)
    }

    func testDeniedChatDoesNotExposeGoalOrWorkControls() {
        let app = launch("denied")
        XCTAssertTrue(app.staticTexts["chat-denied"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.textFields["chat-goal"].exists)
        XCTAssertFalse(app.buttons["chat-send"].exists)
        XCTAssertFalse(app.staticTexts["chat-work-id"].exists)
    }
}
