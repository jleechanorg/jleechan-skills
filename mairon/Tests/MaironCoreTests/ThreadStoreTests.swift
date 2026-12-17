import Foundation
import XCTest
@testable import MaironCore

final class ThreadStoreTests: XCTestCase {
    private func item(_ guid: String, _ ts: Int, text: String? = nil, fromMe: Bool = false,
                      origin: String = "external", turn: ThreadTurnRef? = nil) -> ThreadItem {
        ThreadItem(guid: guid, ts: ts, fromMe: fromMe, text: text ?? guid, origin: origin, turn: turn)
    }

    private func page(_ items: [ThreadItem], after: String? = "v3:10:0000000000000000", before: String? = nil,
                      earlier: Bool = false, more: Bool = false, epoch: String = "e1",
                      stale: Bool = false, reset: Bool = false) -> ThreadPage {
        ThreadPage(items: items, nextAfter: after, prevBefore: before, hasEarlier: earlier, hasMore: more,
                   stale: stale, reset: reset, epoch: epoch)
    }

    func testTrackCaptionRequiresNonemptyIncomingAnswer() {
        let incoming = ThreadItem(guid: "incoming", ts: 100, fromMe: false, text: "answer",
                                  turn: ThreadTurnRef(answers: "parent"), track: "bd-fixture")
        let outgoing = ThreadItem(guid: "outgoing", ts: 101, fromMe: true, text: "not an answer",
                                  turn: ThreadTurnRef(answers: "parent"), track: "bd-fixture")
        let unbound = ThreadItem(guid: "empty", ts: 102, fromMe: false, text: "no confirmed turn",
                                 turn: ThreadTurnRef(answers: ""), track: "bd-fixture")
        XCTAssertEqual(incoming.trackCaption, "Tracked bd-fixture")
        XCTAssertNil(outgoing.trackCaption)
        XCTAssertNil(unbound.trackCaption)
    }

    func testRealRelayRetractionWinsOnOlderOverlapAndClearsPersistedExcerpt() throws {
        struct Fixture: Decodable { let initial: ThreadPage; let retraction: ThreadPage }
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        let bytes = try Data(contentsOf: root.appendingPathComponent("tests/fixtures/native_quote_retraction.json"))
        let pages = try JSONDecoder().decode(Fixture.self, from: bytes)
        var store = ThreadStore()
        store.apply(pages.initial, kind: .newest)
        store.apply(pages.retraction, kind: .before)
        // Both directions may arrive late, and neither can undo an exact tombstone.
        store.apply(pages.initial, kind: .before)
        store.apply(pages.initial, kind: .after)
        let encoded = try JSONEncoder().encode(store.persisted())
        XCTAssertFalse(String(decoding: encoded, as: UTF8.self).contains("One time parent"))
        let reopened = try JSONDecoder().decode(ThreadStore.self, from: encoded)
        XCTAssertEqual(reopened.items.first(where: { $0.guid == "parent" })?.retracted, true)
        XCTAssertNil(reopened.items.first(where: { $0.guid == "parent" })?.text)
        XCTAssertNil(reopened.items.first(where: { $0.guid == "child" })?.replyTo?.excerpt)
        XCTAssertEqual(reopened.items.first(where: { $0.guid == "other-child" })?.replyTo?.excerpt, "Separate parent")
    }

    func testNativeRetractionRedactsCachedAndLateChildQuotes() throws {
        let parent = ThreadItem(guid: "exact-parent", ts: 100, text: "unsent fixture excerpt")
        let twin = ThreadItem(guid: "twin", ts: 101, text: parent.text)
        let child = ThreadItem(guid: "child", ts: 102, text: "child", replyTo: .init(guid: parent.guid, excerpt: parent.text))
        let other = ThreadItem(guid: "other", ts: 103, text: "unrelated", replyTo: .init(guid: twin.guid, excerpt: "keep excerpt"))
        var store = ThreadStore()
        store.apply(ThreadPage(items: [parent, twin, child, other], epoch: "e"), kind: .newest)
        let retracted = ThreadItem(guid: parent.guid, ts: 100, retracted: true)
        store.apply(ThreadPage(items: [retracted], epoch: "e"), kind: .after)
        let bytes = try JSONEncoder().encode(store.persisted())
        for _ in 0..<2 {
            let items = store.items
            XCTAssertEqual(items.first(where: { $0.guid == child.guid })?.replyTo?.guid, parent.guid)
            XCTAssertNil(items.first(where: { $0.guid == child.guid })?.replyTo?.excerpt)
            XCTAssertEqual(items.first(where: { $0.guid == other.guid })?.replyTo?.excerpt, "keep excerpt")
            XCTAssertEqual(items.first(where: { $0.guid == twin.guid })?.text, parent.text)
            XCTAssertTrue(store.isRetracted(guid: parent.guid))
            store = try JSONDecoder().decode(ThreadStore.self, from: bytes)
            store.apply(ThreadPage(items: [parent, child], epoch: "e"), kind: .before)
            store.apply(ThreadPage(items: [parent, child], epoch: "e"), kind: .after)
        }
    }

    func testGoldenPageDecodesEveryItemShape() throws {
        let json = """
        {"epoch":"abc123","next_after":"v3:42:00112233445566ff","prev_before":"v3:3:00112233445566ff",
         "has_earlier":true,"has_more":false,"stale":false,"reset":false,"server_time":1700000000000,
         "items":[
          {"guid":"g1","ts":1700000000000,"from_me":true,"text":"Mairon says hi","reply_to":null,"reactions":[],
           "attachments":[],"edited":false,"retracted":false,"origin":"mairon",
           "turn":{"id":"0a1b2c3d-0000-4000-8000-000000000001","state":"pending","answers":null}},
          {"guid":"g2","ts":1700000001000,"from_me":false,"text":"typed in Messages","reply_to":{"guid":"g1","excerpt":"Mairon says hi"},
           "reactions":[{"type":"love","emoji":"❤️","from_me":true,"ts":1700000002000},
                        {"type":"sparkle-from-the-future","emoji":null,"from_me":false,"ts":1700000003000}],
           "attachments":[{"id":"tok1","kind":"image","mime":"image/jpeg","name":"photo.jpg","size":2048}],
           "edited":true,"retracted":false,"origin":"external","turn":null},
          {"guid":"g3","ts":1700000004000,"from_me":false,"text":null,"reply_to":null,"reactions":[],"attachments":[],
           "edited":false,"retracted":true,"origin":"external","turn":null,"truncated":true}]}
        """
        let page = try InstinctChatClient.decodeThread(Data(json.utf8))
        XCTAssertEqual(page.items.map(\.guid), ["g1", "g2", "g3"])
        XCTAssertEqual(page.items[0].turn?.state, "pending")
        XCTAssertEqual(page.items[1].replyTo, ThreadQuote(guid: "g1", excerpt: "Mairon says hi"))
        XCTAssertEqual(page.items[1].reactions.map(\.type), ["love", "sparkle-from-the-future"])
        XCTAssertEqual(page.items[1].attachments.first?.kind, "image")
        XCTAssertTrue(page.items[1].edited)
        XCTAssertTrue(page.items[2].retracted)
        XCTAssertNil(page.items[2].text)
        XCTAssertTrue(page.items[2].truncated)
        XCTAssertTrue(page.hasEarlier)
        XCTAssertEqual(page.nextAfter, "v3:42:00112233445566ff")
    }

    func testAnswerItemDecodesTrack() throws {
        let json = """
        {"epoch":"e1","next_after":"v3:2:00112233445566ff","items":[
          {"guid":"a1","ts":1,"text":"Opened the draft","turn":{"state":"replied","answers":"t1"},"track":"bd-abc1"},
          {"guid":"a2","ts":2,"text":"Nothing to do","turn":{"state":"replied","answers":"t2"},"track":"none"}]}
        """
        let page = try InstinctChatClient.decodeThread(Data(json.utf8))
        XCTAssertEqual(page.items.map(\.track), ["bd-abc1", "none"])
        XCTAssertEqual(page.items.map(\.trackCaption), ["Tracked bd-abc1", nil])
    }

