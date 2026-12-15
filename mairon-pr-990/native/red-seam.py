from pathlib import Path
import sys
r = Path(sys.argv[1]); path = r/'Sources/Mairon/LaneThreads.swift'; s = path.read_text()
old='''        return { UIFixtureThread.serve($0, includeLinks: Self.chatLinkFixture, includeUncertain: fixture == "uncertain") }'''
new='''        #if MAIRON_UI_TEST_FIXTURES
        if fixture == "relay-downgrade" {
            return { request in
                if request.kind == .after {
                    try await Task.sleep(for: .seconds(3))
                    throw InstinctClientError.threadUnsupported
                }
                return UIFixtureThread.serve(request, includeLinks: true, includeUncertain: false)
            }
        }
        #endif
''' + old
assert s.count(old) == 1; path.write_text(s.replace(old,new))
path = r/'UITests/ConversationUITests.swift'; s = path.read_text()
old='    func testInstinctThreadShowsMessagesSentOutsideMaironAndPagesEarlier() {'
new='''    func testRelayDowngradeKeepsLatestSyncedConversation() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["MAIRON_UI_FIXTURE_STATE"] = "populated"
        app.launchEnvironment["MAIRON_UI_FIXTURE_LANES"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_CHAT_LINKS"] = "1"
        app.launchEnvironment["MAIRON_UI_FIXTURE_THREAD"] = "relay-downgrade"
        app.launch()
        openTab(app, "Chat")
        let latest = app.staticTexts["Sent from another device"]
        XCTAssertTrue(latest.waitForExistence(timeout: 10), "The initial canonical history must render")
        snap("before-relay-downgrade")
        let disappears = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: latest)
        let outcome = XCTWaiter.wait(for: [disappears], timeout: 5)
        snap("after-relay-downgrade")
        XCTAssertEqual(outcome, .timedOut, "An unsupported history response must not drop already-synced rows and fall back to old local turns")
    }

''' + old
assert s.count(old) == 1; path.write_text(s.replace(old,new))
