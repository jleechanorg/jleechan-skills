import Foundation
import XCTest
@testable import MaironCore

final class AttentionBadgeTests: XCTestCase {
    private struct Step: Decodable {
        struct Expect: Decodable {
            let count: Int
            let label: String?
            let stale: Bool
            let osWrite: Int?
        }
        let note: String
        let restart: Bool?
        let bindingActive: Bool
        let allowed: Bool
        let stale: Bool?
        let unread: Int?
        let decisions: Int?
        let applied: Bool?
        let expect: Expect
    }

    func testSharedBadgeScenarios() throws {
        let fixture = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("fixtures/attention-badge.json")
        let steps = try JSONDecoder().decode([Step].self, from: Data(contentsOf: fixture))
        var badge = AttentionBadge()
        for step in steps {
            if step.restart == true {
                badge = try JSONDecoder().decode(AttentionBadge.self, from: JSONEncoder().encode(badge))
            }
            let out = badge.update(unread: step.unread, decisions: step.decisions, stale: step.stale ?? false,
                                   bindingActive: step.bindingActive, allowed: step.allowed)
            XCTAssertEqual(out.count, step.expect.count, step.note)
            XCTAssertEqual(out.label, step.expect.label, step.note)
            XCTAssertEqual(out.stale, step.expect.stale, step.note)
            XCTAssertEqual(out.osWrite, step.expect.osWrite, step.note)
            if step.applied == true, let value = out.osWrite { badge.didApply(value) }
        }
    }

    func testLateAcknowledgementOfAnOlderWriteLeadsToOneMoreWrite() {
        var badge = AttentionBadge()
        XCTAssertEqual(badge.update(unread: 5, decisions: 0, bindingActive: true, allowed: true).osWrite, 5)
        XCTAssertEqual(badge.update(unread: 2, decisions: 0, bindingActive: true, allowed: true).osWrite, 2)
        badge.didApply(5)
        XCTAssertEqual(badge.update(unread: 2, decisions: 0, bindingActive: true, allowed: true).osWrite, 2)
        badge.didApply(2)
        XCTAssertNil(badge.update(unread: 2, decisions: 0, bindingActive: true, allowed: true).osWrite)
    }
}
