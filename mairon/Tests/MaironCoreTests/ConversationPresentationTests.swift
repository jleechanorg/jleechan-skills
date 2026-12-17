import XCTest
@testable import MaironCore

final class ConversationPresentationTests: XCTestCase {
    func testFocusedDraftCannotBeHydratedBySameLaneRefresh() {
        XCTAssertFalse(ConversationPresentation.shouldRestoreDraft(focused: true, liveScope: "a/instinct", requestedScope: "a/instinct"))
        XCTAssertTrue(ConversationPresentation.shouldRestoreDraft(focused: true, liveScope: "a/instinct", requestedScope: "a/another-lane"))
        XCTAssertTrue(ConversationPresentation.shouldRestoreDraft(focused: false, liveScope: "a/instinct", requestedScope: "a/instinct"))
    }

    func testOutgoingHoldsIdentityAndPositionWhenRelayAcknowledgesLate() {
        let id = UUID(uuidString: "00000000-0000-4000-8000-000000000011")!
        let before = ThreadItem(guid: "before", ts: 10)
        let after = ThreadItem(guid: "after", ts: 30)
        let ack = ThreadItem(guid: "server", ts: 90, fromMe: true, text: "synthetic", origin: "mairon",
                             turn: ThreadTurnRef(id: id.uuidString, state: "accepted"))
        let positions = [id: LocalConversationPosition(sentAt: 20)]
        let pending = ConversationPresentation.rows(relay: [before, after], outgoing: [id], answers: [], positions: positions)
        let settled = ConversationPresentation.rows(relay: [before, after, ack], outgoing: [], answers: [], positions: positions)
        XCTAssertEqual(pending.map(\.timestamp), [10, 20, 30])
        XCTAssertEqual(settled.map(\.id), pending.map(\.id))
        XCTAssertEqual(settled.map(\.timestamp), pending.map(\.timestamp))
        XCTAssertEqual(settled[1].content, .relay(ack))
    }

    func testExternalAndAmbiguousIDsDoNotClaimLocalPlacement() {
        let id = UUID(uuidString: "00000000-0000-4000-8000-000000000012")!
        let ref = ThreadTurnRef(id: id.uuidString, state: "accepted")
        let positions = [id: LocalConversationPosition(sentAt: 5)]
        let unrelated = ThreadItem(guid: "outside", ts: 10, fromMe: true, origin: "external", turn: ref)
        let twinA = ThreadItem(guid: "a", ts: 20, fromMe: true, origin: "mairon", turn: ref)
        let twinB = ThreadItem(guid: "b", ts: 30, fromMe: true, origin: "mairon", turn: ref)
        let rows = ConversationPresentation.rows(relay: [twinB, unrelated, twinA], outgoing: [], answers: [], positions: positions)
        XCTAssertEqual(rows.map(\.timestamp), [10, 20, 30])
        XCTAssertEqual(Set(rows.map(\.id)).count, 3)
    }
}
