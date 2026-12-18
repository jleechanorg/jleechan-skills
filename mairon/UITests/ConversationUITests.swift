import XCTest
import UIKit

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

    private func scrollFixtureApp(ownSendFixture: Bool = false, holdBefore: Bool = false, tallOldest: Bool = false, promoteLocal: Bool = false,
                                  restartWhileHeld: Bool = false, quoteWhileHeld: Bool = false, heldResize: Bool = false,
                                  visitPrepend: String? = nil, savedHistoryPane: Bool = false) -> (XCUIApplication, String) {
        let dir = "/tmp/mairon-scroll-fixture-\(UUID().uuidString)"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = "scroll-away"
        app.launchEnvironment["MAIRON_UI_FIXTURE_RELEASE_DIR"] = dir
        if holdBefore { app.launchEnvironment["MAIRON_UI_FIXTURE_HOLD_BEFORE"] = "1" }
        if heldResize { app.launchEnvironment["MAIRON_UI_FIXTURE_HELD_RESIZE"] = "1" }
        if let visitPrepend { app.launchEnvironment["MAIRON_UI_FIXTURE_VISIT_PREPEND"] = visitPrepend }
        if savedHistoryPane { app.launchEnvironment["MAIRON_UI_SAVED_HISTORY"] = UUID().uuidString }
        if restartWhileHeld { app.launchEnvironment["MAIRON_UI_FIXTURE_RESTART_WHILE_HELD"] = "1" }
        if quoteWhileHeld { app.launchEnvironment["MAIRON_UI_FIXTURE_QUOTE_WHILE_HELD"] = "1" }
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

    // On the fixture simulator the largest settled jitter was 0 pt and the largest
    // valid anchor delta was 0 pt. Keep one point of margin, with a 2 pt floor.
    private let readingAnchorTolerance: CGFloat = 2

    private func assertReadingAnchor(_ before: CGFloat, _ after: CGFloat, _ context: String, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertEqual(before, after, accuracy: readingAnchorTolerance, context, file: file, line: line)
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
        assertReadingAnchor(after, before, "view jumped away from the reading anchor")
        // The new row must still be reachable exactly once at the bottom.
        var down = 0
        while !syntheticRow(app, "m121").exists && down < 30 { app.swipeUp(); down += 1 }
        XCTAssertTrue(syntheticRow(app, "m121").exists)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Synthetic row m121")).count, 1)
    }

    func testReturningToChatPreservesReadingPositionWhenMoreRowsArrive() {
        let (app, dir) = scrollFixtureApp()
        defer { app.terminate(); try? FileManager.default.removeItem(atPath: dir) }
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let anchor = syntheticRow(app, "m104")
        var swipes = 0
        while !(anchor.exists && anchor.isHittable) && swipes < 12 { app.swipeDown(velocity: .slow); swipes += 1 }
        XCTAssertTrue(anchor.exists && anchor.isHittable)
        let before = settledMinY(anchor)
        XCUIDevice.shared.press(.home)
        app.activate()
        XCTAssertTrue(anchor.waitForExistence(timeout: 8), "foregrounding jumped away from the reader")
        assertReadingAnchor(before, settledMinY(anchor), "foregrounding moved the reading anchor")
        release(dir, 1, app: app)
        XCTAssertTrue(anchor.exists && anchor.isHittable, "refresh took the reader to the tail")
        assertReadingAnchor(before, settledMinY(anchor), "a new row moved the reading anchor after foregrounding")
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
        assertReadingAnchor(before, after, "prepend moved the reading position")
        // Feed the real settled baseline plus a deliberate former-limit drift through the same assertion.
        // The expected failure is strict: if this check stops rejecting 44 pt, the test itself fails.
        XCTExpectFailure("deliberate 44 pt reading-anchor drift must fail") {
            assertReadingAnchor(before, before + 44, "deliberate 44 pt reading-anchor drift")
        }
        // Earlier rows are reachable by ordinary navigation.
        var up = 0
        while !syntheticRow(app, "m95").exists && up < 20 { app.swipeDown(); up += 1 }
        XCTAssertTrue(syntheticRow(app, "m95").exists, "earlier rows not reachable")
    }

    /// No synthetic frame injection: rotate an iPad while the fixture holds the older response.
    func testHeldPrependRestoresCapturedFractionAfterViewportResize() throws {
        try XCTSkipUnless(UIDevice.current.userInterfaceIdiom == .pad, "Requires an iPad simulator with landscape support")
        continueAfterFailure = false
        XCUIDevice.shared.orientation = .portrait
        defer { XCUIDevice.shared.orientation = .portrait }
        let (app, dir) = scrollFixtureApp(holdBefore: true, heldResize: true)
        defer { app.terminate(); try? FileManager.default.removeItem(atPath: dir) }
        if !app.buttons["lane-recipient-header"].waitForExistence(timeout: 5) {
            let chat = app.buttons["Chat"].firstMatch
            XCTAssertTrue(chat.waitForExistence(timeout: 5), app.debugDescription)
            chat.tap()
        }
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !(earlier.exists && earlier.isHittable) && swipes < 30 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.exists && earlier.isHittable)
        let top = syntheticRow(app, "m101")
        XCTAssertTrue(top.waitForExistence(timeout: 5))
        _ = settledMinY(top)
        earlier.tap()
        func fixtureValues(_ step: String) throws -> [String] {
            let name = "held-resize-\(step)"
            waitForMarker(dir, name)
            return try String(contentsOfFile: dir + "/" + name, encoding: .utf8).split(separator: " ").map(String.init)
        }
        let capture = try fixtureValues("captured")
        XCTAssertEqual(capture.count, 4)
        let minY = try XCTUnwrap(Double(capture[1]))
        let rowHeight = try XCTUnwrap(Double(capture[2]))
        let oldViewport = try XCTUnwrap(Double(capture[3]))
        snap("held-resize-portrait")
        XCUIDevice.shared.orientation = .landscapeLeft
        let resized = try fixtureValues("resized")
        let resizedViewport = try XCTUnwrap(Double(resized.first ?? ""))
        XCTAssertGreaterThan(abs(resizedViewport - oldViewport), 100, "the transcript must resize while the older page is held")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir + "/applied-first-m91"), "the prepend must still be held after the resize")
        FileManager.default.createFile(atPath: dir + "/release-before", contents: Data())
        waitForMarker(dir, "applied-first-m91")
        let restored = try fixtureValues("restored")
        XCTAssertEqual(restored.count, 3)
        XCTAssertEqual(restored[0], capture[0], "restore must retain the captured row")
        let newViewport = try XCTUnwrap(Double(restored[1]))
        let appliedFraction = try XCTUnwrap(Double(restored[2]))
        XCTAssertGreaterThan(abs(newViewport - oldViewport), 100)
        XCTAssertGreaterThan(min(oldViewport, newViewport), rowHeight + 1)
        let expected = minY / (oldViewport - rowHeight)
        let wrong = minY / (newViewport - rowHeight)
        print("HELD_RESIZE old=\(oldViewport) new=\(newViewport) row=\(capture[0]) y=\(minY) height=\(rowHeight) expected=\(expected) wrong=\(wrong) applied=\(appliedFraction)")
        XCTAssertGreaterThan(abs(expected - wrong), 0.008, "fixture must distinguish the old and new viewport calculations")
        let anchor = syntheticRow(app, capture[0])
        _ = settledMinY(anchor)
        XCTAssertTrue(anchor.exists && anchor.isHittable, "the captured row must still be visible after the prepend")
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "Synthetic row m101")).count, 1)
        snap("held-resize-landscape-after-prepend")
        XCTAssertEqual(appliedFraction, expected, accuracy: 0.002, "restore must use the captured viewport, not the resized viewport")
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

    func testHeldEarlierPageCannotClearNewerEpoch() {
        let (app, dir) = scrollFixtureApp(holdBefore: true, restartWhileHeld: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !earlier.isHittable && swipes < 30 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.isHittable)
        earlier.tap()
        waitForMarker(dir, "started-before")
        FileManager.default.createFile(atPath: dir + "/release-1", contents: Data())
        waitForMarker(dir, "applied-last-m220")
        let fresh = syntheticRow(app, "m220")
        XCTAssertTrue(fresh.waitForExistence(timeout: 10), "new epoch must land before releasing stale page")
        FileManager.default.createFile(atPath: dir + "/release-before", contents: Data())
        let deadline = Date().addingTimeInterval(6)
        while !FileManager.default.fileExists(atPath: dir + "/earlier-finished-m220") &&
              !FileManager.default.fileExists(atPath: dir + "/earlier-finished-empty") && Date() < deadline {
            usleep(100_000)
        }
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir + "/earlier-finished-m220"),
                      "late older-page handler must leave the new epoch's store intact")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir + "/applied-first-m91"))
        XCTAssertTrue(fresh.exists)
        snap("held-earlier-new-epoch-preserved")
    }

    func testHeldPrependCannotMutateReturnVisitAndRetryUsesOriginalCursor() throws {
        try verifySuspendedPrependAcrossLaneVisits("success")
    }

    func testHeldPrependFailureDoesNotSurfaceOnReturnVisit() throws {
        try verifySuspendedPrependAcrossLaneVisits("error")
    }

    func testOldPrependCannotClearCurrentVisitLoading() throws {
        try verifySuspendedPrependAcrossLaneVisits("success", retryBeforeRelease: true)
    }

    func testHeldPrependCannotMutateReturnedMessagesPane() throws {
        try verifySuspendedPrependAcrossLaneVisits("success", switchPane: true)
    }

    func testHeldPrependFailureDoesNotSurfaceOnReturnedMessagesPane() throws {
        try verifySuspendedPrependAcrossLaneVisits("error", switchPane: true)
    }

    func testOldPrependCannotClearReturnedMessagesPaneLoading() throws {
        try verifySuspendedPrependAcrossLaneVisits("success", retryBeforeRelease: true, switchPane: true)
    }

    private func verifySuspendedPrependAcrossLaneVisits(_ outcome: String, retryBeforeRelease: Bool = false,
                                                         switchPane: Bool = false) throws {
        continueAfterFailure = false
        let (app, dir) = scrollFixtureApp(visitPrepend: outcome, savedHistoryPane: switchPane)
        defer { app.terminate(); try? FileManager.default.removeItem(atPath: dir) }
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        func earlierButton() {
            for _ in 0..<30 where !earlier.isHittable { app.swipeDown() }
            XCTAssertTrue(earlier.isHittable, "Load Earlier must be reachable")
        }
        func release(_ n: Int) {
            FileManager.default.createFile(atPath: dir + "/release-visit-before-\(n)", contents: Data())
        }
        func cursor(_ n: Int) throws -> String {
            let marker = "visit-before-\(n)"
            waitForMarker(dir, marker)
            return try String(contentsOfFile: dir + "/" + marker, encoding: .utf8)
        }
        earlierButton()
        earlier.tap()
        let oldCursor = try cursor(1)
        XCTAssertNotEqual(oldCursor, "missing")
        if switchPane {
            let picker = app.segmentedControls["saved-history-view-picker"]
            XCTAssertTrue(picker.waitForExistence(timeout: 5))
            picker.buttons["Mairon"].tap()
            XCTAssertTrue(syntheticRow(app, "m120").waitForNonExistence(timeout: 6), "Saved must leave the Messages transcript")
            picker.buttons["Messages"].tap()
        } else {
            chooseLane(app, "Mac orchestrator")
            XCTAssertTrue(syntheticRow(app, "m120").waitForNonExistence(timeout: 6), "Mac must leave the Instinct transcript")
            chooseLane(app, "Instinct")
        }
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 10))
        if retryBeforeRelease {
            earlierButton()
            XCTAssertTrue(earlier.isEnabled, "the new visit must not inherit an old loading lock")
            earlier.tap()
            let newCursor = try cursor(2)
            XCTAssertEqual(newCursor, oldCursor)
        }
        release(1)
        waitForMarker(dir, "earlier-finished-m120")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir + "/applied-first-m81"),
                       "obsolete prepend consumed the returned visit's cursor")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir + "/visit-obsolete-notice"),
                       "obsolete failure surfaced in the returned visit")
        earlierButton()
        if retryBeforeRelease {
            XCTAssertFalse(earlier.isEnabled, "old completion cleared the current visit's loading lock")
        } else {
            XCTAssertTrue(earlier.isEnabled, "quietly discarded response must leave an explicit retry available")
            earlier.tap()
            let newCursor = try cursor(2)
            XCTAssertEqual(newCursor, oldCursor, "explicit retry must request the same cursor")
        }
        release(2)
        waitForMarker(dir, "applied-first-m91")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir + "/applied-first-m81"))
        snap("fresh-visit-prepend-applied")
    }

    func testQuoteJumpWinsWhileEarlierPageIsHeld() {
        let (app, dir) = scrollFixtureApp(holdBefore: true, quoteWhileHeld: true)
        openTab(app, "Chat")
        XCTAssertTrue(syntheticRow(app, "m120").waitForExistence(timeout: 15))
        let earlier = app.buttons["thread-load-earlier"]
        var swipes = 0
        while !earlier.isHittable && swipes < 30 { app.swipeDown(); swipes += 1 }
        XCTAssertTrue(earlier.isHittable)
        let quote = app.buttons["thread-quote-m104"]
        XCTAssertTrue(quote.isHittable, "quote must be visible before capturing the older-page anchor")
        earlier.tap()
        quote.tap()
        let target = syntheticRow(app, "m115")
        XCTAssertTrue(target.waitForExistence(timeout: 5))
        let afterQuote = settledMinY(target)
        XCTAssertTrue(target.isHittable, "the quote jump must actually settle at the target")
        FileManager.default.createFile(atPath: dir + "/release-before", contents: Data())
        waitForMarker(dir, "earlier-finished-m120")
        guard target.waitForExistence(timeout: 3), target.isHittable else {
            XCTFail("older prepend undid quote navigation")
            return
        }
        let afterPrepend = settledMinY(target)
        assertReadingAnchor(afterQuote, afterPrepend, "late page moved away from the explicit quote jump")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir + "/applied-first-m91"), "the superseded request must not advance paging")
        snap("held-earlier-quote-navigation-preserved")
        var returns = 0
        while !earlier.isHittable && returns < 30 { app.swipeDown(); returns += 1 }
        XCTAssertTrue(earlier.isHittable, "manual paging must still be available from the same cursor")
        earlier.tap()
        waitForMarker(dir, "applied-first-m91")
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
        assertReadingAnchor(after, before, "relay promotion of the local fallback moved the parked reader")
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

    func testFocusedEditorAndViewportSurviveRealRefreshHandlers() {
        let app = fixtureApp("populated", lanes: true, extraEnv: [
            "MAIRON_UI_EDITOR_REFRESH_PROOF": "1", "MAIRON_UI_FIXTURE_SESSION": UUID().uuidString
        ])
        openTab(app, "Chat")
        let prepare = app.buttons["editor-proof-prepare"]
        XCTAssertTrue(prepare.waitForExistence(timeout: 12))
        prepare.tap()
        let field = app.descendants(matching: .any)["lane-composer"].firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 8))
        field.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5))
        // The fixture must not assume preparing rows auto-scrolls to the tail. Use an
        // actually visible fixed row after focusing; keep checking that same row on refresh.
        let visibleRows = app.staticTexts.matching(NSPredicate(
            format: "label == %@ OR label BEGINSWITH %@", "Viewport reference row", "Synthetic history "
        ))
        XCTAssertTrue(visibleRows.firstMatch.waitForExistence(timeout: 5))
        guard let visibleRow = visibleRows.allElementsBoundByIndex.first(where: { $0.isHittable }) else {
            XCTFail("fixture must start with a visible reading reference")
            return
        }
        let anchor = app.staticTexts[visibleRow.label].firstMatch
        let before = settledMinY(anchor)
        XCTAssertTrue(anchor.isHittable, "the baseline must include a visible reading reference")
        field.typeText("Fresh live draft")
        snap("phase-a-focused-before")
        XCTAssertTrue(app.staticTexts["Refresh applied"].firstMatch.waitForExistence(timeout: 12))
        sleep(1)
        let after = anchor.frame.minY
        let value = field.value as? String
        let focused = app.keyboards.firstMatch.exists
        let visible = anchor.isHittable
        snap("phase-a-focused-after")
        print("PHASE-A-METRICS draft=\(value ?? "missing") keyboard=\(focused) visible=\(visible) anchorBefore=\(before) anchorAfter=\(after)")
        continueAfterFailure = true
        XCTAssertEqual(value, "Fresh live draft", "same-lane refresh must not hydrate the focused editor")
        XCTAssertTrue(focused, "refresh must not dismiss the active editor")
        XCTAssertTrue(visible, "tail insertion must not scroll the reading reference away")
        XCTAssertEqual(after, before, accuracy: 2, "the active reading reference must not jump to the tail")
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

    func testMixedChronologyKeepsNativeNestedReplyWithParent() {
        let app = fixtureApp("populated", lanes: true, extraEnv: [
            "MAIRON_UI_FIXTURE_REPLY_THREAD": "1", "MAIRON_UI_FIXTURE_THREAD": "mixed-local-layout"
        ])
        openTab(app, "Chat")
        let parent = app.staticTexts["Parent question"].firstMatch
        let kid = app.staticTexts["Child follow-up"].firstMatch
        let synced = app.staticTexts["Independent synced row"].firstMatch
        let other = app.staticTexts["Unrelated later message"].firstMatch
        XCTAssertTrue(synced.waitForExistence(timeout: 8))
        XCTAssertTrue(parent.exists && kid.exists && other.exists)
        XCTAssertTrue(app.staticTexts["1 reply in thread"].exists)
        XCTAssertTrue(app.descendants(matching: .any)["lane-thread-child"].firstMatch.exists)
        let positions = [parent, kid, synced, other].map { $0.frame.midY }
        print("Mixed order y(parent, child, synced, next root)=\(positions)")
        XCTAssertTrue(zip(positions, positions.dropFirst()).allSatisfy { $0.0 < $0.1 },
                      "keep the subtree intact while placing the synced row before the next root")
        snap("ordering-hotfix-keeps-native-subtree")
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

    func testReplyShowsTrackedCaption() {
        let app = fixtureApp("populated", lanes: true, thread: true)
        openTab(app, "Chat")
        let caption = app.descendants(matching: .any)["thread-track-fx-answer"].firstMatch
        XCTAssertTrue(caption.waitForExistence(timeout: 10))
        XCTAssertEqual(caption.label, "Tracked bd-abc1")
        let captions = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "Tracked "))
        XCTAssertEqual(captions.count, 1, "only the tracked Instinct answer has a caption")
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
        app.buttons["Cancel"].tap()
        XCTAssertTrue(app.staticTexts["Saved synthetic parent"].exists)
        app.buttons["Remove message: Saved synthetic parent"].tap()
        app.buttons["Remove from Mairon"].tap()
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
