import Foundation
import XCTest
@testable import MaironCore

/// The iOS thread client against what the real relay answered, not a mock. The fixture is written by
/// tests/test_mairon_edge_status_contract.py, which runs the real handler (scripts/mairon_chat.py) over
/// a synthetic Messages database: one ordinary turn and two Saved Mairon turns with exact native reply
/// edges, one ordinary turn with only an uncorrelated plain reply, the native thread page the relay
/// served, and the relay's answer to each status request. Here the same requests are built by
/// InstinctChatClient and compared byte for byte (as JSON), and the recorded answers go through the
/// real decoders, the real ThreadStore and the real ReplyEdgeChecker on two clients.
final class EdgeStatusContractTests: XCTestCase {
    private struct Exchange {
        let name: String
        let request: [String: Any]
        let status: Int
        let response: Data
    }

    private struct Contract {
        let revision: String
        let stale: String
        let normal: UUID, saved: UUID, earlier: UUID, loose: UUID
        let page: Data
        let exchanges: [Exchange]

        func exchange(_ name: String) throws -> Exchange {
            try XCTUnwrap(exchanges.first { $0.name == name }, name)
        }

        /// The relay as the fixture recorded it: the answer to this exact request, or no answer at all.
        func relay(_ body: [String: Any]) throws -> (Int, Data) {
            guard let hit = exchanges.first(where: { NSDictionary(dictionary: $0.request).isEqual(to: body) })
            else { throw InstinctClientError.notSent }
            return (hit.status, hit.response)
        }
    }

    private func contract() throws -> Contract {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Fixtures/edge-status-contract.json")
        let root = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        let turns = try XCTUnwrap(root["turns"] as? [String: String])
        func id(_ name: String) throws -> UUID { try XCTUnwrap(turns[name].flatMap(UUID.init(uuidString:))) }
        let exchanges = try XCTUnwrap(root["exchanges"] as? [[String: Any]]).map { row in
            Exchange(name: try XCTUnwrap(row["name"] as? String),
                     request: try XCTUnwrap(row["request"] as? [String: Any]),
                     status: try XCTUnwrap(row["status"] as? Int),
                     response: try JSONSerialization.data(withJSONObject: try XCTUnwrap(row["response"])))
        }
        return Contract(revision: try XCTUnwrap(root["revision"] as? String),
                        stale: try XCTUnwrap(root["stale_revision"] as? String),
                        normal: try id("normal"), saved: try id("saved"), earlier: try id("earlier_saved"),
                        loose: try id("loose"),
                        page: try JSONSerialization.data(withJSONObject: try XCTUnwrap(root["thread_page"])),
                        exchanges: exchanges)
    }