    func testAnswerItemWithoutTrackDecodesNil() throws {
        let json = """
        {"epoch":"e1","next_after":"v3:3:00112233445566ff","items":[
          {"guid":"a1","ts":1,"text":"Plain answer","turn":{"state":"replied","answers":"t1"}},
          {"guid":"a2","ts":2,"text":"Bad id","turn":{"state":"replied","answers":"t2"},"track":"bd abc"},
          {"guid":"a3","ts":3,"text":"Not text","turn":{"state":"replied","answers":"t3"},"track":7}]}
        """
        let page = try InstinctChatClient.decodeThread(Data(json.utf8))
        XCTAssertEqual(page.items.map(\.guid), ["a1", "a2", "a3"])
        XCTAssertEqual(page.items.map(\.track), [nil, nil, nil])
        XCTAssertEqual(page.items.map(\.trackCaption), [nil, nil, nil])
    }

    func testTrackSurvivesPersistenceAndQuoteRedaction() throws {
        var store = ThreadStore()
        store.apply(page([
            ThreadItem(guid: "q", ts: 1, text: "question"),
            ThreadItem(guid: "a", ts: 2, text: "answer", replyTo: ThreadQuote(guid: "q", excerpt: "question"),
                       turn: ThreadTurnRef(state: "replied", answers: "t1"), track: "bd-abc1")
        ]), kind: .newest)
        store.apply(page([ThreadItem(guid: "q", ts: 1, retracted: true)]), kind: .after)
        store = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(store.persisted()))
        let answer = try XCTUnwrap(store.items.first { $0.guid == "a" })
        XCTAssertNil(answer.replyTo?.excerpt)
        XCTAssertEqual(answer.trackCaption, "Tracked bd-abc1")
    }

    func testTrackCaptionOnlyForLiveAnswers() {
        let answer = ThreadTurnRef(state: "replied", answers: "t1")
        XCTAssertEqual(ThreadItem(guid: "a", ts: 1, turn: answer, track: "bd-abc1").trackCaption, "Tracked bd-abc1")
        XCTAssertNil(ThreadItem(guid: "b", ts: 1, retracted: true, turn: answer, track: "bd-abc1").trackCaption)
        XCTAssertNil(ThreadItem(guid: "c", ts: 1, fromMe: true, origin: "mairon",
                                turn: ThreadTurnRef(id: "t1", state: "replied"), track: "bd-abc1").trackCaption)
        XCTAssertNil(ThreadItem(guid: "d", ts: 1, track: "bd-abc1").trackCaption)
        XCTAssertNil(ThreadItem(guid: "e", ts: 1, turn: answer, track: "-bad").trackCaption)
    }

    func testThreadRequestBody() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        func body(_ request: URLRequest) throws -> [String: Any] {
            try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String: Any])
        }
        let cursor = "v3:42:00112233445566ff"
        let poll = try body(client.threadRequest(after: cursor, before: nil, limit: 500, waitMs: 60_000))
        XCTAssertEqual(poll["op"] as? String, "thread")
        XCTAssertEqual(poll["lane"] as? String, "instinct")
        XCTAssertEqual(poll["after"] as? String, cursor)
        XCTAssertEqual(poll["limit"] as? Int, 200)
        XCTAssertEqual(poll["wait_ms"] as? Int, 10_000)
        let newest = try body(client.threadRequest(after: nil, before: nil, limit: 0, waitMs: 6000))
        XCTAssertEqual(newest["limit"] as? Int, 1)
        XCTAssertNil(newest["after"])
        XCTAssertNil(newest["wait_ms"], "the relay rejects a wait without a cursor")
        let earlier = try body(client.threadRequest(after: nil, before: cursor, limit: 50, waitMs: 0))
        XCTAssertEqual(earlier["before"] as? String, cursor)
        XCTAssertNil(earlier["wait_ms"])
        XCTAssertThrowsError(try client.threadRequest(after: cursor, before: cursor, limit: 10, waitMs: 0))
        XCTAssertThrowsError(try client.threadRequest(after: "v2:1:00", before: nil, limit: 10, waitMs: 0))
        XCTAssertThrowsError(try client.threadRequest(after: "v3:1:0011223344556677; drop", before: nil, limit: 10, waitMs: 0))
    }

    func testThreadMediaRequestUsesTheItemGUID() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        let request = try client.threadMediaRequest(guid: "g2", attachment: ThreadItemAttachment(id: "tok1", kind: "image"))
        let json = try JSONDecoder().decode([String: String].self, from: XCTUnwrap(request.httpBody))
        XCTAssertEqual(json, ["op": "media", "lane": "instinct", "guid": "g2", "attachment": "tok1"])
        XCTAssertThrowsError(try client.threadMediaRequest(guid: "g\n2", attachment: ThreadItemAttachment(id: "tok1", kind: "image")))
        XCTAssertThrowsError(try client.threadMediaRequest(guid: "g2", attachment: ThreadItemAttachment(id: "tok1", kind: "audio")))
    }

    func testDecodeRejectsMalformedPages() throws {
        func decode(_ page: ThreadPage) throws -> ThreadPage {
            try InstinctChatClient.decodeThread(JSONEncoder().encode(page))
        }
        let good = item("g1", 1_700_000_000_000)
        XCTAssertNoThrow(try decode(page([good], after: "v3:1:0011223344556677")))
        let many = (0...500).map { item("g\($0)", 1_700_000_000_000 + $0) }
        XCTAssertThrowsError(try decode(page(many, after: "v3:1:0011223344556677")))
        XCTAssertNoThrow(try decode(page(Array(many.prefix(300)), after: "v3:1:0011223344556677")), "extras and placeholders may exceed the request limit")
        XCTAssertThrowsError(try decode(page([good, good], after: "v3:1:0011223344556677")))
        XCTAssertThrowsError(try decode(page([item("g\u{7}1", 1_700_000_000_000)], after: "v3:1:0011223344556677")))
        XCTAssertThrowsError(try decode(page([item("", 1_700_000_000_000)], after: "v3:1:0011223344556677")))
        let long = String(repeating: "x", count: InstinctChatClient.maxTextBytes + 1)
        XCTAssertThrowsError(try decode(page([item("g1", 1_700_000_000_000, text: long)], after: "v3:1:0011223344556677")))
        XCTAssertThrowsError(try decode(page([item("g1", 0)], after: "v3:1:0011223344556677")))
        XCTAssertThrowsError(try decode(page([item("g1", 5_000_000_000_000)], after: "v3:1:0011223344556677")))
        XCTAssertThrowsError(try decode(page([good], after: "not-a-cursor")))
        XCTAssertThrowsError(try decode(page([good], after: nil, more: true)))
        XCTAssertThrowsError(try decode(page([good], after: "v3:1:0011223344556677", epoch: "")))
        let badMedia = ThreadItem(guid: "g1", ts: 1_700_000_000_000, attachments: [ThreadItemAttachment(id: "t", kind: "audio")])
        XCTAssertThrowsError(try decode(page([badMedia], after: "v3:1:0011223344556677")))
    }

    func testOnlyAnOldRelaysInvalidOperationFallsBack() throws {
        func status(_ code: Int, _ body: String) -> InstinctClientError? {
            do { try InstinctChatClient.validateThreadStatus(code, data: Data(body.utf8)); return nil }
            catch { return error as? InstinctClientError }
        }
        XCTAssertNil(status(200, "{}"))
        XCTAssertEqual(status(400, #"{"error":"invalid operation"}"#), .threadUnsupported)
        XCTAssertEqual(status(400, #"{"error":"invalid thread request","code":"thread_invalid"}"#), .threadInvalid)
        XCTAssertEqual(status(400, "not json"), .server(400))
        XCTAssertEqual(status(503, #"{"error":"chat unavailable"}"#), .server(503))
        XCTAssertEqual(status(401, "{}"), .server(401))
    }

    // MARK: store

    func testSamePageTwiceAndOverlappingPagesNeverDuplicate() {
        var store = ThreadStore()
        let a = item("a", 100), b = item("b", 200), c = item("c", 300)
        store.apply(page([a, b]), kind: .newest)
        store.apply(page([a, b]), kind: .after)
        store.apply(page([b, c], after: "v3:11:0000000000000000"), kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", "b", "c"])
        XCTAssertEqual(store.after, "v3:11:0000000000000000")
    }

    func testOrderIsTimestampThenGUID() {
        var store = ThreadStore()
        store.apply(page([item("z", 100), item("a", 100), item("m", 50), item("b", 100)]), kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["m", "a", "b", "z"])
    }

    func testReEmittedItemReplacesEditsAndTombstones() {
        var store = ThreadStore()
        store.apply(page([item("a", 100, text: "first")]), kind: .newest)
        let edited = ThreadItem(guid: "a", ts: 100, text: "second", edited: true)
        store.apply(page([edited]), kind: .after)
        XCTAssertEqual(store.items.first?.text, "second")
        XCTAssertEqual(store.items.first?.edited, true)
        let gone = ThreadItem(guid: "a", ts: 100, text: nil, retracted: true)
        store.apply(page([gone]), kind: .after)
        XCTAssertEqual(store.items.count, 1)
        XCTAssertEqual(store.items.first?.retracted, true)
        XCTAssertNil(store.items.first?.text)
    }

    func testReactionsFollowTheReEmittedTarget() {
        var store = ThreadStore()
        store.apply(page([item("a", 100)]), kind: .newest)
        let liked = ThreadItem(guid: "a", ts: 100, reactions: [ThreadReaction(type: "like", emoji: "\u{1F44D}", fromMe: false, ts: 150)])
        store.apply(page([liked]), kind: .after)
        XCTAssertEqual(store.items.first?.reactions.count, 1)
        store.apply(page([item("a", 100)]), kind: .after)
        XCTAssertEqual(store.items.first?.reactions.count, 0)
        XCTAssertEqual(store.items.count, 1)
    }

    func testPlaceholderIsReplacedByTheRealItemInEitherOrder() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000001"
        let ref = ThreadTurnRef(id: turn, state: "pending")
        let placeholder = ThreadItem(guid: "turn:" + turn, ts: 100, fromMe: true, text: "hi", origin: "mairon", turn: ref)
        let real = ThreadItem(guid: "realguid", ts: 90, fromMe: true, text: "hi", origin: "mairon", turn: ref)

        var forward = ThreadStore()
        forward.apply(page([placeholder]), kind: .newest)
        XCTAssertEqual(forward.items.map(\.guid), ["turn:" + turn])
        forward.apply(page([real]), kind: .after)
        XCTAssertEqual(forward.items.map(\.guid), ["realguid"])

        var reverse = ThreadStore()
        reverse.apply(page([real]), kind: .newest)
        reverse.apply(page([placeholder]), kind: .after)
        XCTAssertEqual(reverse.items.map(\.guid), ["realguid"])
    }

    // MARK: stale entries (e80825b7)

    private func pending(_ turn: String, ts: Int) -> ThreadItem {
        ThreadItem(guid: "turn:" + turn, ts: ts, fromMe: true, text: "hi", origin: "mairon",
                   turn: ThreadTurnRef(id: turn, state: "pending"))
    }

    /// Build 35: the relay stops sending a retried turn's placeholder and sends both header rows
    /// as external (test_mairon_thread_placeholder_withdrawal.py). The page has the same shape as
    /// the three retain controls below, so omission alone is a no-op: the placeholder stays until
    /// a negotiated producer withdraws it explicitly (see the withdrawal matrix below).
    func testOmittedPlaceholderStaysCachedWithoutExplicitWithdrawal() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000002"
        let header = ThreadItem(guid: "h1", ts: 101, fromMe: true, text: "hi")
        var store = ThreadStore()
        store.apply(page([item("a", 50), pending(turn, ts: 100)]), kind: .newest)
        store.apply(page([header]), kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", "turn:" + turn, "h1"])
    }

    /// Control 1: a same-epoch forward page that was requested before the placeholder existed
    /// can land after it. Complete and not stale, it still omits a newer still-pending turn.
    func testLateCompleteForwardPageRetainsNewerPendingPlaceholder() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000005"
        var store = ThreadStore()
        store.apply(page([item("a", 50)], after: "v3:10:0000000000000000"), kind: .newest)
        let late = page([item("b", 60)], after: "v3:11:0000000000000000")
        store.apply(page([pending(turn, ts: 100)], after: "v3:10:0000000000000000"), kind: .after)
        store.apply(late, kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", "b", "turn:" + turn])
    }

    /// Control 2: a compatible producer's empty forward page lists nothing, placeholders included.
    func testEmptyCompatibleForwardPageRetainsPendingPlaceholder() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000006"
        var store = ThreadStore()
        store.apply(page([item("a", 50), pending(turn, ts: 100)]), kind: .newest)
        store.apply(page([]), kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", "turn:" + turn])
    }

    /// Control 3: a limited compatible newest page need not list every placeholder.
    func testLimitedCompatibleNewestPageRetainsPendingPlaceholder() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000007"
        var store = ThreadStore()
        store.apply(page([item("a", 50), pending(turn, ts: 40)]), kind: .newest)
        store.invalidateCursors()
        store.apply(page([item("a", 50), item("b", 60)], before: "v3:5:0000000000000000", earlier: true),
                    kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["turn:" + turn, "a", "b"])
    }

    func testOutstandingPlaceholderSurvivesBacklogEarlierAndStalePages() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000003"
        let placeholder = ThreadItem(guid: "turn:" + turn, ts: 100, fromMe: true, text: "hi", origin: "mairon",
                                     turn: ThreadTurnRef(id: turn, state: "pending"))
        var store = ThreadStore()
        store.apply(page([item("a", 50), placeholder]), kind: .newest)
        store.apply(page([item("b", 60)], more: true), kind: .after)
        store.apply(page([item("z", 10)], before: nil), kind: .before)
        store.apply(page([item("c", 70)], stale: true), kind: .after)
        store.apply(page([item("d", 80), placeholder]), kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["z", "a", "b", "c", "d", "turn:" + turn])
    }

    /// A same-epoch newest page after a rejected cursor keeps the visible conversation (#990,
    /// testEmptySameEpochResetAndPersistencePreserveVisibleRowsButNotStaleCursors). Only the
    /// placeholder rule prunes; text, media and tombstones stay.
    func testSameEpochNewestRefreshKeepsTextMediaAndTombstones() {
        let photo = ThreadItemAttachment(id: "att-1", kind: "image", mime: "image/jpeg", name: "p.jpg", size: 10)
        let kept = ThreadItem(guid: "kept", ts: 10, text: "kept text", attachments: [photo])
        let tombstone = ThreadItem(guid: "unsent", ts: 30, fromMe: true, retracted: true)
        let newer = ThreadItem(guid: "newer", ts: 40, text: "newer")
        var store = ThreadStore()
        store.apply(page([kept, tombstone, newer]), kind: .newest)
        store.invalidateCursors()
        XCTAssertEqual(store.nextRequest().kind, .newest)
        store.apply(page([newer]), kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["kept", "unsent", "newer"])
        XCTAssertEqual(store.items.first?.text, "kept text")
        XCTAssertEqual(store.items.first?.attachments, [photo])
        XCTAssertTrue(store.isRetracted(guid: "unsent"))
        XCTAssertFalse(store.stale)
    }

    /// A newest page with earlier history covers the newest ROWIDs, not a time range: a row
    /// delivered late can be newer by ROWID and older by date. Valid cached rows must stay.
    func testPartialNewestPageAndNormalRefreshRetainValidCachedRows() {
        var store = ThreadStore()
        store.apply(page([item("older-rowid-later-date", 900), item("y", 800), item("z", 1000)],
                         before: "v3:5:0000000000000000", earlier: true), kind: .newest)
        store.apply(page([]), kind: .after)
        store.apply(page([item("n", 1100)]), kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["y", "older-rowid-later-date", "z", "n"], "forward pages add, never prune rows")
        store.invalidateCursors()
        store.apply(page([item("late", 700), item("z", 1000), item("n", 1100)],
                         before: "v3:7:0000000000000000", earlier: true), kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["late", "y", "older-rowid-later-date", "z", "n"])
    }

    func testEmptyOrPlaceholderOnlyNewestPageNeverClearsTheConversation() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000004"
        let placeholder = ThreadItem(guid: "turn:" + turn, ts: 300, fromMe: true, text: "hi", origin: "mairon",
                                     turn: ThreadTurnRef(id: turn, state: "pending"))
        var store = ThreadStore()
        store.apply(page([item("a", 100), item("b", 200)]), kind: .newest)
        store.invalidateCursors()
        store.apply(page([]), kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["a", "b"])
        store.invalidateCursors()
        store.apply(page([placeholder]), kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["a", "b", "turn:" + turn])
    }

    // MARK: explicit placeholder withdrawal (e80825b7, Mac seam Dec 17 10:43Z)
    // Domain-level proofs only. Decoding from the wire is pending the relay owner's field name.

    private static let scopeA = ThreadScope(account: "pairing-a", conversation: "instinct")
    private static let scopeB = ThreadScope(account: "pairing-b", conversation: "instinct")

    private func proof(_ scope: ThreadScope = ThreadStoreTests.scopeA, epoch: String = "e1",
                       issued: [(String, String)] = [], withdrawn: [(String, String)] = []) -> PlaceholderProof {
        PlaceholderProof(scope: scope, epoch: epoch,
                         issued: issued.map { PlaceholderIncarnation(guid: $0.0, incarnation: $0.1) },
                         withdrawn: withdrawn.map { PlaceholderIncarnation(guid: $0.0, incarnation: $0.1) })
    }

    private func npage(_ items: [ThreadItem], proof: PlaceholderProof?, after: String? = "v3:10:0000000000000000",
                       before: String? = nil, earlier: Bool = false, epoch: String = "e1",
                       stale: Bool = false, reset: Bool = false) -> ThreadPage {
        ThreadPage(items: items, nextAfter: after, prevBefore: before, hasEarlier: earlier, hasMore: false,
                   stale: stale, reset: reset, epoch: epoch, placeholderProof: proof)
    }

    @discardableResult
    private func fenced(_ store: inout ThreadStore, _ page: ThreadPage, _ kind: ThreadPageKind,
                        scope: ThreadScope = ThreadStoreTests.scopeA) -> ThreadApplyResult? {
        let fence = store.requestFence(scope: scope)
        return store.apply(page, kind: kind, fence: fence, currentScope: scope)
    }

    /// newest [a, P] issuing P#1, then a forward page that withdraws P#1.
    private func issuedStore(_ turn: String, extra: [ThreadItem] = []) -> ThreadStore {
        var store = ThreadStore()
        fenced(&store, npage([item("a", 50), pending(turn, ts: 100)] + extra,
                             proof: proof(issued: [("turn:" + turn, "1")])), .newest)
        return store
    }

    func testDecodedLegacyAndUnnegotiatedPagesCarryNoProofAndRetainPlaceholders() throws {
        let turn = "0a1b2c3d-0000-4000-8000-000000000010"
        let newest = """
        {"items":[{"guid":"a","ts":50,"from_me":false,"text":"a","origin":"external"},
          {"guid":"turn:\(turn)","ts":100,"from_me":true,"text":"hi","origin":"mairon",
           "turn":{"id":"\(turn)","state":"pending","answers":null}}],
         "next_after":"v3:10:0000000000000000","prev_before":null,"has_earlier":false,
         "has_more":false,"stale":false,"reset":false,"epoch":"e1"}
        """
        // A field this build doesn't know is ignored, never read as a proof.
        let forward = """
        {"items":[{"guid":"h1","ts":101,"from_me":true,"text":"hi","origin":"external"}],
         "next_after":"v3:11:0000000000000000","prev_before":null,"has_earlier":false,
         "has_more":false,"stale":false,"reset":false,"epoch":"e1","unknown_future_field":{"x":1}}
        """
        let first = try JSONDecoder().decode(ThreadPage.self, from: Data(newest.utf8))
        let second = try JSONDecoder().decode(ThreadPage.self, from: Data(forward.utf8))
        XCTAssertNil(first.placeholderProof)
        XCTAssertNil(second.placeholderProof)
        var store = ThreadStore()
        XCTAssertEqual(fenced(&store, first, .newest), .applied)
        XCTAssertEqual(fenced(&store, second, .after), .applied)
        XCTAssertEqual(store.items.map(\.guid), ["a", "turn:" + turn, "h1"])
    }

    func testDecodedNegotiatedWithdrawalRemovesPlaceholder() throws {
        throw XCTSkip("PENDING relay owner: negotiated withdrawal field not named; no guessed wire key")
    }

    func testExplicitInScopeWithdrawalRemovesOnlyThatPlaceholder() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000011"
        var store = issuedStore(turn)
        let header = ThreadItem(guid: "h1", ts: 101, fromMe: true, text: "hi")
        XCTAssertEqual(fenced(&store, npage([header], proof: proof(withdrawn: [("turn:" + turn, "1")])), .after), .applied)
        XCTAssertEqual(store.items.map(\.guid), ["a", "h1"])
        // Withdrawal infers neither a send nor a settlement.
        let id = UUID(uuidString: turn)!
        XCTAssertFalse(store.covers(turn: id))
        XCTAssertFalse(store.answered(turn: id))
        XCTAssertFalse(store.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 0))
        XCTAssertFalse(store.retractedOutgoing(turn: id))
    }

    func testRetainControlsHoldUnderNegotiatedProofWithoutWithdrawal() {
        // Control 1: a late complete forward page that omits a newer pending placeholder.
        let one = "0a1b2c3d-0000-4000-8000-000000000012"
        var late = ThreadStore()
        fenced(&late, npage([item("a", 50)], proof: proof()), .newest)
        fenced(&late, npage([pending(one, ts: 100)], proof: proof(issued: [("turn:" + one, "1")])), .after)
        fenced(&late, npage([item("b", 60)], proof: proof(), after: "v3:11:0000000000000000"), .after)
        XCTAssertEqual(late.items.map(\.guid), ["a", "b", "turn:" + one])
        // Control 2: an empty compatible forward page.
        let two = "0a1b2c3d-0000-4000-8000-000000000013"
        var empty = issuedStore(two)
        fenced(&empty, npage([], proof: proof()), .after)
        XCTAssertEqual(empty.items.map(\.guid), ["a", "turn:" + two])
        // Control 3: a limited compatible newest page that does not list the placeholder.
        let three = "0a1b2c3d-0000-4000-8000-000000000014"
        var limited = issuedStore(three)
        limited.invalidateCursors()
        fenced(&limited, npage([item("a", 50), item("b", 160)], proof: proof(),
                               before: "v3:5:0000000000000000", earlier: true), .newest)
        XCTAssertEqual(limited.items.map(\.guid), ["a", "turn:" + three, "b"])
    }

    func testWrongScopeOrEpochProofIsANoOp() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000015"
        let key = "turn:" + turn
        var store = issuedStore(turn)
        fenced(&store, npage([], proof: proof(Self.scopeB, withdrawn: [(key, "1")])), .after)
        fenced(&store, npage([], proof: proof(ThreadScope(account: "pairing-a", conversation: "other"),
                                              withdrawn: [(key, "1")])), .after)
        fenced(&store, npage([], proof: proof(epoch: "e0", withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", key])
        // A request issued for another scope can't apply at all, even its rows.
        let fence = store.requestFence(scope: Self.scopeB)
        XCTAssertNil(store.apply(npage([item("x", 70)], proof: proof(Self.scopeB, withdrawn: [(key, "1")])),
                                 kind: .after, fence: fence, currentScope: Self.scopeA))
        XCTAssertEqual(store.items.map(\.guid), ["a", key])
    }

    func testResponseRequestedBeforeRefreshOrRestartChangesNothing() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000016"
        let key = "turn:" + turn
        var store = issuedStore(turn)
        let before = store
        let oldFence = store.requestFence(scope: Self.scopeA)
        store.invalidateRequests()
        let late = npage([item("x", 70)], proof: proof(withdrawn: [(key, "1")]))
        XCTAssertNil(store.apply(late, kind: .after, fence: oldFence, currentScope: Self.scopeA))
        XCTAssertEqual(store.items, before.items)
        XCTAssertEqual(store.after, before.after)
        // An epoch restart fences too.
        let preRestart = store.requestFence(scope: Self.scopeA)
        store.apply(npage([item("n", 10)], proof: nil, epoch: "e2"), kind: .newest)
        XCTAssertNil(store.apply(npage([item("y", 20)], proof: nil, epoch: "e2"),
                                 kind: .after, fence: preRestart, currentScope: Self.scopeA))
        XCTAssertEqual(store.items.map(\.guid), ["n"])
    }

    func testDuplicateWithdrawalIsHarmless() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000017"
        let key = "turn:" + turn
        var store = issuedStore(turn, extra: [item("b", 120)])
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1"), (key, "1")])), .after)
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", "b"])
    }

    func testLateWithdrawalCannotRemoveAReissuedPlaceholder() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000018"
        let key = "turn:" + turn
        var store = issuedStore(turn)
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        fenced(&store, npage([pending(turn, ts: 200)], proof: proof(issued: [(key, "2")])), .after)
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", key])
        // A legacy re-send forgets the incarnation, so even the right one is ignored after it.
        store.apply(page([pending(turn, ts: 200)]), kind: .after)
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "2")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", key])
        fenced(&store, npage([pending(turn, ts: 200)], proof: proof(issued: [(key, "2")])), .after)
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "2")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a"])
    }

    func testUnknownIncarnationAndEarlierStaleOrResetPagesNeverPrune() {
        let turn = "0a1b2c3d-0000-4000-8000-000000000019"
        let key = "turn:" + turn
        // Issued only by a legacy page: incarnation unknown.
        var legacy = ThreadStore()
        legacy.apply(page([item("a", 50), pending(turn, ts: 100)]), kind: .newest)
        fenced(&legacy, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(legacy.items.map(\.guid), ["a", key])
        var store = issuedStore(turn)
        fenced(&store, npage([item("z", 10)], proof: proof(withdrawn: [(key, "1")]), before: nil), .before)
        fenced(&store, npage([item("y", 20)], proof: proof(withdrawn: [(key, "1")])), .anchor)
        fenced(&store, npage([item("c", 70)], proof: proof(withdrawn: [(key, "1")]), stale: true), .after)
        XCTAssertEqual(store.items.map(\.guid), ["z", "y", "a", "c", key])
    }

    func testWithdrawalNeverRemovesRealTextMediaOrTombstones() {
        let turn = "0a1b2c3d-0000-4000-8000-00000000001a"
        let photo = ThreadItemAttachment(id: "att-1", kind: "image", mime: "image/jpeg", name: "p.jpg", size: 10)
        let text = ThreadItem(guid: "text", ts: 10, text: "kept text")
        let media = ThreadItem(guid: "media", ts: 20, attachments: [photo])
        let tombstone = ThreadItem(guid: "unsent", ts: 30, fromMe: true, retracted: true)
        let sent = ThreadItem(guid: "sent", ts: 40, fromMe: true, text: "sent", origin: "mairon",
                              turn: ThreadTurnRef(id: turn))
        var store = ThreadStore()
        fenced(&store, npage([text, media, tombstone, sent], proof: proof(issued: [("text", "1"), ("sent", "1")])),
               .newest)
        fenced(&store, npage([], proof: proof(withdrawn: [("text", "1"), ("media", "1"), ("unsent", "1"),
                                                          ("sent", "1"), ("turn:" + turn, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["text", "media", "unsent", "sent"])
        XCTAssertEqual(store.items[0].text, "kept text")
        XCTAssertEqual(store.items[1].attachments, [photo])
        XCTAssertTrue(store.isRetracted(guid: "unsent"))
    }

    /// A withdrawn placeholder must not come back as the local optimistic bubble, also after a
    /// restore, while nothing claims the turn was sent, settled or answered.
    func testWithdrawnTurnKeepsLocalBubbleHiddenAcrossRestoreWithoutSettlement() throws {
        let turn = "0a1b2c3d-0000-4000-8000-00000000001b"
        let key = "turn:" + turn
        let id = UUID(uuidString: turn)!
        var store = issuedStore(turn)
        // Before withdrawal the placeholder itself hides the local bubble.
        XCTAssertTrue(store.hidesLocalOutgoing(turn: id, hasText: true, attachmentCount: 0))
        XCTAssertFalse(store.withdrew(turn: id))
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a"])
        XCTAssertTrue(store.withdrew(turn: id))
        XCTAssertTrue(store.hidesLocalOutgoing(turn: id, hasText: true, attachmentCount: 0))
        XCTAssertFalse(store.covers(turn: id))
        XCTAssertFalse(store.answered(turn: id))
        XCTAssertFalse(store.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 0))
        let restored = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(store.persisted()))
        XCTAssertTrue(restored.hidesLocalOutgoing(turn: id, hasText: true, attachmentCount: 0))
        // Reissued: pending again, covered by the new placeholder, not by the withdrawal.
        var reissued = restored
        reissued.apply(page([pending(turn, ts: 200)]), kind: .after)
        XCTAssertFalse(reissued.withdrew(turn: id))
        XCTAssertTrue(reissued.hidesLocalOutgoing(turn: id, hasText: true, attachmentCount: 0))
        // Another epoch is another conversation.
        var restarted = restored
        restarted.apply(page([item("n", 10)], epoch: "e2"), kind: .newest)
        XCTAssertFalse(restarted.withdrew(turn: id))
        // A turn that was never withdrawn or listed is shown as before.
        XCTAssertFalse(restored.hidesLocalOutgoing(turn: UUID(), hasText: true, attachmentCount: 0))
    }

    func testPersistedStoreWithoutWithdrawalsStillDecodes() throws {
        var store = ThreadStore()
        store.apply(page([item("a", 50)]), kind: .newest)
        var json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(store.persisted())) as! [String: Any]
        json.removeValue(forKey: "withdrawnTurns")
        let decoded = try JSONDecoder().decode(ThreadStore.self, from: JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(decoded.items.map(\.guid), ["a"])
        XCTAssertFalse(decoded.withdrew(turn: UUID()))
    }

    /// The GUID prefix is not enough: a same-GUID, same-incarnation placeholder that is no longer
    /// pending (or never was, or isn't a Mairon turn row) is retained.
    func testNonPendingPlaceholderWithSameGUIDAndIncarnationIsRetained() {
        let turn = "0a1b2c3d-0000-4000-8000-00000000001c"
        let key = "turn:" + turn
        func placeholder(_ state: String?, id: String? = nil, origin: String = "mairon",
                         answers: String? = nil) -> ThreadItem {
            ThreadItem(guid: key, ts: 100, fromMe: true, text: "hi", origin: origin,
                       turn: ThreadTurnRef(id: id ?? turn, state: state, answers: answers))
        }
        // Issued while pending, then re-listed as uncertain with the same incarnation.
        var moved = issuedStore(turn)
        fenced(&moved, npage([placeholder("uncertain")], proof: proof(issued: [(key, "1")])), .after)
        fenced(&moved, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(moved.items.map(\.guid), ["a", key])
        XCTAssertEqual(moved.items.last?.turn?.state, "uncertain")
        // Never pending, or not a Mairon turn row for this GUID: never registered, never withdrawn.
        let shapes: [ThreadItem] = [placeholder("uncertain"), placeholder("replied"), placeholder(nil),
                                    placeholder("pending", id: "0a1b2c3d-0000-4000-8000-0000000000ff"),
                                    placeholder("pending", origin: "external"),
                                    placeholder("pending", answers: "0a1b2c3d-0000-4000-8000-0000000000fe")]
        for shape in shapes {
            var store = ThreadStore()
            fenced(&store, npage([item("a", 50), shape], proof: proof(issued: [(key, "1")])), .newest)
            fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
            XCTAssertEqual(store.items.map(\.guid), ["a", key], "\(String(describing: shape.turn))")
        }
    }

    /// Incarnations are in memory only: a placeholder restored from disk is retained until a
    /// negotiated page issues it again, then the matching withdrawal applies.
    func testRestoredPlaceholderNeedsReissueBeforeWithdrawal() throws {
        let turn = "0a1b2c3d-0000-4000-8000-00000000001d"
        let key = "turn:" + turn
        let saved = issuedStore(turn)
        var store = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(saved.persisted()))
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a", key])
        fenced(&store, npage([pending(turn, ts: 100)], proof: proof(issued: [(key, "1")])), .after)
        fenced(&store, npage([], proof: proof(withdrawn: [(key, "1")])), .after)
        XCTAssertEqual(store.items.map(\.guid), ["a"])
    }

    func testLocalTurnIsCoveredOnceTheServerHasIt() {
        let id = UUID()
        var store = ThreadStore()
        XCTAssertFalse(store.covers(turn: id))
        let ref = ThreadTurnRef(id: id.uuidString.lowercased(), state: "pending")
        store.apply(page([ThreadItem(guid: "g", ts: 1, fromMe: true, text: "x", origin: "mairon", turn: ref)]), kind: .newest)
        XCTAssertTrue(store.covers(turn: id))
        XCTAssertFalse(store.covers(turn: UUID()))
        let reply = ThreadItem(guid: "r", ts: 2, text: "answer", turn: ThreadTurnRef(id: nil, state: "replied", answers: id.uuidString.lowercased()))
        var onlyReply = ThreadStore()
        onlyReply.apply(page([reply]), kind: .newest)
        XCTAssertFalse(onlyReply.covers(turn: id), "an answer alone does not stand in for the sent turn")
    }

    func testCorrelatedOutgoingNeedsVisibleContentOrAnAuthoritativeRetraction() {
        let id = UUID()
        let turn = ThreadTurnRef(id: id.uuidString.lowercased(), state: "pending")
        var store = ThreadStore()
        store.apply(page([ThreadItem(guid: "out", ts: 1, fromMe: true, origin: "mairon", turn: turn)]), kind: .newest)
        XCTAssertTrue(store.covers(turn: id))
        XCTAssertFalse(store.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 0))
        store.apply(page([ThreadItem(guid: "out", ts: 1, fromMe: true, text: "Sent", origin: "mairon", turn: turn)]), kind: .after)
        XCTAssertTrue(store.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 0))
        XCTAssertFalse(store.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 1))
        store.apply(page([ThreadItem(guid: "out", ts: 1, fromMe: true, retracted: true, origin: "mairon", turn: turn)]), kind: .after)
        XCTAssertTrue(store.retractedOutgoing(turn: id))
        XCTAssertTrue(store.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 1))
    }

    func testUncorrelatedTombstoneKeepsOnlySameEpochOutgoingGUIDIdentity() throws {
        let id = UUID()
        let turn = ThreadTurnRef(id: id.uuidString.lowercased(), state: "pending")
        let partial = ThreadItem(guid: "out", ts: 1, fromMe: true, text: "Header", origin: "mairon", turn: turn)
        let tombstone = ThreadItem(guid: "out", ts: 1, fromMe: true, retracted: true)
        var seed = ThreadStore()
        seed.apply(page([partial]), kind: .newest)
        XCTAssertFalse(seed.coversVisibleOutgoing(turn: id, hasText: true, attachmentCount: 1))
        var unrelated = seed
        unrelated.apply(page([ThreadItem(guid: "other", ts: 1, fromMe: true, retracted: true)]), kind: .after)
        XCTAssertFalse(unrelated.retractedOutgoing(turn: id))
        var inbound = seed
        inbound.apply(page([ThreadItem(guid: "out", ts: 1, retracted: true)]), kind: .after)
        XCTAssertFalse(inbound.retractedOutgoing(turn: id))
        var crossEpoch = seed
        crossEpoch.apply(page([tombstone], epoch: "different"), kind: .newest)
        XCTAssertFalse(crossEpoch.retractedOutgoing(turn: id))
        for reset in [false, true] {
            var store = seed
            store.apply(page([tombstone], reset: reset), kind: .after)
            XCTAssertTrue(store.retractedOutgoing(turn: id), "same-GUID authoritative retraction")
            XCTAssertNil(store.items.first?.text, "must not restore the unsent body")
            XCTAssertNil(store.items.first?.turn?.state, "must not copy the prior delivery status")
            store = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(store.persisted()))
            XCTAssertTrue(store.retractedOutgoing(turn: id), "persisted authoritative retraction")
            store.apply(page([partial]), kind: .after)
            XCTAssertTrue(store.retractedOutgoing(turn: id), "delayed page must not undo unsend")
        }
    }

    func testOnlyVisibleCorrelatedIncomingAnswerReplacesCachedContent() {
        let id = UUID()
        let answer = ThreadTurnRef(answers: id.uuidString.lowercased())
        var store = ThreadStore()
        store.apply(page([ThreadItem(guid: "not-answer", ts: 1, fromMe: true, text: "outgoing", turn: answer),
                          ThreadItem(guid: "in", ts: 2, turn: answer)]), kind: .newest)
        XCTAssertFalse(store.coversVisibleIncomingAnswer(turn: id, hasText: true, attachmentCount: 1))
        store.apply(page([ThreadItem(guid: "in", ts: 2, text: "reply", turn: answer)]), kind: .after)
        XCTAssertFalse(store.coversVisibleIncomingAnswer(turn: id, hasText: true, attachmentCount: 1))
        let file = ThreadItemAttachment(id: "reply-file", kind: "file", name: "reply.txt")
        store.apply(page([ThreadItem(guid: "in", ts: 2, text: "reply", attachments: [file], turn: answer)]), kind: .after)
        XCTAssertTrue(store.coversVisibleIncomingAnswer(turn: id, hasText: true, attachmentCount: 1))
        XCTAssertFalse(store.coversVisibleIncomingAnswer(turn: UUID(), hasText: true, attachmentCount: 1))
        store.apply(page([ThreadItem(guid: "in", ts: 2, retracted: true, turn: answer)]), kind: .after)
        XCTAssertTrue(store.coversVisibleIncomingAnswer(turn: id, hasText: true, attachmentCount: 1), "do not resurrect a retracted incoming answer")
    }

    func testDelayedPartialCanonicalOutboundDoesNotEraseSettledTextOrAttachments() throws {
        let id = UUID()
        let turn = ThreadTurnRef(id: id.uuidString.lowercased(), state: "replied")
        let attachment = ThreadItemAttachment(id: "file", kind: "file", name: "fixture.txt")
        var store = ThreadStore()
        let complete = ThreadItem(guid: "out", ts: 1, fromMe: true, text: "Settled", attachments: [attachment], origin: "mairon", turn: turn)
        let partial = ThreadItem(guid: "out", ts: 1, fromMe: true, origin: "mairon", turn: turn)
        store.apply(page([complete]), kind: .newest)
        store.apply(page([partial]), kind: .after)
        XCTAssertEqual(store.items, [complete])
        store.apply(page([partial], reset: true), kind: .after)
        XCTAssertEqual(store.items, [complete])
        store = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(store.persisted()))
        XCTAssertEqual(store.items, [complete])
        let tombstone = ThreadItem(guid: "out", ts: 1, fromMe: true, retracted: true, origin: "mairon", turn: turn)
        store.apply(page([tombstone]), kind: .after)
        store.apply(page([complete]), kind: .after)
        XCTAssertEqual(store.items, [tombstone])
        store.apply(page([partial], epoch: "different"), kind: .newest)
        XCTAssertEqual(store.items, [partial], "no carryover across relay identity")
    }

    func testEmptySameEpochResetAndPersistencePreserveVisibleRowsButNotStaleCursors() throws {
        var store = ThreadStore()
        let own = item("out", 100)
        let incoming = ThreadItem(guid: "in", ts: 200, text: "Reply")
        store.apply(page([own, incoming], after: "v3:20:0011223344556677"), kind: .newest)
        XCTAssertEqual(store.apply(page([], reset: true), kind: .after), .restarted)
        let restored = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(store.persisted()))
        XCTAssertEqual(restored.items, [own, incoming])
        XCTAssertEqual(restored.nextRequest().kind, .newest)
        var next = restored
        next.apply(page([ThreadItem(guid: "new", ts: 300, text: "New reply")]), kind: .newest)
        XCTAssertEqual(next.items.map(\.guid), ["out", "in", "new"])
        next.apply(page([], epoch: "different"), kind: .after)
        XCTAssertTrue(next.isEmpty)
    }

    func testAnsweredNeedsTheReplyItemNotJustTheSentTurn() {
        let id = UUID()
        let key = id.uuidString.lowercased()
        var store = ThreadStore()
        store.apply(page([ThreadItem(guid: "g", ts: 1, fromMe: true, text: "q", origin: "mairon", turn: ThreadTurnRef(id: key, state: "replied"))]), kind: .newest)
        XCTAssertFalse(store.answered(turn: id))
        store.apply(page([ThreadItem(guid: "r", ts: 2, text: "a", turn: ThreadTurnRef(state: "replied", answers: key))]), kind: .after)
        XCTAssertTrue(store.answered(turn: id))
    }

    func testHandedOffDraftIsCoveredByItsRealHeaderRow() throws {
        let id = UUID()
        let url = try XCTUnwrap(InstinctMessageHandoff.url(contact: "+15551234567", message: "Status please", id: id.uuidString.lowercased()))
        let body = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "body" }?.value)
        var store = ThreadStore()
        store.apply(page([
            ThreadItem(guid: "other", ts: 10, fromMe: true, text: "MAIRON \(UUID().uuidString.lowercased())\nAutonomy rules: x", origin: "external"),
            ThreadItem(guid: "plain", ts: 11, fromMe: true, text: "Status please", origin: "external"),
            ThreadItem(guid: "incoming", ts: 12, fromMe: false, text: body, origin: "external")
        ]), kind: .newest)
        XCTAssertFalse(store.covers(handedOff: id), "other ids, bare text and incoming rows do not match")
        store.apply(page([ThreadItem(guid: "sent", ts: 20, fromMe: true, text: body, origin: "external")]), kind: .after)
        XCTAssertEqual(store.items.last?.text?.components(separatedBy: "\n").first, "MAIRON \(id.uuidString.lowercased())")
        XCTAssertTrue(store.covers(handedOff: id))
        XCTAssertFalse(store.covers(handedOff: UUID()))
        XCTAssertTrue(store.contains(guid: "sent"))
        XCTAssertFalse(store.contains(guid: "missing"))
    }

    func testAnAnswerArrivingLaterLeavesTheSentItemStaleButAnswered() {
        let id = UUID()
        let key = id.uuidString.lowercased()
        var store = ThreadStore()
        store.apply(page([ThreadItem(guid: "q", ts: 1, fromMe: true, text: "q", origin: "mairon", turn: ThreadTurnRef(id: key, state: "pending"))]), kind: .newest)
        store.apply(page([ThreadItem(guid: "a", ts: 2, text: "a", turn: ThreadTurnRef(state: "replied", answers: key))]), kind: .after)
        XCTAssertEqual(store.items.first { $0.guid == "q" }?.turn?.state, "pending", "the relay does not re-emit the sent row when its answer arrives")
        XCTAssertTrue(store.answered(turn: id), "so the row must be told the turn is answered")
    }

    func testEpochChangeDropsTheCacheAndReloadsFromTheNewestPage() {
        var store = ThreadStore()
        store.apply(page([item("a", 100)], epoch: "old"), kind: .newest)
        XCTAssertEqual(store.apply(page([item("b", 200)], epoch: "new"), kind: .after), .restarted)
        XCTAssertTrue(store.isEmpty)
        XCTAssertEqual(store.nextRequest().kind, .newest)
        XCTAssertEqual(store.apply(page([item("b", 200)], epoch: "new"), kind: .newest), .applied)
        XCTAssertEqual(store.items.map(\.guid), ["b"])
        XCTAssertEqual(store.epoch, "new")
    }

    func testEpochChangeOnANewestPageReplacesTheCache() {
        var store = ThreadStore()
        store.apply(page([item("a", 100)], epoch: "old"), kind: .newest)
        store.apply(page([item("b", 200)], epoch: "new"), kind: .newest)
        XCTAssertEqual(store.items.map(\.guid), ["b"])
    }

    func testResetPageReplacesTheCache() {
        var store = ThreadStore()
        store.apply(page([item("a", 100), item("b", 200)]), kind: .newest)
        store.apply(page([item("c", 300)], after: "v3:5:0000000000000000", before: "v3:4:0000000000000000",
                         earlier: true, reset: true), kind: .after)
        XCTAssertEqual(store.items.map(\.guid), ["c"])
        XCTAssertEqual(store.after, "v3:5:0000000000000000")
        XCTAssertTrue(store.canLoadEarlier)
    }

    func testEarlierPagesPrependWithoutTouchingTheNewCursorOrOverwritingFresherItems() {
        var store = ThreadStore()
        store.apply(page([item("c", 300, text: "fresh")], after: "v3:30:0000000000000000",
                         before: "v3:20:0000000000000000", earlier: true), kind: .newest)
        let older = page([item("a", 100), item("b", 200), item("c", 300, text: "stale")], after: nil,
                         before: "v3:10:0000000000000000", earlier: true)
        store.apply(older, kind: .before)
        XCTAssertEqual(store.items.map(\.guid), ["a", "b", "c"])
        XCTAssertEqual(store.items.last?.text, "fresh")
        XCTAssertEqual(store.after, "v3:30:0000000000000000")
        XCTAssertEqual(store.before, "v3:10:0000000000000000")
        store.apply(page([item("0", 50)], after: nil, before: nil, earlier: false), kind: .before)
        XCTAssertFalse(store.hasEarlier)
        XCTAssertNil(store.earlierRequest())
    }

    func testNewerPagesDoNotChangeWhetherEarlierHistoryExists() {
        var store = ThreadStore()
        store.apply(page([item("a", 100)], before: "v3:2:0000000000000000", earlier: true), kind: .newest)
        store.apply(page([item("b", 200)], after: "v3:11:0000000000000000", before: nil, earlier: false), kind: .after)
        XCTAssertTrue(store.hasEarlier)
        XCTAssertEqual(store.before, "v3:2:0000000000000000")
    }

    func testStaleFlagFollowsTheLatestForwardPage() {
        var store = ThreadStore()
        store.apply(page([item("a", 100)], stale: true), kind: .newest)
        XCTAssertTrue(store.stale)
        store.apply(page([], stale: false), kind: .after)
        XCTAssertFalse(store.stale)
    }

    func testRequestsFollowTheCursorsAndDrainAHasMoreBacklogFirst() {
        var store = ThreadStore()
        XCTAssertEqual(store.nextRequest(), ThreadRequest(kind: .newest, after: nil, before: nil, limit: 100, waitMs: 0))
        store.apply(page([item("a", 100)], after: "v3:10:0000000000000000"), kind: .newest)
        XCTAssertEqual(store.nextRequest(), ThreadRequest(kind: .after, after: "v3:10:0000000000000000", before: nil, limit: 100, waitMs: 6000))
        store.apply(page([item("b", 200)], after: "v3:20:0000000000000000", more: true), kind: .after)
        XCTAssertEqual(store.nextRequest(), ThreadRequest(kind: .after, after: "v3:20:0000000000000000", before: nil, limit: 200, waitMs: 0))
        store.apply(page([item("c", 300)], after: "v3:30:0000000000000000"), kind: .after)
        XCTAssertEqual(store.nextRequest().waitMs, 6000)
    }

    func testPersistenceKeepsTheNewest500AndReanchorsOlderHistory() throws {
        var store = ThreadStore()
        let many = (1...650).map { item(String(format: "g%04d", $0), $0) }
        store.apply(page(Array(many[400...]), before: "v3:400:0000000000000000", earlier: true), kind: .newest)
        store.apply(page(Array(many[..<400]), after: nil, before: "v3:1:0000000000000000", earlier: true), kind: .before)
        XCTAssertEqual(store.items.count, 650)
        let saved = store.persisted()
        XCTAssertEqual(saved.items.count, 500)
        XCTAssertEqual(saved.items.first?.guid, "g0151")
        XCTAssertEqual(saved.items.last?.guid, "g0650")
        XCTAssertNil(saved.before)
        XCTAssertTrue(saved.hasEarlier)
        XCTAssertEqual(saved.nextRequest().kind, .anchor, "older history needs a fresh cursor before long polling")
        var small = ThreadStore()
        small.apply(page(Array(many[..<10]), before: "v3:1:0000000000000000", earlier: true), kind: .newest)
        XCTAssertEqual(small.persisted(), small)
        let restored = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(saved))
        XCTAssertEqual(restored, saved)
    }

    func testBackoffGrowsOnFailureAndResetsOnSuccess() {
        var backoff = ThreadBackoff()
        XCTAssertEqual(backoff.delay, 0)
        backoff.failed(); XCTAssertEqual(backoff.delay, 3)
        backoff.failed(); XCTAssertEqual(backoff.delay, 6)
        for _ in 0..<10 { backoff.failed() }
        XCTAssertEqual(backoff.delay, 30)
        backoff.succeeded(empty: false); XCTAssertEqual(backoff.delay, 0)
        backoff.succeeded(empty: true); XCTAssertEqual(backoff.delay, 0.5)
        backoff.failed(); XCTAssertEqual(backoff.delay, 3)
    }

    // MARK: against a fake relay

    func testTwoStoresWithDifferentPageSizesEqualTheSinglePassResult() async throws {
        let relay = FakeRelay(count: 450, tiedAt: 100..<130)
        let expected = relay.allItems()
        for (newest, catchUp) in [(100, 200), (7, 13), (200, 1)] {
            var store = ThreadStore()
            try await relay.sync(&store, limit: newest, catchUpLimit: catchUp)
            relay.loadAllEarlier(&store, limit: newest)
            XCTAssertEqual(store.items, expected, "page sizes \(newest)/\(catchUp)")
        }
    }

    func testBeforePagingFromTheNewestPageReachesTheOldestWithNoGapOrRepeat() async throws {
        let relay = FakeRelay(count: 450, tiedAt: 100..<130)
        var store = ThreadStore()
        try await relay.sync(&store, limit: 100, catchUpLimit: 200)
        var seen = store.items.map(\.guid)
        var calls = 0
        while let request = store.earlierRequest(limit: 100) {
            let page = relay.serve(request)
            seen = page.items.map(\.guid) + seen
            store.apply(page, kind: .before)
            calls += 1
            XCTAssertLessThan(calls, 20)
        }
        XCTAssertEqual(seen, relay.allItems().map(\.guid), "pages concatenated oldest-first are exactly the conversation")
        XCTAssertEqual(store.items.map(\.guid), relay.allItems().map(\.guid))
        XCTAssertFalse(store.hasEarlier)
    }

    func testRestartConvergesToTheFreshLoad() async throws {
        let relay = FakeRelay(count: 120, tiedAt: 10..<12)
        var live = ThreadStore()
        try await relay.sync(&live, limit: 50, catchUpLimit: 50)
        var restarted = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(live.persisted()))
        relay.append(count: 75)
        relay.edit(guidIndex: 100, text: "edited later")
        try await relay.sync(&restarted, limit: 50, catchUpLimit: 50)
        var fresh = ThreadStore()
        try await relay.sync(&fresh, limit: 200, catchUpLimit: 200)
        XCTAssertEqual(restarted.items, fresh.items.suffix(restarted.items.count))
        XCTAssertEqual(restarted.items.count, 125)
        XCTAssertEqual(Set(restarted.items.map(\.guid)).count, restarted.items.count)
        XCTAssertEqual(restarted.items.first { $0.guid == relay.guid(100) }?.text, "edited later")
    }

    func testLateEditOnAnOldRowIsDeliveredWithoutNewRows() async throws {
        let relay = FakeRelay(count: 60, tiedAt: 0..<0)
        var store = ThreadStore()
        try await relay.sync(&store, limit: 100, catchUpLimit: 100)
        relay.edit(guidIndex: 1, text: "changed")
        try await relay.sync(&store, limit: 100, catchUpLimit: 100)
        XCTAssertEqual(store.items.first { $0.guid == relay.guid(1) }?.text, "changed")
        XCTAssertEqual(store.items.count, 60)
    }

    func testRelayRestartWithANewEpochReloadsInsteadOfMixingConversations() async throws {
        let relay = FakeRelay(count: 30, tiedAt: 0..<0)
        var store = ThreadStore()
        try await relay.sync(&store, limit: 100, catchUpLimit: 100)
        relay.epoch = "other"
        relay.replaceRows(count: 5, prefix: "n")
        try await relay.sync(&store, limit: 100, catchUpLimit: 100)
        XCTAssertEqual(store.items.map(\.guid), relay.allItems().map(\.guid))
        XCTAssertEqual(store.epoch, "other")
    }

    func testCursorAheadOfTheRelayResetsTheCache() async throws {
        let relay = FakeRelay(count: 40, tiedAt: 0..<0)
        var store = ThreadStore()
        try await relay.sync(&store, limit: 100, catchUpLimit: 100)
        relay.truncate(to: 10)
        try await relay.sync(&store, limit: 100, catchUpLimit: 100)
        XCTAssertEqual(store.items.map(\.guid), relay.allItems().map(\.guid))
    }
}

