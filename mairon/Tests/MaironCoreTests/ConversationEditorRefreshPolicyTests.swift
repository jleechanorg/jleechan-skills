import XCTest
@testable import MaironCore

final class ConversationEditorRefreshPolicyTests: XCTestCase {
    func testCachedRecipientCannotAcceptDraftEditsBeforeValidation() {
        XCTAssertFalse(ConversationEditorRefreshPolicy.mayEditDraft(hasLane: true, hasValidatedClient: false))
        XCTAssertTrue(ConversationEditorRefreshPolicy.mayEditDraft(hasLane: true, hasValidatedClient: true))
        XCTAssertFalse(ConversationEditorRefreshPolicy.mayEditDraft(hasLane: false, hasValidatedClient: true))
        XCTAssertTrue(ConversationEditorRefreshPolicy.mayEditDraft(hasLane: true, hasValidatedClient: false, isFixture: true))
    }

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