    private let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)

    private func body(_ request: URLRequest) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String: Any])
    }

    /// What `InstinctChatClient.threadTurnStatus` does with the relay's answer, minus the network.
    private func threadTurnStatus(_ c: Contract, _ id: UUID, revision: String) throws -> ThreadTurnRef {
        let (status, data) = try c.relay(try body(client.threadTurnStatusRequest(id: id, revision: revision)))
        try InstinctChatClient.validateStatus(status)
        return try InstinctChatClient.decodeThreadTurnStatus(data, id: id, revision: revision)
    }

    // MARK: the exact requests

    func testTheClientSendsExactlyWhatTheRelayWasAsked() throws {
        let c = try contract()
        let current: [(String, UUID)] = [("ordinary turn, current revision", c.normal),
                                         ("saved turn, current revision", c.saved),
                                         ("saved turn from an earlier revision", c.earlier)]
        for (name, id) in current {
            let sent = try body(client.threadTurnStatusRequest(id: id, revision: c.revision))
            XCTAssertTrue(NSDictionary(dictionary: sent).isEqual(to: try c.exchange(name).request), name)
        }
        for (name, id) in [("saved turn, stale revision", c.saved), ("ordinary turn, stale revision", c.normal)] {
            let sent = try body(client.threadTurnStatusRequest(id: id, revision: c.stale))
            XCTAssertTrue(NSDictionary(dictionary: sent).isEqual(to: try c.exchange(name).request), name)
        }
        // R4's request: the ordinary status op, with no revision.
        for (name, id) in [("saved turn, no revision (R4 request)", c.saved),
                           ("ordinary turn, no revision (R4 request)", c.normal)] {
            let sent = try body(client.request(id: id, text: nil, lane: "instinct"))
            XCTAssertTrue(NSDictionary(dictionary: sent).isEqual(to: try c.exchange(name).request), name)
            XCTAssertNil(sent["revision"])
        }
        // A revision that isn't the relay's 64-character lowercase hex is never sent.
        XCTAssertThrowsError(try client.threadTurnStatusRequest(id: c.saved, revision: "abc"))
        XCTAssertThrowsError(try client.threadTurnStatusRequest(id: c.saved, revision: c.revision.uppercased()))
    }

    // MARK: the relay's answers through the real decoders

    func testOnlyTheCurrentRevisionSettlesAndEveryOtherAnswerIsRefused() throws {
        let c = try contract()
        XCTAssertEqual(try threadTurnStatus(c, c.normal, revision: c.revision).state, "replied")
        XCTAssertEqual(try threadTurnStatus(c, c.saved, revision: c.revision),
                       ThreadTurnRef(id: c.saved.uuidString.lowercased(), state: "replied"))
        // The relay refuses a Saved turn accepted at an earlier revision, a stale revision, and a missing one.
        for (id, revision) in [(c.earlier, c.revision), (c.saved, c.stale), (c.normal, c.stale)] {
            XCTAssertThrowsError(try threadTurnStatus(c, id, revision: revision)) {
                XCTAssertEqual($0 as? InstinctClientError, .server(409))
            }
        }
        let r4Saved = try c.exchange("saved turn, no revision (R4 request)")
        XCTAssertEqual(r4Saved.status, 409, "R4's request can never settle a Saved Mairon turn")
        let r4Ordinary = try c.exchange("ordinary turn, no revision (R4 request)")
        XCTAssertEqual(try InstinctChatClient.decode(r4Ordinary.response, id: c.normal, text: nil, lane: "instinct").state,
                       "replied")
    }

    func testAReceiptForAnotherTurnLaneOrRevisionIsRefused() throws {
        let c = try contract()
        let saved = try XCTUnwrap(JSONSerialization.jsonObject(with: c.exchange("saved turn, current revision").response)
                                  as? [String: Any])
        func refused(_ change: (inout [String: Any]) -> Void, _ why: String,
                     id: UUID? = nil, revision: String? = nil) throws {
            var receipt = saved
            change(&receipt)
            let data = try JSONSerialization.data(withJSONObject: receipt)
            XCTAssertThrowsError(try InstinctChatClient.decodeThreadTurnStatus(data, id: id ?? c.saved,
                                                                              revision: revision ?? c.revision), why)
        }
        try refused({ _ in }, "asked about another turn", id: c.earlier)
        try refused({ _ in }, "asked at another revision", revision: c.stale)
        try refused({ $0["id"] = c.earlier.uuidString.lowercased() }, "names another turn")
        try refused({ $0["lane"] = "other" }, "names another lane")
        try refused({ $0["revision"] = c.stale }, "names another revision")
        try refused({ $0["reply_id"] = nil }, "replied without its reply")
        try refused({ $0["reply_id"] = c.earlier.uuidString.lowercased() + ":reply" }, "another turn's reply")
        try refused({ $0["message_id"] = c.earlier.uuidString.lowercased() }, "another turn's message")
        try refused({ $0["state"] = "failed" }, "not a status state")
        // An ordinary answer for another turn is refused too.
        let ordinary = try c.exchange("ordinary turn, current revision").response
        XCTAssertThrowsError(try InstinctChatClient.decodeThreadTurnStatus(ordinary, id: c.loose, revision: c.revision))
    }

    // MARK: the real page on two clients

    private actor Cache {
        var store: ThreadStore
        private(set) var delivered: [UUID] = []
        init(_ store: ThreadStore) { self.store = store }
        func settle(_ id: UUID, _ state: String) { delivered.append(id); store.settle(turn: id, state: state) }
        func apply(_ page: ThreadPage) { store.apply(page, kind: .newest) }
        func candidates() -> [UUID] { store.replyEdgeTurns() }
        func answered(_ id: UUID) -> Bool { store.answered(turn: id) }
    }

    private func eventually(_ what: String, _ condition: () async -> Bool) async {
        for _ in 0..<2000 {
            if await condition() { return }
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        XCTFail("timed out waiting for \(what)")
    }

    func testTheRealPageSettlesTheEdgedTurnOnBothClientsAndNothingElse() async throws {
        let c = try contract()
        let page = try InstinctChatClient.decodeThread(c.page)
        // The held relay projects only ordinary turns: each Saved header is a plain outgoing row.
        let projected = Set(page.items.compactMap { $0.turn?.id?.lowercased() })
        XCTAssertEqual(projected, [c.normal.uuidString.lowercased(), c.loose.uuidString.lowercased()])
        for device in ["iPhone", "Mac"] {
            var store = ThreadStore()
            store.apply(page, kind: .newest)
            let cache = Cache(store)
            let candidates = await cache.candidates()
            XCTAssertEqual(candidates, [c.normal], "\(device): only the projected turn with an exact edge")
            let contract = c
            let edges = ReplyEdgeChecker(status: { id in try self.threadTurnStatus(contract, id, revision: contract.revision) },
                                         deliver: { await cache.settle($0, $1) })
            let started = await edges.offer(candidates)
            XCTAssertEqual(started, [c.normal])
            await eventually("\(device) settled") { await cache.answered(c.normal) }
            let looseAnswered = await cache.answered(c.loose)
            XCTAssertFalse(looseAnswered, "\(device): the uncorrelated plain reply settles nothing")
            // A duplicate refresh of the same page neither reopens the turn nor asks again.
            await cache.apply(page)
            let reopened = await cache.answered(c.normal), again = await cache.candidates()
            XCTAssertTrue(reopened)
            XCTAssertEqual(again, [])
            let delivered = await cache.delivered
            XCTAssertEqual(delivered, [c.normal])
            await edges.cancel()
        }
    }

    /// Not an integration test: the held relay does not project Saved headers (see the fixture), so this
    /// page is hand-built with the real header GUIDs to show what the client would do if it did. The
    /// answers are still the relay's recorded ones.
    func testIfSavedHeadersWereProjectedOnlyTheCurrentRevisionTurnWouldSettle() async throws {
        let c = try contract()
        let real = try InstinctChatClient.decodeThread(c.page)
        let saved = c.saved.uuidString.lowercased(), earlier = c.earlier.uuidString.lowercased()
        // Test-only: this stands in for a relay that marks each Saved header with its turn. The client
        // itself never reads a header's text to find a turn.
        let items = real.items.map { item -> ThreadItem in
            let first = item.text?.components(separatedBy: "\n").first?.lowercased()
            guard item.fromMe, item.turn == nil, let first,
                  let key = [saved, earlier].first(where: { first == "mairon " + $0 }) else { return item }
            return ThreadItem(guid: item.guid, ts: item.ts, fromMe: true, text: item.text, origin: "mairon",
                              turn: ThreadTurnRef(id: key, state: "pending"))
        }
        var store = ThreadStore()
        store.apply(ThreadPage(items: items, nextAfter: real.nextAfter, prevBefore: real.prevBefore,
                               hasEarlier: real.hasEarlier, hasMore: real.hasMore, stale: false, reset: false,
                               epoch: real.epoch), kind: .newest)
        let cache = Cache(store)
        let candidates = await cache.candidates()
        XCTAssertEqual(Set(candidates), [c.normal, c.saved, c.earlier])
        let contract = c
        let edges = ReplyEdgeChecker(status: { id in try self.threadTurnStatus(contract, id, revision: contract.revision) },
                                     deliver: { await cache.settle($0, $1) })
        await edges.offer(candidates)
        await eventually("asks over") { await edges.asking.isEmpty }
        let delivered = await Set(cache.delivered)
        XCTAssertEqual(delivered, [c.normal, c.saved])
        let earlierAnswered = await cache.answered(c.earlier)
        XCTAssertFalse(earlierAnswered, "accepted at an earlier revision: the relay answers 409 and it stays awaiting")
        let left = await cache.candidates()
        XCTAssertEqual(left, [c.earlier], "it stays in the bounded rotation; nothing retries it outside a page")
        await edges.cancel()
    }
}
