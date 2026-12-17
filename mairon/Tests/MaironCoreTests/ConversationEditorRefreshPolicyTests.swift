import XCTest
@testable import MaironCore

final class ConversationEditorRefreshPolicyTests: XCTestCase {
    func testBackgroundRefreshDoesNotHydrateFocusedSameLane() {
        XCTAssertFalse(ConversationEditorRefreshPolicy.shouldHydrate(focused: true, liveScope: "a/instinct", requestedScope: "a/instinct"))
        XCTAssertTrue(ConversationEditorRefreshPolicy.shouldHydrate(focused: false, liveScope: "a/instinct", requestedScope: "a/instinct"))
        XCTAssertTrue(ConversationEditorRefreshPolicy.shouldHydrate(focused: true, liveScope: "a/instinct", requestedScope: "a/other"))
    }

    func testAutomaticBottomFollowIsSuspendedOnlyWhileEditing() {
        XCTAssertFalse(ConversationEditorRefreshPolicy.mayFollowTail(focused: true))
        XCTAssertTrue(ConversationEditorRefreshPolicy.mayFollowTail(focused: false))
    }
}
