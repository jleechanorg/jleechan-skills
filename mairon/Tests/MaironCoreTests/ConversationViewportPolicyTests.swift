import XCTest
@testable import MaironCore

final class ConversationViewportPolicyTests: XCTestCase {
    func testEmptyStartupWaitsForHydrationThenPositionsOnlyOnce() {
        var policy = ConversationViewportPolicy()
        XCTAssertEqual(policy.contentChanged(hasRows: false, nearTail: false, focused: false, active: true), .keepPosition)
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: false, focused: false, active: true), .positionInitialTail)
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: false, focused: false, active: true), .keepPosition)
    }

    func testRestoringForegroundAndBackgroundGrowthDoNotPullReaderToTail() {
        var policy = ConversationViewportPolicy()
        policy.readerDidNavigate()
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: true, focused: false, active: false), .keepPosition)
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: false, focused: false, active: true), .keepPosition)
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: true, focused: true, active: true), .keepPosition)
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: true, focused: false, active: true), .followVisibleTail)
        policy.beginVisit()
        XCTAssertEqual(policy.contentChanged(hasRows: true, nearTail: false, focused: false, active: true), .positionInitialTail)
    }

    func testUnknownOrDistantTailIsNotVisible() {
        XCTAssertFalse(ConversationViewportPolicy.isNearTail(tailY: nil, viewportHeight: 600))
        XCTAssertFalse(ConversationViewportPolicy.isNearTail(tailY: 660, viewportHeight: 600))
        XCTAssertFalse(ConversationViewportPolicy.isNearTail(tailY: .nan, viewportHeight: 600))
        XCTAssertTrue(ConversationViewportPolicy.isNearTail(tailY: 610, viewportHeight: 600))
    }
}
