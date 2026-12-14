import XCTest

final class ConversationUITests: XCTestCase {
    func testOperatingWorkspace() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launch()
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 12))
        if !tabs.buttons["Queue"].isSelected { tabs.buttons["Queue"].tap() }
        XCTAssertTrue(tabs.buttons["Queue"].isSelected)
        XCTAssertFalse(app.buttons["supervisor-submit"].exists)
        XCTAssertTrue(app.staticTexts["supervisor-queue-state"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["new-work"].exists)
        XCTAssertEqual(tabs.buttons.count, 4)
        let trackedTile = app.buttons["tracked-work-tile"]
        XCTAssertTrue(trackedTile.waitForExistence(timeout: 5))
        trackedTile.tap()
        XCTAssertTrue(app.navigationBars["Tracked work"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["tracked-work-status"].exists)
        XCTAssertTrue(app.buttons["refresh-tracked-work"].exists)
        app.navigationBars.buttons.firstMatch.tap()
        app.descendants(matching: .any)["catch-up"].firstMatch.tap()
        XCTAssertTrue(app.navigationBars["Catch up"].waitForExistence(timeout: 5))
        app.navigationBars.buttons.firstMatch.tap()
        for title in ["Cards", "Chat", "History", "Queue"] {
            let button = tabs.buttons[title]
            XCTAssertTrue(button.waitForExistence(timeout: 5))
            button.tap()
            XCTAssertTrue(button.isSelected)
            if title == "Chat" {
                XCTAssertTrue(app.buttons["lane-recipient-header"].waitForExistence(timeout: 6))
                XCTAssertFalse(app.buttons["supervisor-submit"].exists)
                XCTAssertFalse(app.buttons["Request stop"].exists)
                let input = app.descendants(matching: .any)["lane-composer"].firstMatch
                if input.waitForExistence(timeout: 5), input.isEnabled {
                    let marker = "Unsent draft for switching"
                    if (input.value as? String ?? "") == "" || (input.value as? String ?? "").hasPrefix("Message ") || (input.value as? String) == "iMessage" {
                        input.tap()
                        input.typeText(marker)
                        app.buttons["lane-recipient-header"].tap()
                        let mac = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Mac orchestrator")).firstMatch
                        if mac.waitForExistence(timeout: 4) {
                            mac.tap()
                            XCTAssertFalse((input.value as? String ?? "").contains(marker))
                            app.buttons["lane-recipient-header"].tap()
                            app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Instinct")).firstMatch.tap()
                            XCTAssertEqual(input.value as? String, marker)
                            input.tap()
                            input.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: marker.count))
                        } else { app.buttons["Cancel"].tap() }
                    }
                }
            }
            if title == "Cards" {
                XCTAssertTrue(app.staticTexts["cards-load-status"].waitForExistence(timeout: 5))
            }
            if title == "History" {
                XCTAssertTrue(app.staticTexts["review-history-status"].waitForExistence(timeout: 5))
            }
            let shot = XCTAttachment(screenshot: app.screenshot())
            shot.name = title
            shot.lifetime = .keepAlways
            add(shot)
        }
        tabs.buttons["Chat"].tap()
        let taskEntry = app.buttons["start-tracked-task"]
        XCTAssertTrue(taskEntry.waitForExistence(timeout: 5))
        taskEntry.tap()
        let goal = app.descendants(matching: .any)["supervisor-goal"]
        XCTAssertTrue(goal.waitForExistence(timeout: 5))
        goal.tap()
        goal.typeText("Synthetic tracked request")
        let submit = app.buttons["supervisor-submit"]
        XCTAssertTrue(submit.waitForExistence(timeout: 5))
        XCTAssertTrue(submit.isEnabled)
        XCTAssertTrue(app.staticTexts["supervisor-submit-status"].waitForExistence(timeout: 5))
        app.buttons["Done"].tap()
        XCTAssertTrue(tabs.buttons["Chat"].isSelected)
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
