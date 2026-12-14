import Foundation
import XCTest
@testable import MaironCore

final class ConversationTests: XCTestCase {
    func testLaneDecodesOptionalAccountNameAndEmail() throws {
        let data = try JSONSerialization.data(withJSONObject: ["lanes": [
            ["id": "dot", "name": "Dot", "kind": "dot", "online": true,
             "account_name": "Example Dot", "account_email": "dot@example.invalid"],
            ["id": "assistant", "name": "Assistant", "kind": "https", "online": true,
             "account_name": "Example Assistant"],
            ["id": "linux", "name": "Linux", "kind": "https", "online": false]
        ]])
        let lanes = try InstinctChatClient.decodeLanes(data)
        XCTAssertEqual(lanes[0].accountName, "Example Dot")
        XCTAssertEqual(lanes[0].accountEmail, "dot@example.invalid")
        XCTAssertEqual(lanes[0].accountLabel, "Example Dot · dot@example.invalid")
        XCTAssertEqual(lanes[1].accountLabel, "Example Assistant")
        XCTAssertNil(lanes[1].accountEmail)
        XCTAssertNil(lanes[2].accountName)
        XCTAssertNil(lanes[2].accountEmail)
        XCTAssertNil(lanes[2].accountLabel)
        // The cached destination list keeps the labels across launches.
        let cached = try JSONDecoder().decode([ChatLane].self, from: JSONEncoder().encode(lanes))
        XCTAssertEqual(cached, lanes)
    }

