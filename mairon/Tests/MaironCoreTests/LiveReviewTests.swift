import Foundation
import XCTest
@testable import MaironCore

final class LiveReviewTests: XCTestCase {
    func testDecisionUsesOnlyDisplayedRepositoryNumberAndFullHead() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://example.test")!)
        func card(_ head: String, enabled: Bool = true) throws -> LiveCard {
            let input: [String: Any] = ["title":"Review", "repository":"owner/repo", "number":77,
                "head":head, "url":"https://github.com/owner/repo/pull/77",
                "workflow":"custom", "evidence":["checked"], "decisions":enabled]
            return try JSONDecoder().decode(LiveCard.self, from: JSONSerialization.data(withJSONObject: input))
        }
        let head = String(repeating: "f", count: 40)
        let req = try client.decisionRequest(.approve, card: card(head))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(req.httpBody)) as? [String:Any])
        XCTAssertEqual(json["workflow"] as? String, "custom")
        XCTAssertEqual(json["head"] as? String, head)
        XCTAssertEqual(json["number"] as? Int, 77)
        XCTAssertEqual(json["repository"] as? String, "owner/repo")
        XCTAssertEqual(json["action"] as? String, "approve")
        XCTAssertThrowsError(try client.decisionRequest(.approve, card: card("abc123")))
        XCTAssertThrowsError(try client.decisionRequest(.approve, card: card(head, enabled:false)))
    }

    func testDuplicateDecisionShowsOriginalOutcomeAndRejectsMissingOrUnknownActions() throws {
        let first = Data(#"{"ok":true}"#.utf8)
        XCTAssertNil(try InstinctChatClient.recordedDecision(first))
        let duplicate = Data(#"{"ok":true,"already_recorded":true,"decision":"request changes"}"#.utf8)
        XCTAssertEqual(try InstinctChatClient.recordedDecision(duplicate), .requestChanges)
        for response in [#"{"ok":true,"already_recorded":true}"#, #"{"ok":false}"#,
                         #"{"ok":true,"already_recorded":true,"decision":"unknown"}"#] {
            XCTAssertThrowsError(try InstinctChatClient.recordedDecision(Data(response.utf8)))
        }
    }

    func testNeedsDecisionIsExplicitAndLegacyCardsFailClosed() throws {
        let base: [String: Any] = ["title":"Review", "repository":"owner/repo", "number":77,
            "head":String(repeating: "a", count: 40), "url":"https://github.com/owner/repo/pull/77",
            "workflow":"custom", "evidence":[], "decisions":true]
        var requested = base
        requested["needsDecision"] = true
        let human = try JSONDecoder().decode(LiveCard.self, from: JSONSerialization.data(withJSONObject: requested))
        XCTAssertTrue(human.needsDecision)

        requested["needsDecision"] = false
        let routine = try JSONDecoder().decode(LiveCard.self, from: JSONSerialization.data(withJSONObject: requested))
        XCTAssertFalse(routine.needsDecision)

        let legacy = try JSONDecoder().decode(LiveCard.self, from: JSONSerialization.data(withJSONObject: base))
        XCTAssertFalse(legacy.needsDecision)
    }
}
