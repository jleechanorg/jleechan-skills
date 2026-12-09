import MaironCore
import XCTest

final class ReviewQueueTests: XCTestCase {
    private let pull = PullRequestID(repository: "example/review", number: 42)

    private func card(_ character: String) -> ReviewCard {
        ReviewCard(id: pull, title: "Example review", head: String(repeating: character, count: 40))
    }

    func testTapRecordsDisplayedRevision() throws {
        let current = card("a")
        var queue = ReviewQueue(cards: [current])
        let decision = try queue.record(.tap(.approve), for: current)
        XCTAssertEqual(decision.pullRequest, pull)
        XCTAssertEqual(decision.head, current.head)
        XCTAssertEqual(decision.action, .approve)
    }

    func testTypedActionRecordsDisplayedRevision() throws {
        let current = card("a")
        var queue = ReviewQueue(cards: [current])
        let decision = try queue.record(.typed(" Request Changes "), for: current)
        XCTAssertEqual(decision.head, current.head)
        XCTAssertEqual(decision.action, .requestChanges)
    }

    func testStaleTapDoesNotBindToNewHead() throws {
        try assertStale(.tap(.approve))
    }

    func testStaleTypedDecisionDoesNotBindToNewHead() throws {
        try assertStale(.typed("approve"))
    }

    func testUnrecognizedTextDoesNotRecordADecision() {
        let current = card("a")
        var queue = ReviewQueue(cards: [current])
        XCTAssertThrowsError(try queue.record(.typed("please look"), for: current)) {
            XCTAssertEqual($0 as? DecisionError, .unsupportedInput)
        }
        XCTAssertTrue(queue.decisions.isEmpty)
    }

    private func assertStale(_ input: DecisionInput) throws {
        let old = card("a")
        let updated = card("b")
        var queue = ReviewQueue(cards: [old])
        let oldDecision = try queue.record(.tap(.requestChanges), for: old)
        queue.replaceCards([updated])

        XCTAssertThrowsError(try queue.record(input, for: old)) {
            XCTAssertEqual($0 as? DecisionError, .staleCard)
        }
        XCTAssertEqual(queue.decisions, [oldDecision])
        let newDecision = try queue.record(input, for: updated)
        XCTAssertEqual(newDecision.head, updated.head)
        XCTAssertEqual(queue.decisions.map(\.head), [old.head, updated.head])
    }
}
