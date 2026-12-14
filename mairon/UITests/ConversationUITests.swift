import XCTest

final class ConversationUITests: XCTestCase {
    func testDefaultLaunchIsAnInstinctChatAndKeepsWorkInActivity() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launch()

        let composer = app.descendants(matching: .any)["instinct-message"]
        XCTAssertTrue(composer.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["chat-welcome"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["instinct-send"].exists)
        XCTAssertTrue(app.buttons["activity-open"].exists)
        XCTAssertFalse(app.buttons["supervisor-submit"].exists)
        XCTAssertFalse(app.descendants(matching: .any)["supervisor-goal"].exists)
        XCTAssertFalse(app.secureTextFields["supervisor-token"].exists)
        let screenshot = XCTAttachment(screenshot: app.screenshot())
        screenshot.name = "Instinct chat"
        screenshot.lifetime = .keepAlways
        add(screenshot)

        composer.tap()
        composer.typeText("Hello?")
        XCTAssertFalse(app.buttons["supervisor-submit"].exists)
        XCTAssertFalse(app.descendants(matching: .any)["live-status"].exists)

        app.buttons["activity-open"].tap()
        XCTAssertTrue(app.staticTexts["No recent tasks"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.descendants(matching: .any)["supervisor-goal"].exists)
        XCTAssertTrue(app.buttons["supervisor-submit"].exists)
        app.buttons["Done"].tap()

        app.buttons["connection-settings"].tap()
        XCTAssertTrue(app.textFields["supervisor-endpoint"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.secureTextFields["supervisor-token"].exists)
        XCTAssertTrue(app.textFields["instinct-contact"].exists)
        XCTAssertTrue(app.buttons["Save credential in Keychain"].exists)
        app.buttons["Done"].tap()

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