    func testSendsGoThroughTheRelayWheneverItIsReachable() {
        XCTAssertEqual(InstinctMessageHandoff.route(relayOnline: true, hasReply: false, hasAttachments: false), .relay)
        XCTAssertEqual(InstinctMessageHandoff.route(relayOnline: true, hasReply: true, hasAttachments: true), .relay)
        XCTAssertEqual(InstinctMessageHandoff.route(relayOnline: false, hasReply: false, hasAttachments: false), .messagesHandoff)
        XCTAssertEqual(InstinctMessageHandoff.route(relayOnline: false, hasReply: true, hasAttachments: false), .relay)
        XCTAssertEqual(InstinctMessageHandoff.route(relayOnline: false, hasReply: false, hasAttachments: true), .relay)
    }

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
        XCTAssertTrue(restored.matches(transferred, at: pending.endpoint))
        let original = try JSONDecoder().decode(WorkItem.self, from: Data(#"{"id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","kind":"recovery","host":"mac","payload":"Run the queued recovery test","status":"complete","updated_at":100}"#.utf8))
        XCTAssertTrue(restored.matches(original, at: pending.endpoint))
        XCTAssertFalse(restored.matches(original, at: "https://another.invalid"))
    }

    func testInstinctHandoffsRequestLiveProofAndPreserveMessage() throws {
        for draft in [" \nCheck café & #42? + keep A=B.\n ", "Please reply MAIRON test-42 | followed by your status for this work ID."] {
            let url = try XCTUnwrap(InstinctMessageHandoff.url(contact: " +15551234567 ", message: draft))
            let parts = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
            XCTAssertEqual(parts.scheme, "sms")
            XCTAssertEqual(parts.path, "+15551234567")
            XCTAssertNil(parts.fragment)
            XCTAssertEqual(parts.queryItems?.map(\.name), ["body"])
            let body = try XCTUnwrap(parts.queryItems?.first?.value)
            let lines = body.components(separatedBy: "\n")
            let correlation = try XCTUnwrap(lines.first)
            XCTAssertTrue(correlation.hasPrefix("MAIRON "))
            XCTAssertNotNil(UUID(uuidString: String(correlation.dropFirst(7))))
            XCTAssertTrue(body.contains("\(correlation) | <your reply>"))
            XCTAssertTrue(body.hasSuffix("\n\n" + draft))
            XCTAssertTrue(try XCTUnwrap(parts.percentEncodedQuery).contains("%20"))
            if draft.contains("+") {
                XCTAssertTrue(try XCTUnwrap(parts.percentEncodedQuery).contains("+"))
            }
        }
        for id in ["work-42", "job:1", "feature/fix", "job 42"] {
            let url = try XCTUnwrap(InstinctMessageHandoff.url(contact: "+15551234567", message: "Status?", id: id))
            let parts = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
            let body = try XCTUnwrap(parts.queryItems?.first(where: { $0.name == "body" })?.value)
            XCTAssertEqual(body.components(separatedBy: "\n").first, "MAIRON \(id)")
            XCTAssertTrue(body.contains("MAIRON \(id) | <your reply>"))
            XCTAssertEqual(body.components(separatedBy: "\n").count, 7, "five-line header, blank line, then the message")
            XCTAssertTrue(body.hasSuffix("\n\nStatus?"))
        }
        for id in ["id\nother", "id\rother", "id\u{0085}other", "id\u{2028}other",
                   "id\u{2029}other", "id|other", "id\u{0001}other"] {
            XCTAssertNil(InstinctMessageHandoff.url(contact: "+15551234567", message: "Status?", id: id))
        }
        for invalid in ["+15551234567,+15550000000", "peer@example.org;other@example.org", "//other", "peer?body=override"] {
            XCTAssertNil(InstinctMessageHandoff.url(contact: invalid, message: "task"))
        }
        XCTAssertNil(InstinctMessageHandoff.url(contact: "+15551234567", message: "  "))
        XCTAssertNil(InstinctMessageHandoff.url(contact: "+15551234567", message: ""))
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

final class PairingTests: XCTestCase {
    func testPairingConsumesOnceAndRejectsExpiredOrInvalidSetup() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("mairon-pair.json")
        let nonce = UUID().uuidString
        let bearer = String(repeating: "a", count: 40)
        func stage(_ expiry: Int, _ contact: String = "+15551234567") throws {
            try JSONSerialization.data(withJSONObject: [
                "nonce": nonce, "endpoint": "https://example.invalid:8443",
                "bearer": bearer, "contact": contact, "expires": expiry
            ]).write(to: file)
        }
        for (expiry, contact) in [(99, "peer@example.org"), (900, "peer@example.org"),
                                  (200, "first@example.org second@example.org")] {
            try stage(expiry, contact)
            XCTAssertThrowsError(try DevicePairing.consume(file, now: 100) { _, _ in XCTFail() })
            XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
        }
        try stage(200)
        XCTAssertThrowsError(try DevicePairing.consume(file, now: 100) { _, _ in
            throw InstinctClientError.missingCredential
        })
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
        try stage(200)
        let pair = try DevicePairing.consume(file, now: 100) { url, value in
            XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
            XCTAssertEqual(url.host, "example.invalid")
            XCTAssertEqual(value, bearer)
        }
        XCTAssertEqual(pair.contact, "+15551234567")
        XCTAssertEqual(pair.nonce, nonce)
        XCTAssertThrowsError(try DevicePairing.consume(file, now: 100) { _, _ in XCTFail() })
    }
}

private struct PairingTestStore: CredentialStore {
    func read() throws -> String? { "fixture" }
    func save(_ value: String) throws {}
}

private final class PairingListProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let url = request.url!
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(url.path, "/v1/work")
        if let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            let data = try? JSONSerialization.jsonObject(with: stream) as? [String: String]
            XCTAssertEqual(data, ["op": "list"])
        } else {
            XCTAssertEqual(try? JSONDecoder().decode([String: String].self, from: request.httpBody ?? Data()), ["op": "list"])
        }
        if url.host == "offline.invalid" {
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
            return
        }
        let response = HTTPURLResponse(url: url, statusCode: url.host == "denied.invalid" ? 401 : 200,
                                       httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        let body = url.host == "missing.invalid" ? "{}" : #"{"jobs":[]}"#
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

extension PairingTests {
    func testPairingChecksOnlyListAndDistinguishesEmptyFromFailure() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [PairingListProtocol.self]
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let result = URL.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: result) }
        for host in ["empty.invalid", "missing.invalid", "denied.invalid", "offline.invalid"] {
            let endpoint = URL(string: "https://" + host)!
            let pairing = DevicePairing(contact: "peer@example.org", endpoint: endpoint, nonce: UUID().uuidString)
            let client = InstinctClient(endpoint: endpoint, tokenStore: PairingTestStore(), session: session)
            let jobs = await pairing.check(using: client, result: result)
            let receipt = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: result)) as? [String: Any])
            XCTAssertEqual(receipt["nonce"] as? String, pairing.nonce)
            XCTAssertEqual(receipt["status"] as? String, host == "empty.invalid" ? "connected" : "offline")
            XCTAssertEqual(jobs?.count, host == "empty.invalid" ? 0 : nil)
        }
    }
}
