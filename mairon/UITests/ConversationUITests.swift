import XCTest
import CryptoKit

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
        XCTAssertTrue(app.buttons["new-work"].exists)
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
        XCTAssertFalse(app.buttons["start-tracked-task"].exists)
        XCTAssertFalse(app.buttons["Check"].exists)
        tabs.buttons["Queue"].tap()
        let taskEntry = app.buttons["new-work"]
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
        XCTAssertTrue(tabs.buttons["Queue"].isSelected)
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

    private func fixtureApp(_ state: String, lanes: Bool = false, chatLinks: Bool = false, thread: Bool = false, uncertainTurn: Bool = false, extraEnv: [String: String] = [:]) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        for (k, v) in extraEnv { app.launchEnvironment[k] = v }
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = state
        if lanes { app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1" }
        if chatLinks { app.launchEnvironment["MAIRON_UI_FIXTURE_CHAT_LINKS"] = "1" }
        if thread { app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = uncertainTurn ? "uncertain" : "1" }
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        return app
    }

    private let attentionFixtureSession = "11111111-1111-4111-8111-111111111111"

    private func attentionFixtureTapID() -> String {
        let binding = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"
        let route = "https://ui-fixture-\(attentionFixtureSession).invalid|mac"
        let turn = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        let digestInput = "\(binding)|reply|\(route)|fixture-offlane-reply|\(turn)"
        var bytes = Array(SHA256.hash(data: Data(digestInput.utf8)).prefix(16))
        bytes[6] = (bytes[6] & 0x0f) | 0x50
        bytes[8] = (bytes[8] & 0x3f) | 0x80
        return UUID(uuid: (bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
                           bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]))
            .uuidString
    }

    private func attentionFixture(coldTap: Bool = false, denied: Bool = false,
                                  thread: String? = nil, delayed: Bool = false,
                                  immediatePresentation: Bool = false,
                                  alertsEnabled: Bool = false,
                                  freshDecision: Bool = false,
                                  laneReply: Bool = true, state: String = "empty",
                                  tapID: String? = nil) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = state
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION"] = "1"
        if laneReply { app.launchEnvironment["MAIRON_UI_FIXTURE_LANE_REPLY"] = "1" }
        app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_FRESH_REPLY"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_SESSION"] = attentionFixtureSession
        if denied { app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_DENIED"] = "1" }
        if immediatePresentation { app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_IMMEDIATE_PRESENT"] = "1" }
        if alertsEnabled { app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_ALERTS"] = "1" }
        if freshDecision { app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_FRESH_DECISION"] = "1" }
        if let thread { app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = thread }
        if delayed { app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_DELAYED"] = "1" }
        if coldTap {
            app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_ALERTS"] = "1"
            app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_COLD_TAP"] = "1"
            app.launchEnvironment["MAIRON_UI_FIXTURE_COLD_TAP_ID"] = tapID ?? attentionFixtureTapID()
        }
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        return app
    }

    func testOffLaneReplyStaysUnreadUntilItsRowIsVisible() {
        let app = attentionFixture()
        openTab(app, "Chat")
        let chatTab = app.tabBars.buttons["Chat"]
        XCTAssertEqual(chatTab.value as? String, "1 unread")
        XCTAssertFalse(app.staticTexts["Synthetic off-lane reply"].exists,
                       "opening Chat while another destination is selected must not mark its reply read")
        snap("attention-offlane-unread")

        chooseLane(app, "Mac orchestrator")
        XCTAssertTrue(app.staticTexts["Synthetic off-lane reply"].waitForExistence(timeout: 8))
        let read = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "0 unread"),
                                             object: chatTab)
        XCTAssertEqual(XCTWaiter.wait(for: [read], timeout: 8), .completed,
                       "the exact visible reply row should clear its local unread count")
        snap("attention-offlane-read")
    }

    func testColdStartTapWaitsForAuthorizedOffLaneSnapshot() {
        let app = attentionFixture(coldTap: true)
        let reply = app.staticTexts["Synthetic off-lane reply"]
        XCTAssertTrue(reply.waitForExistence(timeout: 12))
        XCTAssertEqual(app.staticTexts["lane-recipient"].label, "Mac orchestrator")
        XCTAssertEqual(app.tabBars.buttons["Chat"].value as? String, "0 unread")
        XCTAssertEqual(app.alerts.count, 0, "synthetic UI coverage must never show a system permission or alert dialog")
        snap("attention-cold-tap-routed")
    }

    func testForegroundNotificationCallbackSeesCurrentTargetBeforeSchedule() {
        let app = attentionFixture(coldTap: true, immediatePresentation: true)
        openTab(app, "Queue")
        let result = app.staticTexts["attention-fixture-presentation-result"]
        XCTAssertTrue(result.waitForExistence(timeout: 12))
        let presented = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == %@", "presented"),
                                                  object: result)
        XCTAssertEqual(XCTWaiter.wait(for: [presented], timeout: 8), .completed,
                       "the fake platform invokes the same foreground policy from inside schedule()")
        XCTAssertEqual(app.alerts.count, 0, "the fixture must never call the OS notification center")
    }

    func testForegroundDecisionCallbackSeesCurrentTargetBeforeSchedule() {
        let app = attentionFixture(immediatePresentation: true, alertsEnabled: true, freshDecision: true,
                                   laneReply: false, state: "populated")
        openTab(app, "Queue")
        let result = app.staticTexts["attention-fixture-presentation-result"]
        XCTAssertTrue(result.waitForExistence(timeout: 12))
        let presented = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == %@", "presented"),
                                                  object: result)
        XCTAssertEqual(XCTWaiter.wait(for: [presented], timeout: 8), .completed,
                       "the fake platform must see the exact current decision before scheduling")
        XCTAssertEqual(app.alerts.count, 0, "the fixture must never call the OS notification center")
    }

    func testUnknownColdStartTapBecomesUnavailableAfterSnapshots() {
        let app = attentionFixture(coldTap: true, thread: "attention", tapID: "cccccccc-cccc-4ccc-8ccc-cccccccccccc")
        let unavailable = app.staticTexts["attention-tap-status"]
        XCTAssertTrue(unavailable.waitForExistence(timeout: 12))
        XCTAssertEqual(app.staticTexts["lane-recipient"].label, "Instinct",
                       "an unknown opaque ID must not navigate to a cached row")
        XCTAssertEqual(app.alerts.count, 0)
        snap("attention-unknown-tap-unavailable")
    }

    func testColdStartTapBecomesUnavailableWhenChatRefreshFails() {
        let app = attentionFixture(coldTap: true, thread: "attention-offline",
                                   tapID: "dddddddd-dddd-4ddd-8ddd-dddddddddddd")
        let unavailable = app.staticTexts["attention-tap-status"]
        XCTAssertTrue(unavailable.waitForExistence(timeout: 12),
                      "a failed route refresh must finish the pending tap without a timer")
        XCTAssertEqual(app.staticTexts["lane-recipient"].label, "Instinct")
        XCTAssertEqual(app.alerts.count, 0)
        snap("attention-offline-tap-unavailable")
    }

    func testFreshThreadReplyCountsWhileChatTabIsHidden() {
        let app = attentionFixture(thread: "attention", delayed: true, laneReply: false, state: "empty")
        openTab(app, "Chat")
        XCTAssertTrue(app.buttons["lane-recipient-header"].waitForExistence(timeout: 8))
        XCTAssertTrue(app.staticTexts["Previously synced reply"].waitForExistence(timeout: 8))
        openTab(app, "Queue")
        let threadState = app.staticTexts["attention-fixture-thread-state"]
        XCTAssertTrue(threadState.waitForExistence(timeout: 5))
        let waiting = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == %@", "waiting"),
                                                object: threadState)
        XCTAssertEqual(XCTWaiter.wait(for: [waiting], timeout: 8), .completed,
                       "the existing after-page poll must be awaiting its synthetic release on Queue")
        let releaseReply = app.buttons["attention-fixture-release"]
        XCTAssertTrue(releaseReply.waitForExistence(timeout: 5))
        releaseReply.tap()
        let accounted = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == %@", "accounted"),
                                                  object: threadState)
        XCTAssertEqual(XCTWaiter.wait(for: [accounted], timeout: 8), .completed,
                       "thread snapshot must reach the attention reducer while Chat is hidden; state=\(threadState.label)")
        let chatTab = app.tabBars.buttons["Chat"]
        let unread = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "1 unread"),
                                               object: chatTab)
        XCTAssertEqual(XCTWaiter.wait(for: [unread], timeout: 8), .completed,
                       "fresh attention accounting must run while the Chat tab is hidden")
        XCTAssertTrue(app.tabBars.buttons["Queue"].isSelected)
        snap("attention-thread-reply-on-queue")
    }

    func testRestartedThreadCursorCountsTwoArrivalsAsNew() {
        let restartSession = "22222222-2222-4222-8222-222222222222"
        func launchRestartFixture(expectPersistedCursor: Bool) -> XCUIApplication {
            let app = XCUIApplication()
            app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "empty"
            app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
            app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION"] = "1"
            app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_DELAYED"] = "1"
            app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_TWO_REPLIES"] = "1"
            app.launchEnvironment["MAIRON_UI_FIXTURE_SESSION"] = restartSession
            app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = "attention-restart"
            app.launchEnvironment["MAIRON_UI_FIXTURE_ATTENTION_EXPECT_AFTER_CURSOR"] = expectPersistedCursor ? "1" : "0"
            app.launch()
            XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
            return app
        }

        let firstLaunch = launchRestartFixture(expectPersistedCursor: false)
        XCTAssertTrue(firstLaunch.staticTexts["Previously synced reply"].waitForExistence(timeout: 10))
        openTab(firstLaunch, "Queue")
        let firstState = firstLaunch.staticTexts["attention-fixture-thread-state"]
        XCTAssertTrue(firstState.waitForExistence(timeout: 5))
        let firstCursor = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "label == %@", "waiting-after-persisted-cursor"), object: firstState
        )
        XCTAssertEqual(XCTWaiter.wait(for: [firstCursor], timeout: 8), .completed)
        firstLaunch.terminate()

        let secondLaunch = launchRestartFixture(expectPersistedCursor: true)
        openTab(secondLaunch, "Queue")
        let secondState = secondLaunch.staticTexts["attention-fixture-thread-state"]
        XCTAssertTrue(secondState.waitForExistence(timeout: 5))
        let restoredCursor = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "label == %@", "waiting-after-persisted-cursor"), object: secondState
        )
        XCTAssertEqual(XCTWaiter.wait(for: [restoredCursor], timeout: 8), .completed,
                       "restart must continue from the verified pairing/revision cursor instead of fetching newest")
        secondLaunch.buttons["attention-fixture-release"].tap()
        let accounted = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "label == %@", "accounted"), object: secondState
        )
        XCTAssertEqual(XCTWaiter.wait(for: [accounted], timeout: 8), .completed)
        let chatTab = secondLaunch.tabBars.buttons["Chat"]
        let twoUnread = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "2 unread"),
                                                  object: chatTab)
        XCTAssertEqual(XCTWaiter.wait(for: [twoUnread], timeout: 8), .completed,
                       "both replies after the restored cursor must stay fresh while Chat is hidden")
        XCTAssertTrue(secondLaunch.tabBars.buttons["Queue"].isSelected)
        snap("attention-restart-two-new-replies")
    }

    func testDeniedSystemAlertsKeepUnreadAndExposeSettingsRecovery() {
        let app = attentionFixture(denied: true)
        openTab(app, "Chat")
        let chatTab = app.tabBars.buttons["Chat"]
        XCTAssertEqual(chatTab.value as? String, "1 unread")
        openTab(app, "Queue")
        app.buttons["connection-settings"].tap()

        let alerts = app.switches["attention-alerts-opt-in"]
        XCTAssertTrue(alerts.waitForExistence(timeout: 5))
        XCTAssertTrue(alerts.isEnabled, "the paired fixture binding must enable the opt-in")
        let switchControl = alerts.switches.firstMatch
        XCTAssertTrue(switchControl.waitForExistence(timeout: 5))
        XCTAssertTrue(switchControl.isHittable, "tap the rendered switch control, not its containing row")
        XCTAssertEqual(switchControl.value as? String, "0")
        switchControl.tap()
        let optedIn = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "1"),
                                                object: switchControl)
        XCTAssertEqual(XCTWaiter.wait(for: [optedIn], timeout: 5), .completed,
                       "the Settings toggle must persist the user's choice before permission status is read")
        XCTAssertTrue(app.staticTexts["attention-permission-status"].waitForExistence(timeout: 5),
                      "the denied authorization state should be visible before Settings is reopened")
        app.buttons["Done"].tap()
        app.buttons["connection-settings"].tap()
        let reopenedAlerts = app.switches["attention-alerts-opt-in"]
        XCTAssertTrue(reopenedAlerts.waitForExistence(timeout: 5))
        XCTAssertEqual(reopenedAlerts.switches.firstMatch.value as? String, "1",
                       "the opted-in state must survive dismissing and reopening Settings")
        XCTAssertTrue(app.staticTexts["attention-permission-status"].waitForExistence(timeout: 5))
        let systemSettings = app.descendants(matching: .any)["attention-system-settings"]
        let settingsLinkExists = systemSettings.waitForExistence(timeout: 5)
        snap("attention-denied-settings")
        XCTAssertTrue(settingsLinkExists, "the native Settings recovery link should be present without opening it")
        XCTAssertTrue(systemSettings.isHittable)
        XCTAssertEqual(chatTab.value as? String, "1 unread", "denied OS permission must preserve in-app unread state")
        XCTAssertEqual(app.alerts.count, 0, "the injected denied adapter cannot open a system prompt")
    }

    private func snap(_ name: String) {
        let screenshot = XCUIScreen.main.screenshot()
        let shot = XCTAttachment(screenshot: screenshot)
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
        if let dir = ProcessInfo.processInfo.environment["MAIRON_SHOT_DIR"] {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? screenshot.pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name + ".png"))
        }
    }

    private func dump(_ app: XCUIApplication, _ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["MAIRON_SHOT_DIR"] else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? app.debugDescription.write(toFile: dir + "/" + name + ".txt", atomically: true, encoding: .utf8)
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

    func testChatIsFirstAndSelectedOnLaunch() {
        let app = fixtureApp("populated", lanes: true)
        let tabs = app.tabBars.firstMatch.buttons
        XCTAssertEqual(tabs.allElementsBoundByIndex.map(\.label), ["Chat", "Queue", "Cards", "History"])
        XCTAssertTrue(tabs["Chat"].isSelected)
        XCTAssertTrue(app.buttons["lane-recipient-header"].waitForExistence(timeout: 5))
        snap("chat-first-launch")
        openTab(app, "Queue")
        XCTAssertTrue(tabs["Queue"].isSelected)
        app.terminate()
        app.launch()
        XCTAssertTrue(tabs["Chat"].waitForExistence(timeout: 10))
        XCTAssertTrue(tabs["Chat"].isSelected)
    }

    func testQueueCountsOnlyExplicitHumanDecisions() {
        let app = fixtureApp("populated")
        openTab(app, "Queue")
        let header = app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "Needs your decision (1)")).firstMatch
        XCTAssertTrue(header.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "Needs your decision (2)")).firstMatch.exists)
        snap("queue-populated")
    }

    func testTrackedTileOpensListInPopulatedAndEmptyStates() {
        for state in ["populated", "empty", "offline", "stale"] {
            let app = fixtureApp(state)
            openTab(app, "Queue")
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

    func testChatRendersSyntheticMessageAndReplyLinks() {
        let app = fixtureApp("populated", lanes: true, chatLinks: true)
        openTab(app, "Chat")
        let sent = app.buttons["https://example.invalid/message"].firstMatch
        let reply = app.buttons["https://example.invalid/reply"].firstMatch
        XCTAssertTrue(sent.waitForExistence(timeout: 5))
        XCTAssertTrue(reply.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["file:///tmp/demo"].exists)
        let receipt = app.staticTexts["chat-link-open-receipt"]
        XCTAssertEqual(receipt.label, "No link opened")
        reply.tap()
        let opened = NSPredicate(format: "label == %@", "https://example.invalid/reply")
        expectation(for: opened, evaluatedWith: receipt)
        waitForExpectations(timeout: 5)
        snap("chat-tappable-links")
    }

    func testSyncedChatLinkOpensOnlyWhenTapped() {
        let app = fixtureApp("populated", lanes: true, chatLinks: true, thread: true)
        openTab(app, "Chat")
        let syncedRow = app.descendants(matching: .any)["thread-item-fx-link-reply"].firstMatch
        let reply = syncedRow.buttons["https://example.invalid/reply"].firstMatch
        XCTAssertTrue(reply.waitForExistence(timeout: 10))
        let truncated = app.staticTexts["Truncated https://example.invalid/truncated"].firstMatch
        XCTAssertTrue(truncated.exists)
        XCTAssertFalse(app.buttons["https://example.invalid/truncated"].exists)
        let receipt = app.staticTexts["chat-link-open-receipt"]
        XCTAssertEqual(receipt.label, "No link opened")
        reply.tap()
        expectation(for: NSPredicate(format: "label == %@", "https://example.invalid/reply"), evaluatedWith: receipt)
        waitForExpectations(timeout: 5)
        snap("chat-synced-tappable-link")
    }

    func testStartTrackedTaskWorkerSelectionAndStatus() {
        let app = fixtureApp("populated", lanes: true, thread: true, uncertainTurn: true)
        openTab(app, "Chat")
        XCTAssertTrue(app.staticTexts["Unconfirmed message from Mairon"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Delivery uncertain"].exists)
        XCTAssertFalse(app.buttons["start-tracked-task"].exists)
        XCTAssertFalse(app.buttons["lane-check-0A1B2C3D-0000-4000-8000-000000000002"].exists)
        XCTAssertFalse(app.buttons["Check"].exists)
        openTab(app, "Queue")
        app.buttons["new-work"].tap()
        let worker = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Worker")).firstMatch
        XCTAssertTrue(worker.waitForExistence(timeout: 5))
        snap("tracked-task-form-initial")
        worker.tap()
        let mac = app.buttons["Mac"].firstMatch
        XCTAssertTrue(mac.waitForExistence(timeout: 5))
        mac.tap()
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@ AND label CONTAINS %@", "Worker", "Mac")).firstMatch.waitForExistence(timeout: 5))
        let goal = app.descendants(matching: .any)["supervisor-goal"].firstMatch
        goal.tap()
        goal.typeText("Synthetic tracked request")
        let submit = app.buttons["supervisor-submit"]
        XCTAssertTrue(submit.isEnabled)
        snap("tracked-task-form")
        submit.tap()
        XCTAssertTrue(label(app, "supervisor-submit-status").contains("HTTPS origin"))
    }

    func testRelayDowngradeKeepsLatestSyncedConversation() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_CHAT_LINKS"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = "relay-downgrade"
        app.launch()
        openTab(app, "Chat")
        let latest = app.staticTexts["Latest synced fixture reply"]
        XCTAssertTrue(latest.waitForExistence(timeout: 10), "The initial canonical history must render")
        snap("before-relay-downgrade")
        let disappears = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: latest)
        let outcome = XCTWaiter.wait(for: [disappears], timeout: 16)
        snap("after-relay-downgrade")
        XCTAssertEqual(outcome, .timedOut, "An unsupported history response must not drop already-synced rows and fall back to old local turns")
    }

    func testThreadRecoversAfterOneUnsupportedPollAndCanPageEarlier() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = "relay-recovers"
        app.launch()
        openTab(app, "Chat")
        let cached = app.staticTexts["Latest cached fixture reply"]
        let warning = app.descendants(matching: .any)["thread-stale-banner"].firstMatch
        let recovered = app.staticTexts.matching(NSPredicate(format: "label == %@", "Recovered fixture reply"))
        XCTAssertTrue(cached.waitForExistence(timeout: 8))
        XCTAssertTrue(warning.waitForExistence(timeout: 13), "The one-shot failure must visibly mark history stale")
        XCTAssertTrue(cached.exists, "The last synced reply must remain while the relay is unavailable")
        XCTAssertEqual(recovered.count, 0)
        snap("history-recovery-warning")
        XCTAssertTrue(recovered.firstMatch.waitForExistence(timeout: 12))
        XCTAssertTrue(cached.exists)
        XCTAssertEqual(recovered.count, 1)
        XCTAssertFalse(warning.exists)
        snap("history-recovery-current")
        let earlier = app.buttons["thread-load-earlier"]
        XCTAssertTrue(earlier.exists)
        earlier.tap()
        XCTAssertTrue(app.staticTexts["Earlier fixture reply"].waitForExistence(timeout: 5))
        XCTAssertEqual(recovered.count, 1)
        snap("history-recovery-earlier")
    }

    // MARK: scroll position while reading older history (synthetic fixture, no relay, no device)

    private func scrollFixtureApp(ownSendFixture: Bool = false, holdBefore: Bool = false, tallOldest: Bool = false, promoteLocal: Bool = false) -> (XCUIApplication, String) {
        let dir = "/tmp/mairon-scroll-fixture-\(UUID().uuidString)"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = "scroll-away"
        app.launchEnvironment["MAIRON_UI_FIXTURE_RELEASE_DIR"] = dir
        if holdBefore { app.launchEnvironment["MAIRON_UI_FIXTURE_HOLD_BEFORE"] = "1" }
        if promoteLocal { app.launchEnvironment["MAIRON_UI_FIXTURE_PROMOTE_LOCAL"] = "1" }
        if tallOldest { app.launchEnvironment["MAIRON_UI_FIXTURE_TALL_OLDEST"] = "1" }
        if ownSendFixture {
            app.launchEnvironment["MAIRON_UI_KEYBOARD_OUTCOME"] = "accepted"
            app.launchEnvironment["MAIRON_UI_FIXTURE_SESSION"] = UUID().uuidString
        }
        app.launch()
        return (app, dir)
    }

    private func syntheticRow(_ app: XCUIApplication, _ id: String) -> XCUIElement {
        app.staticTexts.matching(NSPredicate(format: "label == %@", "Synthetic row \(id)")).firstMatch
    }

    private func waitForMarker(_ dir: String, _ name: String, timeout: TimeInterval = 15) {
        let deadline = Date().addingTimeInterval(timeout)
        while !FileManager.default.fileExists(atPath: dir + "/" + name) && Date() < deadline { usleep(100_000) }
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir + "/" + name), "app never committed \(name)")
    }

    /// Releases forward page n and waits until the app itself reports the row committed to its store.
    private func release(_ dir: String, _ n: Int, app: XCUIApplication) {
        FileManager.default.createFile(atPath: dir + "/release-\(n)", contents: Data())
        waitForMarker(dir, "applied-last-m\(120 + n)")
    }

    /// Waits until an element's frame stops moving (three equal reads 150ms apart).
    private func settledMinY(_ element: XCUIElement) -> CGFloat {
        var last = element.frame.minY, stable = 0, reads = 0
        while stable < 3 && reads < 40 {
            usleep(150_000); reads += 1
            let now = element.frame.minY
            stable = abs(now - last) < 0.5 ? stable + 1 : 0
            last = now
        }
        return last
    }

    func testScrollAwayFromBottomKeepsReadingAnchorWhenNewRowArrives() {
        let (app, dir) = scrollFixtureApp()
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let anchor = syntheticRow(app, "m104")
        var swipes = 0
        while !(anchor.exists && anchor.isHittable) && swipes < 12 { app.swipeDown(velocity: .slow); swipes += 1 }
        XCTAssertTrue(anchor.exists && anchor.isHittable, "could not scroll m104 into view")
        let before = settledMinY(anchor)
        snap("scroll-away-before")
        release(dir, 1, app: app)
        let after = settledMinY(anchor)
        snap("scroll-away-after")
        XCTAssertTrue(anchor.exists, "reading anchor m104 left the screen when a new row arrived")
        XCTAssertEqual(after, before, accuracy: 44, "view jumped away from the reading anchor")
        // The new row must still be reachable exactly once at the bottom.
        var down = 0
        while !syntheticRow(app, "m121").exists && down < 30 { app.swipeUp(); down += 1 }
        XCTAssertTrue(syntheticRow(app, "m121").exists)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Synthetic row m121")).count, 1)
    }

    func testLoadEarlierKeepsReadingAnchorAndShowsOverlapOnce() {
        let (app, dir) = scrollFixtureApp()
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !(earlier.exists && earlier.isHittable) && swipes < 30 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.exists && earlier.isHittable)
        let top = syntheticRow(app, "m101")
        XCTAssertTrue(top.waitForExistence(timeout: 5))
        let before = settledMinY(top)
        earlier.tap()
        waitForMarker(dir, "applied-first-m91")
        let after = settledMinY(top)
        snap("load-earlier-after")
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Synthetic row m101")).count, 1,
                       "overlap row m101 duplicated")
        XCTAssertTrue(top.exists, "previously visible oldest row m101 left the screen after prepend")
        XCTAssertEqual(after, before, accuracy: 44, "prepend moved the reading position")
        // Earlier rows are reachable by ordinary navigation.
        var up = 0
        while !syntheticRow(app, "m95").exists && up < 20 { app.swipeDown(); up += 1 }
        XCTAssertTrue(syntheticRow(app, "m95").exists, "earlier rows not reachable")
    }

    /// A reader who drags after asking for earlier rows must not be pulled back to the position captured at the tap.
    func testReaderDragAfterLoadEarlierTapIsNotOverriddenByRestore() {
        let (app, dir) = scrollFixtureApp(holdBefore: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !(earlier.exists && earlier.isHittable) && swipes < 30 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.exists && earlier.isHittable)
        let top = syntheticRow(app, "m101")
        XCTAssertTrue(top.waitForExistence(timeout: 5))
        let captured = settledMinY(top)
        earlier.tap()                       // request is held by the fixture; anchor captured now
        app.swipeUp(velocity: .slow)        // the reader moves while the request is pending
        let afterDrag = settledMinY(top)
        XCTAssertGreaterThan(abs(afterDrag - captured), 100, "the drag must actually move the view")
        FileManager.default.createFile(atPath: dir + "/release-before", contents: Data())
        waitForMarker(dir, "applied-first-m91")
        sleep(1)
        let final = settledMinY(top)
        snap("drag-after-tap-final")
        // A restore would put m101 back at its captured position; the reader's own move must win.
        XCTAssertGreaterThan(abs(final - captured), 44,
                             "restore overrode the reader: m101 captured=\(captured) afterDrag=\(afterDrag) final=\(final)")
    }

    /// A send while an older page is still held invalidates the pending restore: the reader stays at the bottom.
    func testOwnSendWhileEarlierPageHeldIsNotPulledBackByRestore() {
        let (app, dir) = scrollFixtureApp(ownSendFixture: true, holdBefore: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !(earlier.exists && earlier.isHittable) && swipes < 30 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.exists && earlier.isHittable)
        earlier.tap()
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 8))
        input.tap(); input.typeText("Synthetic held send probe")
        app.buttons["lane-send"].tap()
        let sent = app.staticTexts["Synthetic held send probe"]
        XCTAssertTrue(sent.waitForExistence(timeout: 8))
        sleep(1)
        XCTAssertTrue(sent.isHittable, "own send must be at the bottom before the held page arrives")
        FileManager.default.createFile(atPath: dir + "/release-before", contents: Data())
        waitForMarker(dir, "applied-first-m91")
        sleep(1)
        XCTAssertTrue(sent.isHittable, "a stale restore pulled the reader away from their own send")
        snap("held-send-final")
    }

    /// A relay row with the same durable turn ID replaces the local fallback while the reader is parked above the bottom.
    func testLocalFallbackPromotedByRelayWhileParkedDoesNotMoveReader() {
        let (app, dir) = scrollFixtureApp(ownSendFixture: true, promoteLocal: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 8))
        input.tap(); input.typeText("Synthetic own send probe")
        app.buttons["lane-send"].tap()
        let sent = app.staticTexts.matching(NSPredicate(format: "label == %@", "Synthetic own send probe"))
        XCTAssertTrue(sent.firstMatch.waitForExistence(timeout: 8))
        waitForMarker(dir, "local-turn-id")
        // Park above the bottom, then let the relay promote the local fallback.
        let anchor = syntheticRow(app, "m104")
        var swipes = 0
        while !(anchor.exists && anchor.isHittable) && swipes < 20 { app.swipeDown(velocity: .slow); swipes += 1 }
        XCTAssertTrue(anchor.exists && anchor.isHittable, "could not park at m104")
        let before = settledMinY(anchor)
        release(dir, 1, app: app)
        let after = settledMinY(anchor)
        snap("promote-local-parked")
        XCTAssertTrue(anchor.exists)
        XCTAssertEqual(after, before, accuracy: 44, "relay promotion of the local fallback moved the parked reader")
        // And the send is shown exactly once at the bottom.
        var down = 0
        while !sent.firstMatch.isHittable && down < 30 { app.swipeUp(); down += 1 }
        XCTAssertEqual(sent.count, 1, "promoted send must not be duplicated")
    }

    /// The oldest row is taller than the viewport: there is no safe anchor, so the view must be left alone.
    func testTallOldestRowHasNoAnchorAndEarlierRowsStillLoad() {
        let (app, dir) = scrollFixtureApp(tallOldest: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !(earlier.exists && earlier.isHittable) && swipes < 40 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.exists && earlier.isHittable)
        earlier.tap()
        waitForMarker(dir, "applied-first-m91")
        sleep(1)
        var up = 0
        while !syntheticRow(app, "m95").exists && up < 30 { app.swipeDown(); up += 1 }
        XCTAssertTrue(syntheticRow(app, "m95").exists, "earlier rows must remain reachable")
        let tall = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "Synthetic row m101")).count
        XCTAssertEqual(tall, 1, "overlap row m101 must appear once")
        snap("tall-oldest")
    }

    func testOwnSendFromParkedPositionGoesToBottom() {
        let (app, _) = scrollFixtureApp(ownSendFixture: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let anchor = syntheticRow(app, "m104")
        var swipes = 0
        while !(anchor.exists && anchor.isHittable) && swipes < 12 { app.swipeDown(velocity: .slow); swipes += 1 }
        XCTAssertTrue(anchor.exists && anchor.isHittable)
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 8))
        input.tap(); input.typeText("Synthetic own send probe")
        app.buttons["lane-send"].tap()
        let sent = app.staticTexts["Synthetic own send probe"]
        XCTAssertTrue(sent.waitForExistence(timeout: 8))
        sleep(1)
        XCTAssertTrue(sent.isHittable, "the reader's own send must be brought into view")
        snap("own-send-bottom")
    }

    func testFollowsBottomWhenReaderIsAlreadyThere() {
        let (app, dir) = scrollFixtureApp()
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        release(dir, 1, app: app)
        XCTAssertTrue(syntheticRow(app, "m121").waitForExistence(timeout: 5))
        XCTAssertTrue(syntheticRow(app, "m121").isHittable, "m121 not visible at bottom")
        release(dir, 2, app: app)
        XCTAssertTrue(syntheticRow(app, "m122").waitForExistence(timeout: 5))
        sleep(1)
        XCTAssertTrue(syntheticRow(app, "m122").isHittable, "reader at the bottom was not carried to m122")
        snap("follow-bottom")
    }

    func testInstinctThreadShowsMessagesSentOutsideMaironAndPagesEarlier() {
        let app = fixtureApp("populated", lanes: true, thread: true)
        openTab(app, "Chat")
        func text(_ value: String) -> XCUIElement { app.staticTexts[value].firstMatch }
        XCTAssertTrue(text("Typed directly in Messages").waitForExistence(timeout: 10))
        XCTAssertTrue(text("Sent from another device").exists)
        XCTAssertTrue(text("Question sent by Mairon").exists)
        XCTAssertTrue(text("Answer from Instinct").exists)
        XCTAssertTrue(text("Message unsent").exists)
        XCTAssertTrue(text("Edited").exists)
        let chips = app.descendants(matching: .any)["thread-reactions-fx-external"].firstMatch
        XCTAssertTrue(chips.exists)
        XCTAssertTrue(chips.label.contains("2"), chips.label)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Typed directly in Messages")).count, 1)
        XCTAssertFalse(text("Earlier note typed on my phone").exists)
        snap("thread-newest")
        let earlier = app.buttons["thread-load-earlier"]
        XCTAssertTrue(earlier.waitForExistence(timeout: 5))
        earlier.tap()
        XCTAssertTrue(text("Earlier note typed on my phone").waitForExistence(timeout: 5))
        XCTAssertTrue(text("Earlier message from my watch").exists)
        XCTAssertFalse(app.buttons["thread-load-earlier"].exists)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Typed directly in Messages")).count, 1)
        snap("thread-earlier")
    }

    private func openPlus(_ app: XCUIApplication) {
        let plus = app.buttons["attachment-add"]
        XCTAssertTrue(plus.waitForExistence(timeout: 8))
        plus.tap()
        sleep(1)
        dump(app, "after-plus")
    }

    private func chooseLane(_ app: XCUIApplication, _ name: String) {
        app.buttons["lane-recipient-header"].tap()
        let target = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
        XCTAssertTrue(target.waitForExistence(timeout: 5))
        target.tap()
    }

    func testAttachmentButtonSharesMessageRow() {
        let app = fixtureApp("populated", lanes: true, thread: true)
        openTab(app, "Chat")
        let plus = app.buttons["attachment-add"]
        let field = app.descendants(matching: .any)["lane-composer"].firstMatch
        let send = app.buttons["lane-send"]
        XCTAssertTrue(plus.waitForExistence(timeout: 8))
        XCTAssertTrue(field.exists)
        XCTAssertTrue(send.exists)
        XCTAssertLessThan(plus.frame.midX, field.frame.midX)
        XCTAssertLessThan(field.frame.midX, send.frame.midX)
        XCTAssertEqual(plus.frame.midY, field.frame.midY, accuracy: 16)
        XCTAssertEqual(plus.frame.midY, send.frame.midY, accuracy: 12)
        snap("attachment-inline-composer")
    }

    func testAttachmentMenuRowsAndCameraAvailability() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        openPlus(app)
        for title in ["Camera", "Photos", "Files"] {
            XCTAssertTrue(app.buttons[title].waitForExistence(timeout: 5), title)
        }
        XCTAssertTrue(app.buttons["Photos"].isEnabled)
        XCTAssertTrue(app.buttons["Files"].isEnabled)
        snap("attachment-menu")
        // Camera permission and availability handling: the row reports either a system prompt or an in-app message.
        app.buttons["Camera"].tap()
        // The menu closes and the app either asks for permission, shows an in-app message, or opens the capture sheet.
        let error = app.staticTexts["attachment-import-error"]
        let alert = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch
        _ = alert.waitForExistence(timeout: 4) || error.waitForExistence(timeout: 2)
        XCTAssertFalse(app.buttons["Camera"].exists)
        dump(app, "camera-outcome")
        snap("camera-permission-handling")
        if error.exists {
            XCTAssertTrue(error.label == "Camera is unavailable on this device." || error.label == "Allow camera access in Settings to take a photo.", error.label)
        }
    }

    func testPhotosMultiSelectPreviewRemoveAndSendOnce() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        openPlus(app)
        app.buttons["Photos"].tap()
        sleep(2)
        dump(app, "photos-picker")
        snap("photos-picker-open")
        let cells = app.images.matching(identifier: "PXGGridLayout-Info")
        XCTAssertTrue(cells.firstMatch.waitForExistence(timeout: 10))
        XCTAssertGreaterThanOrEqual(cells.count, 3)
        // The first item is the video, so the selection mixes a video with two photos.
        XCTAssertTrue(cells.element(boundBy: 0).label.hasPrefix("Video"))
        for index in 0..<3 {
            cells.element(boundBy: index).coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
        sleep(1)
        dump(app, "photos-picker-selected")
        snap("photos-picker-multiselect")
        let addButton = app.buttons["Add"]
        XCTAssertTrue(addButton.waitForExistence(timeout: 5))
        addButton.tap()
        let previews = app.descendants(matching: .any)["attachment-previews"].firstMatch
        XCTAssertTrue(previews.waitForExistence(timeout: 15))
        let removes = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "attachment-remove-"))
        XCTAssertTrue(removes.firstMatch.waitForExistence(timeout: 10))
        XCTAssertEqual(removes.count, 3)
        snap("attachment-previews")
        removes.element(boundBy: 2).tap()
        XCTAssertEqual(removes.count, 2)
        app.buttons["lane-send"].tap()
        sleep(2)
        dump(app, "after-send")
        snap("attachment-sent-once")
        // One send creates exactly one queued message, and the draft previews are cleared.
        XCTAssertTrue(app.staticTexts["Queued for Instinct"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Queued for Instinct")).count, 1)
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

    func testHttpsTwentyDoesNotChangeTheInstinctAttachmentLimit() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_ATTACHMENT_CAP_FIXTURE"] = "1"
        app.launch()
        openTab(app, "Chat")
        XCTAssertTrue(app.staticTexts["One attachment per message."].waitForExistence(timeout: 5))
        snap("attachment-cap-instinct-unchanged")
        chooseLane(app, "Mac orchestrator")
        XCTAssertTrue(app.staticTexts["Up to 20 attachments per message. Images only."].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["One attachment per message."].exists)
        snap("attachment-cap-https-twenty")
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

    func testUnverifiedPairingKeepsDraftAndAttachments() {
        let app = fixtureApp("empty", lanes: true, extraEnv: [
            "MAIRON_UI_FIXTURE_UNVERIFIED_PAIRING": "1",
            "MAIRON_UI_FIXTURE_UNVERIFIED_ATTACHMENT": "1",
        ])
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 8))
        input.tap()
        input.typeText("Keep this unverified draft")
        let attachment = app.buttons.matching(
            NSPredicate(format: "identifier BEGINSWITH %@", "attachment-remove-")
        ).firstMatch
        XCTAssertTrue(attachment.waitForExistence(timeout: 5))

        app.buttons["lane-send"].tap()

        XCTAssertEqual(input.value as? String, "Keep this unverified draft")
        XCTAssertTrue(attachment.exists, "the local attachment must remain with the unsent draft")
        let status = app.staticTexts["lane-send-status"]
        XCTAssertTrue(status.waitForExistence(timeout: 5))
        XCTAssertTrue(status.label.contains("Pairing isn't verified"), status.label)
        XCTAssertFalse(app.staticTexts["Queued for Instinct"].exists)
    }

    func testChatHeaderIsOneRowAndRecipientChooserStaysReachable() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        let header = app.buttons["lane-recipient-header"].firstMatch
        XCTAssertTrue(header.waitForExistence(timeout: 8))
        XCTAssertFalse(app.navigationBars.firstMatch.exists, "no second header row above the recipient row")
        snap("header-one-row")
        chooseLane(app, "Mac orchestrator")
        XCTAssertTrue(app.descendants(matching: .any)["lane-empty-thread"].waitForExistence(timeout: 5))
    }

    #if os(iOS)
    func testTopLeftChatOptionsReusesSettingsAndPreservesRecipientHeader() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        let menu = app.buttons["chat-options"], recipient = app.buttons["lane-recipient-header"]
        XCTAssertTrue(menu.waitForExistence(timeout: 8))
        XCTAssertTrue(recipient.exists)
        XCTAssertLessThan(menu.frame.midX, recipient.frame.minX)
        XCTAssertEqual(menu.frame.midY, recipient.frame.midY, accuracy: 5)
        XCTAssertGreaterThanOrEqual(menu.frame.width, 44)
        XCTAssertGreaterThanOrEqual(menu.frame.height, 44)
        XCTAssertFalse(app.navigationBars.firstMatch.exists, "avoid a second header row")
        snap("options-one-row")
        menu.tap()
        XCTAssertTrue(app.buttons["Build Info"].waitForExistence(timeout: 4))
        snap("options-open")
        app.buttons["Settings"].tap()
        XCTAssertTrue(app.textFields["instinct-contact"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.textFields["supervisor-endpoint"].exists)
        snap("options-settings")
        app.buttons["Done"].tap()
        XCTAssertTrue(recipient.waitForExistence(timeout: 6))
        chooseLane(app, "Mac orchestrator")
        XCTAssertTrue(app.descendants(matching: .any)["lane-empty-thread"].waitForExistence(timeout: 5))
    }

    func testBuildInfoReadsBundleVersionAndDoesNotGuessInstallDate() {
        let app = fixtureApp("populated", lanes: true)
        openTab(app, "Chat")
        app.buttons["chat-options"].tap()
        app.buttons["Build Info"].tap()
        let rows = app.descendants(matching: .any)
        let version = rows["build-info-version"].firstMatch, build = rows["build-info-number"].firstMatch
        XCTAssertTrue(version.waitForExistence(timeout: 6))
        XCTAssertEqual(version.label, "Version")
        XCTAssertEqual(build.label, "Build")
        XCTAssertNotNil((version.value as? String)?.range(of: #"^\d+(\.\d+){1,2}$"#, options: .regularExpression))
        XCTAssertNotNil((build.value as? String)?.range(of: #"^\d+(\.\d+){0,2}$"#, options: .regularExpression))
        XCTAssertEqual(rows["build-info-build-date"].firstMatch.value as? String, "Not recorded")
        XCTAssertEqual(rows["build-info-last-installed"].firstMatch.value as? String, "Unavailable")
        snap("options-build-info")
        app.buttons["Done"].tap()
        XCTAssertTrue(app.buttons["chat-options"].waitForExistence(timeout: 6))
    }
    #endif

    private func sendWithFixture(_ mode: String, _ text: String) -> XCUIApplication {
        let app = fixtureApp("populated", lanes: true, extraEnv: ["MAIRON_UI_FIXTURE_SEND": mode])
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 8))
        input.tap()
        input.typeText(text)
        XCTAssertTrue(app.keyboards.firstMatch.exists)
        app.buttons["lane-send"].tap()
        XCTAssertTrue(app.staticTexts[text].waitForExistence(timeout: 5))
        return app
    }

    func testKeyboardStaysUntilRelayAcceptThenDismisses() {
        let app = sendWithFixture("accept", "kb accept check")
        // Local enqueue alone must not dismiss: still up shortly after tap, before the fixture accept.
        XCTAssertTrue(app.keyboards.firstMatch.exists, "enqueue is not success")
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: app.keyboards.firstMatch)
        waitForExpectations(timeout: 8)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "kb accept check")).count, 1)
        snap("keyboard-dismissed-after-accept")
    }

    func testDefiniteNotSentRestoresDraftAndKeyboard() {
        let app = sendWithFixture("notsent", "kb retry text")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let restored = NSPredicate(format: "value == %@", "kb retry text")
        expectation(for: restored, evaluatedWith: input)
        waitForExpectations(timeout: 8)
        XCTAssertTrue(app.keyboards.firstMatch.exists)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "kb retry text")).count, 0,
                       "one recoverable copy only: the failed bubble is removed")
        snap("notsent-draft-restored")
        chooseLane(app, "Mac orchestrator")
        chooseLane(app, "Instinct")
        let back = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(back.waitForExistence(timeout: 5))
        XCTAssertEqual(back.value as? String, "kb retry text", "restored draft is persisted across lane switch")
    }

    func testDelayedReceiptDoesNotBlurOrClearNewerDraft() {
        let app = sendWithFixture("delayed", "first message")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        input.typeText("second draft")
        sleep(7) // first send's receipt lands while the second draft is open
        XCTAssertTrue(app.keyboards.firstMatch.exists, "late receipt must not dismiss the keyboard")
        XCTAssertEqual(input.value as? String, "second draft")
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "first message")).count, 1)
        snap("delayed-receipt-keeps-new-draft")
    }

    func testUncertainSendKeepsOriginalAndDoesNotRestoreDuplicate() {
        let app = sendWithFixture("uncertain", "kb uncertain text")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "uncertain")).firstMatch.waitForExistence(timeout: 8))
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertNotEqual(input.value as? String, "kb uncertain text")
        sleep(1)
        XCTAssertTrue(app.keyboards.firstMatch.exists, "an uncertain receipt must not dismiss the keyboard")
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "kb uncertain text")).count, 1)
    }

    func testReplyRendersAsThreadUnderParentNotAsQuote() {
        let app = fixtureApp("populated", lanes: true, extraEnv: ["MAIRON_UI_FIXTURE_REPLY_THREAD": "1"])
        openTab(app, "Chat")
        let child = app.descendants(matching: .any)["lane-thread-child"].firstMatch
        if !child.waitForExistence(timeout: 8) { print("DEBUGTREE", app.debugDescription) }
        XCTAssertTrue(child.exists)
        XCTAssertTrue(app.staticTexts["Parent question"].firstMatch.exists)
        XCTAssertTrue(app.staticTexts["1 reply in thread"].exists)
        // Child sits directly under its parent, ahead of the earlier-created unrelated message.
        let parent = app.staticTexts["Parent question"].firstMatch.frame
        let kid = app.staticTexts["Child follow-up"].firstMatch.frame
        let other = app.staticTexts["Unrelated later message"].firstMatch.frame
        XCTAssertLessThan(parent.minY, kid.minY)
        XCTAssertLessThan(kid.minY, other.minY)
        XCTAssertGreaterThan(app.descendants(matching: .any)["lane-thread-child"].firstMatch.frame.minX, -1)
        snap("reply-rendered-as-thread")
    }

    func testReplyActionSendsFlatAndKeepsAssociationOnLane() {
        let app = fixtureApp("populated", lanes: true, extraEnv: ["MAIRON_UI_FIXTURE_REPLY_THREAD": "1", "MAIRON_UI_FIXTURE_SEND": "accept"])
        openTab(app, "Chat")
        let reply = app.buttons["reply-incoming"].firstMatch
        XCTAssertTrue(reply.waitForExistence(timeout: 8))
        reply.tap()
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        input.typeText("answer in thread")
        app.buttons["lane-send"].tap()
        XCTAssertTrue(app.staticTexts["answer in thread"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "lane-thread-child").count, 2)
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: app.keyboards.firstMatch)
        waitForExpectations(timeout: 8)
        XCTAssertFalse(app.staticTexts["Sending…"].exists)
        snap("reply-sent-in-thread")
        chooseLane(app, "Mac orchestrator")
        XCTAssertFalse(app.staticTexts["answer in thread"].exists, "association stays on its lane")
    }

    func testOwnerReplyAssociationSurvivesLocalRelaunch() {
        let app = fixtureApp("populated", lanes: true, extraEnv: ["MAIRON_UI_FIXTURE_REPLY_THREAD": "1", "MAIRON_UI_FIXTURE_SEND": "accept",
                                                                  "MAIRON_UI_FIXTURE_SESSION": UUID().uuidString.lowercased()])
        openTab(app, "Chat")
        let reply = app.buttons["reply-incoming"].firstMatch
        XCTAssertTrue(reply.waitForExistence(timeout: 8))
        reply.tap()
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        input.typeText("answer in thread")
        app.buttons["lane-send"].tap()
        XCTAssertTrue(app.staticTexts["answer in thread"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "lane-thread-child").count, 2)
        app.terminate()
        app.launch()
        openTab(app, "Chat")
        XCTAssertTrue(app.staticTexts["answer in thread"].waitForExistence(timeout: 10),
                      "owner reply survives relaunch")
        XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "lane-thread-child").count, 2,
                       "owner reply stays nested under its original after reopening the same local store")
    }

    func testDuplicateLocalReplyIDLeavesBothParentsAndReplyFlat() {
        let app = fixtureApp("populated", lanes: true, extraEnv: ["MAIRON_UI_FIXTURE_REPLY_THREAD": "1",
                                                                  "MAIRON_UI_FIXTURE_DUPLICATE_PARENT": "1"])
        openTab(app, "Chat")
        let first = app.staticTexts["Parent question"].firstMatch
        let second = app.staticTexts["Unrelated later message"].firstMatch
        let reply = app.staticTexts["Child follow-up"].firstMatch
        XCTAssertTrue(reply.waitForExistence(timeout: 10))
        XCTAssertTrue(first.exists)
        XCTAssertTrue(second.exists)
        XCTAssertLessThan(first.frame.minY, second.frame.minY)
        XCTAssertLessThan(second.frame.minY, reply.frame.minY)
        XCTAssertFalse(app.descendants(matching: .any)["lane-thread-child"].firstMatch.exists)
        XCTAssertFalse(app.buttons["reply-incoming"].firstMatch.exists)
    }

    func testHistoricalMessagesStayFlatInTransportOrder() {
        let app = fixtureApp("populated", lanes: true, thread: true)
        openTab(app, "Chat")
        let question = app.staticTexts["Question sent by Mairon"].firstMatch
        let between = app.staticTexts["Between note typed in Messages"].firstMatch
        let answer = app.staticTexts["Answer from Instinct"].firstMatch
        XCTAssertTrue(question.waitForExistence(timeout: 10))
        XCTAssertTrue(between.exists)
        XCTAssertTrue(answer.exists)
        XCTAssertLessThan(question.frame.minY, between.frame.minY)
        XCTAssertLessThan(between.frame.minY, answer.frame.minY)
        XCTAssertFalse(app.staticTexts["1 reply in thread"].exists)
    }

    func testOutgoingBubbleSurvivesRelayRefreshAndRelaunch() {
        checkOutgoingBubble(mixed: false)
    }

    func testMixedOutgoingBubbleIsNotDuplicatedWhenOnlyRelayTextIsPresent() {
        checkOutgoingBubble(mixed: true)
    }

    func testUncorrelatedRetractionRemovesMixedOutgoingBubbleAcrossRelaunch() {
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_OUTGOING_REGRESSION"] = UUID().uuidString.lowercased() + "-retract-mixed"
        app.launch()
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let step = app.buttons["outgoing-fixture-step"]
        let text = "Disposable outgoing visibility fixture"
        let bubbles = app.staticTexts.matching(NSPredicate(format: "label == %@", text))
        guard input.waitForExistence(timeout: 10), step.waitForExistence(timeout: 5) else {
            XCTFail("Fixture Chat did not open"); return
        }
        input.tap()
        input.typeText(text)
        app.buttons["lane-send"].tap()
        XCTAssertTrue(bubbles.firstMatch.waitForExistence(timeout: 5))
        step.tap()
        step.tap()
        XCTAssertEqual(bubbles.count, 1, "incomplete matching row leaves local attachment bubble")
        step.tap()
        XCTAssertEqual(step.label, "Fixture stage 3 · sends 1")
        XCTAssertEqual(bubbles.count, 0, "same-GUID retraction removes local fallback")
        XCTAssertFalse(app.staticTexts["Sent · awaiting reply"].exists, "unsent row must not claim it is awaiting reply")
        snap("uncorrelated-retraction")
        app.terminate()
        app.launch()
        openTab(app, "Chat")
        XCTAssertTrue(step.waitForExistence(timeout: 5))
        XCTAssertEqual(step.label, "Fixture stage 3 · sends 1")
        XCTAssertEqual(bubbles.count, 0, "relaunch cannot resurrect unsent text")
        XCTAssertFalse(app.staticTexts["Sent · awaiting reply"].exists, "unsent row must not claim it is awaiting reply")
        snap("uncorrelated-retraction-relaunch")
    }

    func testCorrelatedPendingRetractionDoesNotShowSentFooter() {
        checkCorrelatedLedgerRetraction(state: "pending", forbidden: "Accepted · awaiting reply")
    }

    func testCorrelatedUncertainRetractionDoesNotShowDeliveryUncertain() {
        checkCorrelatedLedgerRetraction(state: "uncertain", forbidden: "Delivery uncertain")
    }

    private func checkCorrelatedLedgerRetraction(state: String, forbidden: String) {
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_OUTGOING_REGRESSION"] = UUID().uuidString.lowercased() + "-ledger-\(state)-mixed"
        app.launch()
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let step = app.buttons["outgoing-fixture-step"]
        let body = app.staticTexts.matching(NSPredicate(format: "label == %@", "Disposable outgoing visibility fixture"))
        guard input.waitForExistence(timeout: 10), step.waitForExistence(timeout: 5) else {
            XCTFail("Fixture Chat did not open"); return
        }
        input.tap()
        input.typeText("Disposable outgoing visibility fixture")
        app.buttons["lane-send"].tap()
        XCTAssertTrue(body.firstMatch.waitForExistence(timeout: 5))
        step.tap()
        step.tap()
        step.tap()
        XCTAssertEqual(step.label, "Fixture stage 3 · sends 1")
        XCTAssertTrue(app.staticTexts["thread-retracted-fx-registered-outbound"].exists, "correlated tombstone is shown")
        XCTAssertEqual(body.count, 0, "unsent body stays hidden")
        snap("correlated-\(state)-tombstone")
        XCTAssertEqual(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", forbidden)).count, 0,
                       "correlated tombstone has no \(state) delivery footer")
    }

    func testFailedTurnShowsNotDeliveredAndTombstoneStaysQuiet() {
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_OUTGOING_REGRESSION"] = UUID().uuidString.lowercased() + "-ledger-failed-mixed"
        app.launch()
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let step = app.buttons["outgoing-fixture-step"]
        guard input.waitForExistence(timeout: 10), step.waitForExistence(timeout: 5) else {
            XCTFail("Fixture Chat did not open"); return
        }
        input.tap()
        input.typeText("Disposable outgoing visibility fixture")
        app.buttons["lane-send"].tap()
        var guardCount = 0
        while !step.label.hasPrefix("Fixture stage 2 ·") && guardCount < 5 {
            step.tap()
            guardCount += 1
        }
        XCTAssertTrue(step.label.hasPrefix("Fixture stage 2 · sends 1"),
                      "reached visible fixture stage, got \(step.label)")
        XCTAssertTrue(app.staticTexts["thread-item-fx-relay-failed"].waitForExistence(timeout: 5)
                      || app.descendants(matching: .any)["thread-item-fx-relay-failed"].waitForExistence(timeout: 2),
                      "relay failed fixture row is visible")
        XCTAssertTrue(app.staticTexts["Not delivered"].waitForExistence(timeout: 5),
                      "a failed turn must say it was not delivered")
        step.tap()
        XCTAssertTrue(step.label.hasPrefix("Fixture stage 3 ·"), "reached tombstone stage, got \(step.label)")
        XCTAssertTrue(app.staticTexts["thread-retracted-fx-registered-outbound"].exists,
                      "correlated tombstone is shown")
        let tombstoneRow = app.descendants(matching: .any)["thread-item-fx-registered-outbound"]
        XCTAssertFalse(tombstoneRow.staticTexts["Not delivered"].exists,
                       "tombstone carries no failure footer")
        XCTAssertEqual(tombstoneRow.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "awaiting reply")).count, 0,
                       "tombstone carries no pending footer")
        XCTAssertTrue(app.staticTexts["Not delivered"].exists,
                      "the unaffected failed row keeps its honest label")
    }

    func testStaleLocalWaitingRowShowsItsAge() {
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_REPLY_THREAD"] = "1"
        app.launch()
        openTab(app, "Chat")
        XCTAssertTrue(app.staticTexts["Child follow-up"].waitForExistence(timeout: 10),
                      "fixture local waiting row is visible")
        let aged = app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "no reply yet"))
        XCTAssertTrue(aged.firstMatch.waitForExistence(timeout: 5),
                      "a stale local waiting row shows its age")
        XCTAssertFalse(app.staticTexts["Sent"].exists,
                       "a stale local waiting row is not labeled a bare Sent")
    }

    func testStalePendingTurnShowsItsAge() {
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_OUTGOING_REGRESSION"] = UUID().uuidString.lowercased() + "-ledger-age-mixed"
        app.launch()
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let step = app.buttons["outgoing-fixture-step"]
        guard input.waitForExistence(timeout: 10), step.waitForExistence(timeout: 5) else {
            XCTFail("Fixture Chat did not open"); return
        }
        input.tap()
        input.typeText("Disposable outgoing visibility fixture")
        app.buttons["lane-send"].tap()
        var taps = 0
        while !step.label.hasPrefix("Fixture stage 2 ·") && taps < 5 {
            step.tap()
            taps += 1
        }
        XCTAssertTrue(step.label.hasPrefix("Fixture stage 2 · sends 1"),
                      "reached visible fixture stage, got \(step.label)")
        XCTAssertTrue(app.descendants(matching: .any)["thread-item-fx-relay-aged"].waitForExistence(timeout: 5),
                      "relay aged fixture row is visible")
        let aged = app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "no reply yet"))
        XCTAssertTrue(aged.firstMatch.waitForExistence(timeout: 5),
                      "an old pending turn shows its age instead of implying delivery")
    }

    func testCanonicalReplyDoesNotDuplicateReplyInMixedLocalFallback() {
        checkIndependentReplyVisibility(retainsAfterRetraction: false)
    }

    func testRetractionKeepsCachedReplyAndMediaUntilCanonicalAnswer() {
        checkIndependentReplyVisibility(retainsAfterRetraction: true)
    }

    private func checkIndependentReplyVisibility(retainsAfterRetraction: Bool) {
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_OUTGOING_REGRESSION"] = UUID().uuidString.lowercased()
            + (retainsAfterRetraction ? "-retain-reply-mixed" : "-dupe-reply-mixed")
        app.launch()
        openTab(app, "Chat")
        let step = app.buttons["outgoing-fixture-step"]
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let reply = app.staticTexts.matching(NSPredicate(format: "label == %@", "Disposable reply"))
        let oldText = app.staticTexts.matching(NSPredicate(format: "label == %@", "Disposable outgoing visibility fixture"))
        let localMedia = app.staticTexts.matching(NSPredicate(format: "label == %@", "Fixture Reply Attachment"))
        guard input.waitForExistence(timeout: 10), step.waitForExistence(timeout: 5) else {
            XCTFail("Fixture Chat did not open"); return
        }
        input.tap()
        input.typeText("Disposable outgoing visibility fixture")
        app.buttons["lane-send"].tap()
        step.tap()
        XCTAssertEqual(reply.count, 1, "cached reply first")
        XCTAssertEqual(localMedia.count, 1, "cached reply owns its attachment metadata")
        snap("reply-01-local-fallback")
        step.tap()
        XCTAssertEqual(step.label, "Fixture stage 2 · sends 1")
        if retainsAfterRetraction {
            XCTAssertEqual(oldText.count, 0, "unsent content and its old quote are both hidden")
            XCTAssertEqual(reply.count, 1, "outgoing unsend cannot remove the cached incoming reply")
            XCTAssertEqual(localMedia.count, 1, "outgoing unsend keeps cached incoming reply media")
            snap("reply-02-after-tombstone")
            app.terminate()
            app.launch()
            openTab(app, "Chat")
            XCTAssertTrue(step.waitForExistence(timeout: 5))
            XCTAssertEqual(oldText.count, 0, "relaunch cannot restore a quote of unsent text")
            XCTAssertEqual(reply.count, 1, "cached incoming reply survives relaunch")
            XCTAssertEqual(localMedia.count, 1, "cached incoming reply media survives relaunch")
            snap("reply-03-relaunch")
            step.tap()
            XCTAssertEqual(reply.count, 1, "canonical incoming answer replaces the fallback exactly once")
            XCTAssertEqual(localMedia.count, 0, "canonical replacement removes cached media duplicate")
            XCTAssertEqual(oldText.count, 0, "canonical answer does not restore unsent content")
            XCTAssertEqual(step.label, "Fixture stage 3 · sends 1")
            snap("reply-04-canonical-only")
        } else {
            XCTAssertEqual(reply.count, 1, "canonical incoming reply must not duplicate the local one")
            XCTAssertEqual(localMedia.count, 0, "complete canonical reply supersedes local reply attachment")
            XCTAssertGreaterThan(oldText.count, 0, "outgoing attachment fallback stays independently visible")
            let outgoingFile = app.staticTexts["fixture.txt"]
            XCTAssertTrue(outgoingFile.exists, "outgoing local file remains visible")
            XCTAssertLessThan(outgoingFile.frame.midY, reply.firstMatch.frame.midY,
                              "the outgoing message must precede its canonical answer")
            snap("reply-02-no-duplicate")
        }
    }

    private func checkOutgoingBubble(mixed: Bool) {
        continueAfterFailure = true
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_OUTGOING_REGRESSION"] = UUID().uuidString.lowercased() + (mixed ? "-mixed" : "")
        app.launch()
        openTab(app, "Chat")
        let input = app.descendants(matching: .any)["lane-composer"].firstMatch
        let step = app.buttons["outgoing-fixture-step"]
        let text = "Disposable outgoing visibility fixture"
        let priorIncoming = app.staticTexts.matching(NSPredicate(format: "label == %@", "Disposable incoming before reset"))
        let resumedIncoming = app.staticTexts.matching(NSPredicate(format: "label == %@", "Disposable incoming after resume"))
        let bubbles = app.staticTexts.matching(NSPredicate(format: "label == %@", text))
        guard input.waitForExistence(timeout: 10), step.waitForExistence(timeout: 5) else {
            XCTFail("Fixture Chat did not open"); return
        }
        input.tap()
        input.typeText(text)
        app.buttons["lane-send"].tap()
        func check(_ label: String, _ stage: Int) {
            XCTAssertEqual(step.label, "Fixture stage \(stage) · sends 1", "no resend: \(label)")
            snap("outgoing-\(label)")
            XCTAssertEqual(bubbles.count, 1, "one visible outgoing bubble: \(label)")
            if stage >= 3 { XCTAssertEqual(priorIncoming.count, 1, "same-chat incoming history survives: \(label)") }
            if stage == 5 { XCTAssertEqual(resumedIncoming.count, 1, "new incoming on resume appears exactly once") }
        }
        XCTAssertTrue(bubbles.firstMatch.waitForExistence(timeout: 5), "optimistic row before refresh")
        check("01-ack", 0)
        step.tap()
        check("02-empty-stale", 1)
        step.tap()
        check("03-matching-uuid-blank", 2)
        XCTAssertFalse(app.staticTexts["Sent · awaiting reply"].exists, "blank relay row does not duplicate delivery status")
        step.tap()
        check("04-canonical-and-answer", 3)
        step.tap()
        check("05-same-epoch-reset-empty", 4)
        app.terminate()
        app.launch()
        openTab(app, "Chat")
        XCTAssertTrue(step.waitForExistence(timeout: 5))
        check("06-relaunch-before-rehydrate", 4)
        step.tap()
        check("07-rehydrated-no-duplicate", 5)
        step.tap()
        check("08-delayed-incomplete-canonical-row", 6)
        app.terminate()
        app.launch()
        openTab(app, "Chat")
        XCTAssertTrue(step.waitForExistence(timeout: 5))
        check("09-relaunch-after-delayed-incomplete-canonical-row", 6)
    }
}