/// A small model of the relay's thread contract: ROWID cursors, newest-first first page, edits re-emitted.
private final class FakeRelay {
    struct Row { var rowid: Int; var guid: String; var ts: Int; var text: String }
    var rows: [Row] = []
    var epoch = "epoch-1"
    private var touched = Set<String>()
    private var delivered = Set<String>()

    init(count: Int, tiedAt: Range<Int>) {
        for index in 0..<count {
            let ts = tiedAt.contains(index) ? 1_700_000_000_000 + tiedAt.lowerBound : 1_700_000_000_000 + index
            rows.append(Row(rowid: index + 1, guid: String(format: "g%04d", index), ts: ts, text: "m\(index)"))
        }
    }

    func guid(_ index: Int) -> String { String(format: "g%04d", index) }

    func append(count: Int) {
        let start = rows.count
        for index in start..<(start + count) {
            rows.append(Row(rowid: index + 1, guid: String(format: "g%04d", index), ts: 1_700_000_000_000 + index, text: "m\(index)"))
        }
    }

    func replaceRows(count: Int, prefix: String) {
        rows = (0..<count).map { Row(rowid: $0 + 1, guid: "\(prefix)\($0)", ts: 1_800_000_000_000 + $0, text: "n\($0)") }
    }

    func truncate(to count: Int) { rows = Array(rows.prefix(count)) }

