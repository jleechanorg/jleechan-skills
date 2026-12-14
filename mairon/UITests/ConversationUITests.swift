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

    // MARK: Fixture-backed UI proof. Data comes from MAIRON_UI_FIXTURE_STATE and MAIRON_UI_FIXTURE_LANES; no service is contacted.

    private let reviewSHA = "3f9c2a7e5b1d4c8a9e0f6b2d7a1c5e8f4b3a9d60"

    private func fixtureApp(_ state: String, lanes: Bool = false) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = state
        if lanes { app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1" }
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        return app
    }

    private func snap(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    private func openTab(_ app: XCUIApplication, _ title: String) {
        let button = app.tabBars.firstMatch.buttons[title]
        XCTAssertTrue(button.waitForExistence(timeout: 5))
        button.tap()
    }

    private func label(_ app: XCUIApplication, _ id: String) -> String {
        let element = app.staticTexts[id]
        XCTAssertTrue(element.waitForExistence(timeout: 5), id)
        return element.label
    }

    func testCardsAndHistoryInAllFourStates() {
        let cardID = "review-card-row-example/review#42@" + reviewSHA
        let expected: [(state: String, cards: String, history: String, populated: Bool)] = [
            ("populated", "Showing review cards from the last successful refresh.",
             "Showing recorded review decisions from the last successful refresh.", true),
            ("empty", "No review cards were returned by the last successful refresh.",
             "No recorded review decisions were returned by the last successful refresh.", false),
            ("stale", "Refresh incomplete. Showing the last complete review cards snapshot.",
             "Refresh incomplete. Showing the last complete recorded review decisions snapshot.", true),
            ("offline", "Current review cards are unavailable. Waiting for the paired Mac.",
             "Current recorded review decisions are unavailable. Waiting for the paired Mac.", false)
        ]
        for item in expected {
            let app = fixtureApp(item.state)
            openTab(app, "Cards")
            XCTAssertTrue(label(app, "cards-load-status").hasPrefix(item.cards), item.state)
            XCTAssertEqual(app.buttons[cardID].exists || app.descendants(matching: .any)[cardID].exists, item.populated, item.state)
            snap("cards-" + item.state)
            openTab(app, "History")
            XCTAssertTrue(label(app, "review-history-status").hasPrefix(item.history), item.state)
            snap("history-" + item.state)
            app.terminate()
        }
    }

    func testQueueCountsOnlyExplicitHumanDecisions() {
        let app = fixtureApp("populated")
        let header = app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "Needs your decision (1)")).firstMatch
        XCTAssertTrue(header.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "Needs your decision (2)")).firstMatch.exists)
        snap("queue-populated")
    }

    func testTrackedTileOpensListInPopulatedAndEmptyStates() {
        for state in ["populated", "empty", "offline", "stale"] {
            let app = fixtureApp(state)
            let tile = app.buttons["tracked-work-tile"]
            XCTAssertTrue(tile.waitForExistence(timeout: 5), state)
            tile.tap()
            XCTAssertTrue(app.navigationBars["Tracked work"].waitForExistence(timeout: 5), state)
            let status = label(app, "tracked-work-status")
            let rows = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "tracked-work-row-"))
            switch state {
            case "populated": XCTAssertGreaterThanOrEqual(rows.count, 3)
            case "empty": XCTAssertEqual(rows.count, 0); XCTAssertTrue(status.contains("No supervisor-tracked"), status)
            case "stale": XCTAssertGreaterThanOrEqual(rows.count, 3)
            default: XCTAssertEqual(rows.count, 0)
            }
            snap("tracked-" + state)
            app.terminate()
        }
    }

    func testReviewCardBindsLinkEvidenceAndDecisionToHeadSHA() {
        let app = fixtureApp("populated")
        openTab(app, "Cards")
        let row = app.descendants(matching: .any)["review-card-row-example/review#42@" + reviewSHA].firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        row.tap()
        XCTAssertEqual(label(app, "review-card-revision"), reviewSHA)
        XCTAssertTrue(app.links["example/review #42"].exists || app.buttons["example/review #42"].exists)
        XCTAssertTrue(app.staticTexts["Unit tests passed at this revision"].exists)
        XCTAssertTrue(app.buttons["Approve this revision"].exists)
        XCTAssertTrue(app.buttons["Request changes"].exists)
        snap("review-card-detail")
        app.navigationBars.buttons.firstMatch.tap()
        let readOnly = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "review-card-row-example/review#43@")).firstMatch
        readOnly.tap()
        XCTAssertTrue(app.staticTexts["No decision available for this revision."].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Approve this revision"].exists)
    }

    func testStartTrackedTaskWorkerSelectionAndStatus() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        app.buttons["start-tracked-task"].tap()
        let worker = app.buttons["Worker"].firstMatch
        XCTAssertTrue(worker.waitForExistence(timeout: 5))
        worker.tap()
        app.buttons["Mac"].firstMatch.tap()
        let goal = app.descendants(matching: .any)["supervisor-goal"].firstMatch
        goal.tap()
        goal.typeText("Synthetic tracked request")
        let submit = app.buttons["supervisor-submit"]
        XCTAssertTrue(submit.isEnabled)
        snap("tracked-task-form")
        submit.tap()
        XCTAssertTrue(label(app, "supervisor-submit-status").contains("HTTPS origin"))
    }

    private func openPlus(_ app: XCUIApplication) {
        let plus = app.buttons["attachment-add"]
        XCTAssertTrue(plus.waitForExistence(timeout: 8))
        plus.tap()
    }

    private func chooseLane(_ app: XCUIApplication, _ name: String) {
        app.buttons["lane-recipient-header"].tap()
        let target = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
        XCTAssertTrue(target.waitForExistence(timeout: 5))
        target.tap()
    }

    func testAttachmentMenuRowsAndCameraAvailability() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        openPlus(app)
        for id in ["attachment-camera", "attachment-photos", "attachment-files"] {
            XCTAssertTrue(app.buttons[id].waitForExistence(timeout: 5), id)
        }
        XCTAssertTrue(app.buttons["attachment-photos"].isEnabled)
        XCTAssertTrue(app.buttons["attachment-files"].isEnabled)
        // The simulator has no camera, so the row must be present but not actionable.
        XCTAssertFalse(app.buttons["attachment-camera"].isEnabled)
        snap("attachment-menu")
    }

    func testPhotosMultiSelectPreviewRemoveAndSendOnce() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        openPlus(app)
        app.buttons["attachment-photos"].tap()
        let picker = app.otherElements["PHPickerViewController"]
        XCTAssertTrue(picker.waitForExistence(timeout: 10))
        let cells = picker.cells
        XCTAssertTrue(cells.firstMatch.waitForExistence(timeout: 10))
        XCTAssertGreaterThanOrEqual(cells.count, 3)
        for index in 0..<3 { cells.element(boundBy: index).tap() }
        snap("photos-picker-multiselect")
        let addButton = picker.buttons["Add"].exists ? picker.buttons["Add"] : app.buttons["Add"]
        addButton.tap()
        let previews = app.descendants(matching: .any)["attachment-previews"].firstMatch
        XCTAssertTrue(previews.waitForExistence(timeout: 15))
        let removes = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "attachment-remove-"))
        XCTAssertTrue(removes.firstMatch.waitForExistence(timeout: 10))
        XCTAssertEqual(removes.count, 3)
        snap("attachment-previews")
        removes.firstMatch.tap()
        XCTAssertEqual(removes.count, 2)
        app.buttons["lane-send"].tap()
        XCTAssertTrue(app.staticTexts["2 attachments"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "2 attachments")).count, 1)
        XCTAssertEqual(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "attachment-remove-")).count, 0)
        snap("attachment-sent-once")
    }

    func testSingleAttachmentDestinationShowsLimitMessage() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        chooseLane(app, "Mac orchestrator")
        XCTAssertTrue(app.staticTexts["One attachment per message."].waitForExistence(timeout: 5))
        snap("attachment-limit-single")
        chooseLane(app, "Instinct")
        XCTAssertFalse(app.staticTexts["One attachment per message."].exists)
    }

    func testThreadsStayIsolatedWhenSwitchingRecipients() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 8))
        input.tap()
        input.typeText("alpha thread only")
        app.buttons["lane-send"].tap()
        XCTAssertTrue(app.staticTexts["alpha thread only"].waitForExistence(timeout: 5))
        chooseLane(app, "Mac orchestrator")
        XCTAssertTrue(app.descendants(matching: .any)["lane-empty-thread"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["alpha thread only"].exists)
        snap("thread-mac-empty")
        chooseLane(app, "Instinct")
        XCTAssertTrue(app.staticTexts["alpha thread only"].waitForExistence(timeout: 5))
        snap("thread-instinct-restored")
        chooseLane(app, "Linux orchestrator")
        XCTAssertTrue(app.descendants(matching: .any)["lane-offline"].waitForExistence(timeout: 5))
    }
}