extension ConversationUITests {
    func testAppHistoryReopen() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_SAVED_HISTORY"] = UUID().uuidString
        func openSaved() {
            app.launch()
            app.tabBars.buttons["Chat"].tap()
            let picker = app.segmentedControls["saved-history-view-picker"]
            XCTAssertTrue(picker.waitForExistence(timeout: 9))
            picker.buttons["Mairon"].tap()
        }
        openSaved()
        XCTAssertTrue(app.staticTexts["Saved synthetic nested child"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["Reply to answer"].exists)
        snap("saved-history-before-removal")
        app.buttons["Remove message: Saved synthetic parent"].tap()
        let removeConfirmation = app.buttons["Remove from Mairon"]
        XCTAssertTrue(removeConfirmation.waitForExistence(timeout: 5), "removal confirmation should be shown")
        let cancel = app.buttons["Cancel"]
        if cancel.exists && cancel.isHittable {
            cancel.tap()
        } else {
            // The native popover has no Cancel action on this platform. The already-selected
            // Chat tab is outside the popover and tapping it only dismisses the confirmation.
            app.tabBars.buttons["Chat"].coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
        let dismissed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"),
                                                  object: removeConfirmation)
        XCTAssertEqual(XCTWaiter.wait(for: [dismissed], timeout: 5), .completed,
                       "dismissal must leave the saved history in place")
        XCTAssertTrue(app.staticTexts["Saved synthetic parent"].exists)
        XCTAssertTrue(app.staticTexts["Reply to answer"].exists)
        XCTAssertTrue(app.staticTexts["Saved synthetic nested child"].exists)
        app.buttons["Remove message: Saved synthetic parent"].tap()
        XCTAssertTrue(removeConfirmation.waitForExistence(timeout: 5))
        removeConfirmation.tap()
        XCTAssertTrue(app.staticTexts["Message removed"].waitForExistence(timeout: 6))
        XCTAssertFalse(app.staticTexts["Saved synthetic parent"].exists)
        XCTAssertFalse(app.staticTexts["Saved synthetic answer"].exists)
        XCTAssertTrue(app.staticTexts["Saved synthetic nested child"].exists)
        let screenshot = XCTAttachment(screenshot: app.screenshot())
        screenshot.name = "Saved Mairon after removal"
        screenshot.lifetime = .keepAlways
        add(screenshot)
        app.terminate()
        openSaved()
        XCTAssertTrue(app.staticTexts["Message removed"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["Saved synthetic nested child"].exists)
        XCTAssertFalse(app.staticTexts["Saved synthetic parent"].exists)
    }

    func testIPhoneKeyboardDismissesOnlyAfterSuccessfulChatSend() {
        for accepted in [true, false] {
            let app = XCUIApplication()
            app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
            app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
            app.launchEnvironment["MAIRON_UI_KEYBOARD_OUTCOME"] = accepted ? "accepted" : "not-sent"
            app.launchEnvironment["MAIRON_UI_FIXTURE_SESSION"] = UUID().uuidString
            app.launch()
            XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
            openTab(app, "Chat")
            let input = app.descendants(matching: .any)["lane-composer"].firstMatch
            let message = accepted ? "Synthetic successful keyboard send" : "Synthetic unsent draft"
            XCTAssertTrue(input.waitForExistence(timeout: 8))
            input.tap(); input.typeText(message)
            let keyboard = app.keyboards.firstMatch
            XCTAssertTrue(keyboard.waitForExistence(timeout: 7))
            app.buttons["lane-send"].tap()
            if accepted {
                XCTAssertTrue(app.staticTexts[message].waitForExistence(timeout: 7))
                let gone = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: keyboard)
                XCTAssertEqual(XCTWaiter.wait(for: [gone], timeout: 5), .completed)
            } else {
                XCTAssertTrue(app.staticTexts["Fixture: Nothing was sent."].waitForExistence(timeout: 7))
                XCTAssertTrue(keyboard.exists)
                XCTAssertEqual(input.value as? String, message)
                XCTAssertFalse(app.staticTexts[message].exists)
            }
            app.terminate()
        }
    }
}

extension ConversationUITests {
    func testLocalDecisionPreview() {
        let app = fixtureApp("decision-queue")
        openTab(app, "Cards")
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = "DecisionPreview"
        shot.lifetime = .keepAlways
        add(shot)
        XCTAssertTrue(app.staticTexts["Confirm fallback checkout"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["If unanswered: Wait without changing files."].exists)
    }
}
