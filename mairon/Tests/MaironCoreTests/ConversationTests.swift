import Foundation
import XCTest
@testable import MaironCore

final class ConversationTests: XCTestCase {
    func testDuplicateCommandStaysOneRowUntilAccepted() {
        var chat = Conversation()
        chat.enqueue(id: "command-1", text: "Run fixtures")
        chat.enqueue(id: "command-1", text: "Run fixtures")
        XCTAssertEqual(chat.messages.count, 1)
        XCTAssertEqual(chat.messages.first?.delivery, .pending)
        chat.acknowledge(id: "command-1")
        XCTAssertEqual(chat.messages.first?.delivery, .accepted)
    }

    func testAmbiguityAndDeniedHaveExplicitRecoveryAndEmptyIsNotOffline() {
        var chat = Conversation()
        XCTAssertEqual(chat.status, .empty)
        chat.offerExisting(workID: "W17")
        XCTAssertEqual(chat.status, .ambiguous("W17"))
        XCTAssertTrue(chat.messages.isEmpty)
        chat.resolve(.attach)
        XCTAssertEqual(chat.status, .ready)
        XCTAssertEqual(chat.workID, "W17")
        chat.setAccessDenied()
        XCTAssertEqual(chat.status, .denied)
        chat.enqueue(id: "not-authorized", text: "do not send")
        XCTAssertTrue(chat.messages.isEmpty)
        chat.setOffline(true)
        XCTAssertEqual(chat.status, .denied)
    }

    func testCreateChoiceAndStopRequireExplicitActionAndConfirmation() {
        var chat = Conversation()
        chat.offerExisting(workID: "W17")
        chat.resolve(.create)
        XCTAssertNil(chat.workID)
        XCTAssertFalse(chat.requestStop(workID: "W18"))
        chat.attach(workID: "W18")
        XCTAssertTrue(chat.requestStop(workID: "W18"))
        XCTAssertEqual(chat.stopStatus, .requested)
        chat.confirmStop(workID: "wrong")
        XCTAssertEqual(chat.stopStatus, .requested)
        chat.confirmStop(workID: "W18")
        XCTAssertEqual(chat.stopStatus, .confirmed)
    }

    func testFixtureClientSuppressesDuplicateSubmissionAndOfflineStaysPending() {
        var client = InstinctClient()
        XCTAssertFalse(client.submit(id: "c1", text: "test", connected: false))
        XCTAssertTrue(client.submit(id: "c1", text: "test", connected: true))
        XCTAssertFalse(client.submit(id: "c1", text: "test", connected: true))
        XCTAssertEqual(client.submissionCount, 1)
    }
    func testFixtureReviewHistoryReopensAndDoesNotTreatCorruptionAsEmpty() throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let url = directory.appending(path: "history.json")
        let store = ReviewHistoryFile(url: url)
        XCTAssertEqual(try store.load(), [])
        let card = ReviewCard(id: PullRequestID(repository: "example/review", number: 42),
                              title: "Example", head: String(repeating: "a", count: 40))
        var queue = ReviewQueue(cards: [card])
        try queue.record(.tap(.approve), for: card)
        try queue.record(.typed("request changes"), for: card)
        try store.save(queue.decisions)
        XCTAssertEqual(try ReviewHistoryFile(url: url).load(), queue.decisions)
        try Data("bad json".utf8).write(to: url)
        XCTAssertThrowsError(try ReviewHistoryFile(url: url).load())
    }
}
