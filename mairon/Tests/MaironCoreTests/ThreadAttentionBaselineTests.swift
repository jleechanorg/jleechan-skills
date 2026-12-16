import XCTest
@testable import MaironCore

final class ThreadAttentionBaselineTests: XCTestCase {
    func testRestartWithAfterCursorKeepsTwoNewRepliesFresh() throws {
        let cached: Set<String> = ["already-cached"]

        XCTAssertTrue(ThreadAttentionBaseline.isHistorical(
            guid: "already-cached", cachedGUIDs: cached, request: .after, needsBaseline: true
        ))
        XCTAssertFalse(ThreadAttentionBaseline.isHistorical(
            guid: "new-arrival-1", cachedGUIDs: cached, request: .after, needsBaseline: true
        ))
        XCTAssertFalse(ThreadAttentionBaseline.isHistorical(
            guid: "new-arrival-2", cachedGUIDs: cached, request: .after, needsBaseline: true
        ))
        XCTAssertTrue(ThreadAttentionBaseline.completes(
            kind: .after, persisted: true, stale: false, reset: false, epochChanged: false
        ))

        var index = Attention()
        _ = index.apply(scope: "pairing-a", replies: [
            Attention.Reply(route: "instinct", guid: "already-cached", historical: true)
        ])
        let restarted = try JSONDecoder().decode(Attention.self, from: JSONEncoder().encode(index))
        var restored = restarted
        let arrivals = ["new-arrival-1", "new-arrival-2"].map { guid in
            Attention.Reply(route: "instinct", guid: guid,
                            historical: ThreadAttentionBaseline.isHistorical(
                                guid: guid, cachedGUIDs: cached, request: .after, needsBaseline: true
                            ))
        }
        let result = restored.apply(scope: "pairing-a", replies: arrivals)
        XCTAssertEqual(result.unread, 2)
        XCTAssertEqual(result.alerts, 2)
    }

    func testUnverifiedOrChangedCacheIdentityCannotReusePriorTranscriptKey() {
        let first = ThreadCacheIdentity(origin: "relay", pairing: "account-a", revision: "lane-r1")
        let same = ThreadCacheIdentity(origin: "relay", pairing: "account-a", revision: "lane-r1")
        let otherPairing = ThreadCacheIdentity(origin: "relay", pairing: "account-b", revision: "lane-r1")
        let otherRevision = ThreadCacheIdentity(origin: "relay", pairing: "account-a", revision: "lane-r2")

        XCTAssertEqual(first.transcriptKey, same.transcriptKey)
        XCTAssertEqual(first.laneMessagesKey("instinct"), same.laneMessagesKey("instinct"))
        XCTAssertNotEqual(first.transcriptKey, otherPairing.transcriptKey)
        XCTAssertNotEqual(first.laneMessagesKey("instinct"), otherPairing.laneMessagesKey("instinct"))
        XCTAssertNotEqual(first.transcriptKey, otherRevision.transcriptKey)
        XCTAssertNotEqual(first.laneMessagesKey("instinct"), otherRevision.laneMessagesKey("instinct"))
        XCTAssertNotEqual(first.transcriptKey, "mairon.thread.v1.relay")
        XCTAssertNotEqual(first.laneMessagesKey("instinct"), "mairon.threads.relay.instinct")
    }
}
