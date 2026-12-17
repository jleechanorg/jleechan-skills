import Foundation
import XCTest
@testable import MaironCore

final class DeviceThreadTransportTests: XCTestCase {
    // Fixed enrollment for Mac's disposable mTLS handler fixture. Only test code can construct it.
    private func session() throws -> DeviceThreadSessionIdentity {
        try DeviceThreadSessionIdentity(binding: "66a47cdd0af2632aec104054e1dad460f3e34444081b7f21713df2a22d7aaa4d", epoch: "epoch-a")
    }
    private func fixture(_ name: String) throws -> Data {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        return try Data(contentsOf: root.appendingPathComponent("tests/fixtures/device_thread_page_\(name).json"))
    }
    private func edited(_ name: String, _ edit: (inout [String: Any]) throws -> Void) throws -> Data {
        var object = try XCTUnwrap(JSONSerialization.jsonObject(with: fixture(name)) as? [String: Any])
        try edit(&object)
        return try JSONSerialization.data(withJSONObject: object)
    }
    private func pageEdit(_ object: inout [String: Any], _ edit: (inout [String: Any]) throws -> Void) throws {
        var page = try XCTUnwrap(object["page"] as? [String: Any]); try edit(&page); object["page"] = page
    }
    private func prime(_ store: inout ThreadStore, _ identity: DeviceThreadSessionIdentity) throws {
        let request = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let response = try DeviceThreadCodec.decode(fixture("a"), matching: request)
        XCTAssertEqual(store.applyAuthenticated(response, currentSession: identity), .applied)
        XCTAssertEqual(store.items.count, 1)
    }

    func testRealRelayFixtureDecodesAndWithdrawsOnlyTheIssuedPlaceholder() throws {
        let identity = try session()
        var store = ThreadStore()
        try prime(&store, identity)
        let turn = try XCTUnwrap(UUID(uuidString: try XCTUnwrap(store.items.first?.turn?.id)))
        XCTAssertTrue(store.coversVisibleOutgoing(turn: turn, hasText: true, attachmentCount: 0))
        let next = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let response = try DeviceThreadCodec.decode(fixture("b"), matching: next)
        XCTAssertEqual(store.applyAuthenticated(response, currentSession: identity), .applied)
        XCTAssertTrue(store.items.isEmpty)
        XCTAssertFalse(store.coversVisibleOutgoing(turn: turn, hasText: true, attachmentCount: 0))
        XCTAssertFalse(store.answered(turn: turn))
        XCTAssertFalse(store.retractedOutgoing(turn: turn))
        XCTAssertNil(store.applyAuthenticated(response, currentSession: identity), "cannot replay an advanced cursor")
        XCTAssertTrue(store.persisted().isEmpty)
        XCTAssertNil(store.persisted().after)
    }

    func testRequestUsesExplicitNullAndRejectsLegacyCursor() throws {
        let identity = try session()
        let store = ThreadStore()
        let request = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: DeviceThreadCodec.encode(request)) as? [String: Any])
        XCTAssertTrue(object["after"] is NSNull)
        XCTAssertTrue(object["before"] is NSNull)
        XCTAssertEqual(object["limit"] as? Int, 100)
        XCTAssertEqual(object["contract"] as? String, DeviceThreadCodec.contract)
        let invalid = ThreadRequest(kind: .after, after: "v3:1:0000000000000000", before: nil, limit: 100, waitMs: 0)
        XCTAssertThrowsError(try AuthenticatedThreadRequest(invalid, session: identity, generation: 0))
    }

    func testWrongContractScopeEpochCursorOrMalformedProofDoesNotReachApply() throws {
        let identity = try session()
        var store = ThreadStore()
        try prime(&store, identity)
        let request = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let cases: [Data] = try [
            edited("b") { $0["contract"] = "different" },
            edited("b") { $0["scope"] = String(repeating: "b", count: 64) },
            edited("b") { $0["epoch"] = "different" },
            edited("b") { try pageEdit(&$0) { $0["epoch"] = "different" } },
            edited("b") { $0["request"] = ["after": NSNull(), "before": NSNull(), "limit": 100] },
            edited("b") { $0["request"] = ["after": request.after!, "limit": 100] },
            edited("b") { try pageEdit(&$0) { $0["next_after"] = "v3:1:0000000000000000" } },
            edited("b") { try pageEdit(&$0) { $0["placeholder_proof"] = NSNull() } },
            edited("b") { try pageEdit(&$0) { $0["placeholder_proof"] = ["issued": [], "withdrawn": [["guid": "turn:invalid", "incarnation": "broken"]]] } },
            edited("b") { try pageEdit(&$0) { $0["stale"] = true } },
            edited("b") { try pageEdit(&$0) { $0["reset"] = true } },
        ]
        for value in cases { XCTAssertThrowsError(try DeviceThreadCodec.decode(value, matching: request)) }
        XCTAssertEqual(store.items.count, 1)
    }

    func testOmittedProofAndLegacyDecodeRetainPlaceholder() throws {
        let identity = try session()
        var store = ThreadStore()
        try prime(&store, identity)
        let request = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let absent = try edited("b") { try pageEdit(&$0) { $0.removeValue(forKey: "placeholder_proof") } }
        let response = try DeviceThreadCodec.decode(absent, matching: request)
        XCTAssertEqual(store.applyAuthenticated(response, currentSession: identity), .applied)
        XCTAssertEqual(store.items.count, 1)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: fixture("b")) as? [String: Any])
        let rawPage = try JSONSerialization.data(withJSONObject: XCTUnwrap(object["page"]))
        XCTAssertNil(try JSONDecoder().decode(ThreadPage.self, from: rawPage).placeholderProof)
    }

    func testReissuedIncarnationSurvivesOldWithdrawalInSameSnapshot() throws {
        let identity = try session()
        var store = ThreadStore()
        try prime(&store, identity)
        let initial = try XCTUnwrap(store.items.first)
        let request = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let mixed = try edited("b") { object in
            try pageEdit(&object) { page in
                page["items"] = try JSONSerialization.jsonObject(with: JSONEncoder().encode([initial]))
                var proof = try XCTUnwrap(page["placeholder_proof"] as? [String: Any])
                proof["issued"] = [["guid": initial.guid, "incarnation": "00000000-0000-4000-8000-000000000003"]]
                page["placeholder_proof"] = proof
            }
        }
        let response = try DeviceThreadCodec.decode(mixed, matching: request)
        XCTAssertEqual(store.applyAuthenticated(response, currentSession: identity), .applied)
        XCTAssertEqual(store.items.map(\.guid), [initial.guid])
    }

    func testLateGenerationAndRepairedSessionCannotMutateAnyRows() throws {
        let identity = try session()
        var store = ThreadStore()
        try prime(&store, identity)
        let request = try store.captureAuthenticatedRequest(store.nextRequest(), in: identity)
        let response = try DeviceThreadCodec.decode(fixture("b"), matching: request)
        XCTAssertNil(store.applyAuthenticated(response, currentSession: try session()), "same binding text is not the same session")
        store.invalidateRequests()
        XCTAssertNil(store.applyAuthenticated(response, currentSession: identity))
        XCTAssertEqual(store.items.count, 1)
        store.clearAuthenticatedThreadAuthority()
        XCTAssertNil(store.applyAuthenticated(response, currentSession: identity))
        XCTAssertNil(store.after)
    }
}