    func edit(guidIndex: Int, text: String) {
        rows[guidIndex].text = text
        touched.insert(rows[guidIndex].guid)
    }

    func allItems() -> [ThreadItem] { rows.map(make).sorted { ($0.ts, $0.guid) < ($1.ts, $1.guid) } }

    private func make(_ row: Row) -> ThreadItem {
        ThreadItem(guid: row.guid, ts: row.ts, text: row.text, edited: row.text.hasPrefix("edited"))
    }

    private func cursor(_ rowid: Int) -> String { "v3:\(rowid):0000000000000000" }
    private func rowid(_ cursor: String) -> Int { Int(cursor.split(separator: ":")[1])! }

    func serve(_ request: ThreadRequest) -> ThreadPage {
        let top = rows.last?.rowid ?? 0
        func newest(reset: Bool) -> ThreadPage {
            let chosen = Array(rows.suffix(request.limit))
            let earlier = rows.count > chosen.count
            touched.removeAll()
            return ThreadPage(items: chosen.map(make), nextAfter: cursor(top),
                              prevBefore: earlier ? cursor(chosen.first!.rowid) : nil, hasEarlier: earlier,
                              hasMore: false, reset: reset, epoch: epoch)
        }
        switch request.kind {
        case .newest, .anchor:
            return newest(reset: false)
        case .before:
            let pool = rows.filter { $0.rowid < rowid(request.before!) }
            let chosen = Array(pool.suffix(request.limit))
            let earlier = pool.count > chosen.count
            return ThreadPage(items: chosen.map(make), nextAfter: nil,
                              prevBefore: earlier ? cursor(chosen.first!.rowid) : nil, hasEarlier: earlier,
                              hasMore: false, epoch: epoch)
        case .after:
            let from = rowid(request.after!)
            if from > top { return newest(reset: true) }
            let pool = rows.filter { $0.rowid > from }
            let chosen = Array(pool.prefix(request.limit))
            let processed = chosen.last?.rowid ?? from
            var items = chosen.map(make)
            for row in rows where touched.contains(row.guid) && !chosen.contains(where: { $0.guid == row.guid }) {
                items.append(make(row))
            }
            let more = pool.count > chosen.count
            if !more { touched.removeAll() }
            return ThreadPage(items: items, nextAfter: cursor(processed), hasMore: more, epoch: epoch)
        }
    }

    /// The same loop the app runs, stopped once a long poll would be next.
    func sync(_ store: inout ThreadStore, limit: Int, catchUpLimit: Int) async throws {
        for _ in 0..<500 {
            let planned = store.nextRequest(limit: limit)
            let request = planned.kind == .after && planned.waitMs == 0
                ? ThreadRequest(kind: .after, after: planned.after, before: nil, limit: catchUpLimit, waitMs: 0)
                : planned
            let page = serve(request)
            store.apply(page, kind: request.kind)
            if request.kind == .after && store.nextRequest().waitMs > 0 { return }
        }
        XCTFail("sync did not settle")
    }

    /// Walks the before cursors back to the oldest message.
    func loadAllEarlier(_ store: inout ThreadStore, limit: Int) {
        var calls = 0
        while let request = store.earlierRequest(limit: limit) {
            store.apply(serve(request), kind: .before)
            calls += 1
            if calls > 500 { return XCTFail("paging did not end") }
        }
    }
}
