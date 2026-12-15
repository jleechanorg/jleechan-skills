import Foundation
import XCTest
@testable import MaironCore

final class AttentionTests: XCTestCase {
    func testSharedAttentionScenarios() throws {
        struct Step: Decodable {
            let scope: String
            let restart: Bool?
            let stale: Bool?
            let replies: [Attention.Reply]?
            let decisionsSnapshot: [Attention.Decision]?
            let unread: Int
            let decisions: Int
            let alerts: Int
        }
        let fixture = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("fixtures/attention.json")
        let steps = try JSONDecoder().decode([Step].self, from: Data(contentsOf: fixture))
        var model = Attention()
        for step in steps {
            if step.restart == true {
                model = try JSONDecoder().decode(Attention.self, from: JSONEncoder().encode(model))
            }
            let result = model.apply(scope: step.scope, stale: step.stale ?? false,
                                     replies: step.replies, decisions: step.decisionsSnapshot)
            XCTAssertEqual(result.unread, step.unread)
            XCTAssertEqual(result.decisions, step.decisions)
            XCTAssertEqual(result.alerts, step.alerts)
        }
    }
}
