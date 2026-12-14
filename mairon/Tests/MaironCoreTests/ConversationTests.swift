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

    func testLiveRequestsUseTheSupervisorContractAndIdempotentCommandIDs() throws {
        let id = UUID(uuidString: "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")!
        let encoder = JSONEncoder()
        let submit = try JSONSerialization.jsonObject(with: encoder.encode(
            WorkRequest.submit(id: id, kind: "recovery", host: "linux", payload: "Run recovery tests")
        )) as! [String: String]
        XCTAssertEqual(submit["op"], "submit")
        XCTAssertEqual(submit["id"], "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        XCTAssertEqual(submit["kind"], "recovery")
        XCTAssertEqual(submit["host"], "linux")
        XCTAssertEqual(submit["payload"], "Run recovery tests")

        let list = try JSONSerialization.jsonObject(with: encoder.encode(WorkRequest.list())) as! [String: Any]
        XCTAssertEqual(list["op"] as? String, "list")
        XCTAssertEqual(list.count, 1)
        let stop = try JSONSerialization.jsonObject(with: encoder.encode(WorkRequest.stop(id: "w-17"))) as! [String: String]
        XCTAssertEqual(stop, ["op": "stop", "id": "w-17"])
    }

    func testPendingLiveSubmissionRoundTripsImmutableRetryIdentityAndBody() throws {
        let id = UUID(uuidString: "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")!
        let pending = PendingWorkSubmission(
            id: id,
            endpoint: "https://example.invalid:8443",
            host: "mac",
            kind: "recovery",
            payload: "Run the queued recovery test"
        )

        let restored = try PendingWorkSubmission.decode(pending.encoded())
        XCTAssertEqual(restored, pending)
        XCTAssertEqual(restored.request.id, id.uuidString.lowercased())
        XCTAssertEqual(restored.request.host, "mac")
        XCTAssertEqual(restored.request.kind, "recovery")
        XCTAssertEqual(restored.request.payload, "Run the queued recovery test")
        XCTAssertEqual(
            PendingWorkSubmission.validatedEndpoint(" https://example.invalid:8443 "),
            "https://example.invalid:8443"
        )
        XCTAssertNil(PendingWorkSubmission.validatedEndpoint("https://user:pass@example.invalid"))
        XCTAssertNil(PendingWorkSubmission.validatedEndpoint("https://example.invalid?token=secret"))

        XCTAssertNil(PendingWorkSubmission.validatedEndpoint("https://example.invalid/base"))
        XCTAssertNil(PendingWorkSubmission.validatedEndpoint("https://example.invalid/v1/work"))
        XCTAssertNil(PendingWorkSubmission.validatedEndpoint("https:///"))
        XCTAssertEqual(PendingWorkSubmission.validatedEndpoint("https://example.invalid:8443/"),
                       "https://example.invalid:8443/")

        let transferred = try JSONDecoder().decode(WorkItem.self, from: Data(#"{"id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","kind":"recovery","host":"linux","submitted_host":"mac","payload":"Run the queued recovery test","status":"complete","updated_at":100}"#.utf8))
        XCTAssertTrue(restored.matches(transferred))
        let original = try JSONDecoder().decode(WorkItem.self, from: Data(#"{"id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","kind":"recovery","host":"mac","payload":"Run the queued recovery test","status":"complete","updated_at":100}"#.utf8))
        XCTAssertTrue(restored.matches(original))
    }

    func testInstinctHandoffsRequestLiveProofAndPreserveMessage() throws {
        let handbook = "https://github.com/jleechanorg/roadmap/blob/main/operations/dot-operator-manual.md#instinct-startup-and-reconnect--december-13-2026"
        for draft in ["Check café & #42?\nKeep A=B.", "Please reply MAIRON test-42 | followed by your status for this work ID."] {
            let url = try XCTUnwrap(InstinctMessageHandoff.url(contact: " +15551234567 ", message: " \(draft) "))
            let parts = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
            XCTAssertEqual(parts.scheme, "sms")
            XCTAssertEqual(parts.path, "+15551234567")
            XCTAssertNil(parts.fragment)
            XCTAssertEqual(parts.queryItems?.map(\.name), ["body"])
            let body = try XCTUnwrap(parts.queryItems?.first?.value)
            XCTAssertTrue(body.hasPrefix("Act on the requested outcome now."))
            let sections = body.components(separatedBy: "\n\n")
            XCTAssertTrue(sections.first?.contains("dot/AGENTS.md#act-dont-ask") == true)
            XCTAssertTrue(sections.first?.contains("Instinct inference only") == true)
            XCTAssertTrue(sections.first?.contains("Tailscale") == true)
            XCTAssertEqual(sections.dropFirst().first, draft)
            XCTAssertTrue(body.contains("tailscale ping --c 1 --timeout 5s"))
            XCTAssertTrue(body.contains(handbook))
            XCTAssertEqual(InstinctMessageHandoff.url(contact: "+15551234567", message: body), url)
        }
        for invalid in ["+15551234567,+15550000000", "peer@example.org;other@example.org", "//other", "peer?body=override"] {
            XCTAssertNil(InstinctMessageHandoff.url(contact: invalid, message: "task"))
        }
        XCTAssertNil(InstinctMessageHandoff.url(contact: "+15551234567", message: "  "))
        XCTAssertNil(InstinctMessageHandoff.url(contact: " ", message: "test"))
    }

    func testWorkProposalDisplaysVerifiedStatusOnlyForMatchingEvidence() throws {
        let encodedJob = #"{"id":"job-42","kind":"agent","host":"mac","payload":"Fix the bug","status":"complete","updated_at":100,"proposal":true,"evidence":[{"sha256":"evidence-1","at":100,"value":{"output":"candidate"}}],"verification":{"outcome":"verified","evidence_sha256":"evidence-1","source_sha256":"source-1","candidate_sha256":"candidate-1","regression_sha256":"test-1","revision":"abcdef0","summary":"Regression passes"}}"#
        let job = try JSONDecoder().decode(WorkItem.self, from: Data(encodedJob.utf8))
        let roundTrip = try JSONSerialization.jsonObject(with: JSONEncoder().encode(job)) as! [String: Any]
        XCTAssertEqual(roundTrip["proposal"] as? Bool, true)
        let verification = roundTrip["verification"] as? [String: Any]
        XCTAssertEqual(verification?["outcome"] as? String, "verified")
        XCTAssertEqual(verification?["evidence_sha256"] as? String, "evidence-1")
        XCTAssertEqual(verification?["summary"] as? String, "Regression passes")
        XCTAssertEqual(job.displayStatus, "Verified repair · Regression passes")

        let stale = encodedJob.replacingOccurrences(of: #""sha256":"evidence-1""#,
                                                   with: #""sha256":"old-evidence""#)
        XCTAssertEqual(try JSONDecoder().decode(WorkItem.self, from: Data(stale.utf8)).displayStatus,
                       "Proposal · unverified")

        let rejected = encodedJob.replacingOccurrences(of: "verified", with: "rejected")
            .replacingOccurrences(of: "Regression passes", with: "Regression failed")
        XCTAssertEqual(try JSONDecoder().decode(WorkItem.self, from: Data(rejected.utf8)).displayStatus,
                       "Rejected proposal · Regression failed")

        let legacy = try JSONDecoder().decode(WorkItem.self, from: Data(
            #"{"id":"legacy","kind":"recovery","host":"linux","payload":"Run","status":"complete","updated_at":100}"#.utf8
        ))
        XCTAssertEqual(legacy.displayStatus, "complete")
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
