import Foundation
import XCTest
@testable import MaironCore

/// Two clients, one relay: a turn closes only on the relay's exact correlation; reply-edge asks start only
/// from pages the existing feed fetched, run beside paging (bounded, fair, cancellable), deliver each
/// answer on its own, and have no per-turn limit; nothing a late, duplicate or partial response carries
/// can erase or bring back a row.
final class QueueConvergenceTests: XCTestCase {
    private func turn(_ n: Int) -> UUID { UUID(uuidString: String(format: "00000000-0000-4000-8000-%012d", n))! }
    private func header(_ n: Int, state: String = "pending") -> ThreadItem {
        ThreadItem(guid: "h\(n)", ts: n * 10, fromMe: true, text: "ask \(n)", origin: "mairon",
                   turn: ThreadTurnRef(id: turn(n).uuidString.lowercased(), state: state))
    }
    /// A plain native iMessage reply whose thread originator is exactly that header row.
    private func nativeReply(_ n: Int, to target: String) -> ThreadItem {
        ThreadItem(guid: "r\(n)", ts: n * 10 + 5, text: "reply \(n)", replyTo: ThreadQuote(guid: target, excerpt: nil))
    }
    private func page(_ items: [ThreadItem], after: String = "v3:10:0000000000000000", epoch: String = "e1",
                      reset: Bool = false) -> ThreadPage {
        ThreadPage(items: items, nextAfter: after, prevBefore: nil, hasEarlier: false, hasMore: false,
                   stale: false, reset: reset, epoch: epoch)
    }
    private func state(_ store: ThreadStore, _ guid: String) -> String? { store.items.first { $0.guid == guid }?.turn?.state }

    // MARK: reply-edge asks beside the feed

    /// A stand-in for the relay's status op whose answers the test releases one at a time. An ask that
    /// is never released stands for a slow relay (the real op can wait about six seconds per turn).
    private actor Relay {
        private var waiting: [UUID: [CheckedContinuation<ThreadTurnRef, Error>]] = [:]
        private(set) var asked: [UUID] = []
        func status(_ id: UUID) async throws -> ThreadTurnRef {
            asked.append(id)
            return try await withCheckedThrowingContinuation { waiting[id, default: []].append($0) }
        }
        func open(_ id: UUID) -> Bool { !(waiting[id] ?? []).isEmpty }
        /// nil answers with a failure; `as` answers with a receipt for some other turn.
        func answer(_ id: UUID, _ state: String?, as other: UUID? = nil) {
            guard var queue = waiting[id], !queue.isEmpty else { return }
            let next = queue.removeFirst()
            waiting[id] = queue
            if let state { next.resume(returning: ThreadTurnRef(id: (other ?? id).uuidString, state: state)) }
            else { next.resume(throwing: URLError(.timedOut)) }
        }
        func clearAsked() { asked = [] }
        /// Fails every ask still waiting, so no continuation outlives a test.
        func drain() {
            for queue in waiting.values { for next in queue { next.resume(throwing: CancellationError()) } }
            waiting = [:]
        }
    }

    /// What the app does with each delivered answer: settle that one turn in its cache.
    private actor Cache {
        var store: ThreadStore
        private(set) var delivered: [UUID] = []
        init(_ store: ThreadStore) { self.store = store }
        func settle(_ id: UUID, _ state: String) { delivered.append(id); store.settle(turn: id, state: state) }
        func apply(_ page: ThreadPage, kind: ThreadPageKind) { store.apply(page, kind: kind) }
        func candidates() -> [UUID] { store.replyEdgeTurns() }
        func answered(_ id: UUID) -> Bool { store.answered(turn: id) }
    }

    private func checker(_ relay: Relay, _ cache: Cache) -> ReplyEdgeChecker {
        ReplyEdgeChecker(status: { try await relay.status($0) }, deliver: { await cache.settle($0, $1) })
    }

    /// Test-side wait for an asynchronous effect (bounded; fails rather than hangs).
    private func eventually(_ what: String, _ condition: () async -> Bool) async {
        for _ in 0..<2000 {
            if await condition() { return }
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        XCTFail("timed out waiting for \(what)")
    }

    private func edgeBacked(_ range: ClosedRange<Int>) -> ThreadStore {
        var store = ThreadStore()
        store.apply(page(range.flatMap { [header($0), nativeReply($0, to: "h\($0)")] }), kind: .newest)
        return store
    }

    func testASlowOrFailedBacklogNeverHoldsUpPagesOrAReadyAnswer() async {
        let relay = Relay(), cache = Cache(edgeBacked(1...12)), edges = checker(relay, cache)
        // Page 1 lands: asks start and offer returns without waiting for any answer.
        let first = await edges.offer(await cache.candidates())
        XCTAssertEqual(first, (1...4).map(turn), "bounded: no fan-out to all twelve")
        // Pages keep landing while every ask hangs: each offer returns at once and starts nothing new.
        for n in 2...5 {
            await cache.apply(page([ThreadItem(guid: "p\(n)", ts: 200 + n, text: "page \(n)")],
                                   after: "v3:\(200 + n):0000000000000000"), kind: .after)
            let started = await edges.offer(await cache.candidates())
            XCTAssertEqual(started, [], "slots are full; the page is not held up")
        }
        let applied = await cache.store.items.filter { $0.guid.hasPrefix("p") }.count
        XCTAssertEqual(applied, 4, "every page applied while the asks hang")
        // One ask is ready while three stay slow: its answer is delivered on its own, right away.
        await eventually("ask for turn 3") { await relay.open(turn(3)) }
        await relay.answer(turn(3), "replied")
        await eventually("turn 3 settled") { await cache.answered(turn(3)) }
        let first1 = await cache.answered(turn(1))
        XCTAssertFalse(first1, "the slow asks are still out")
        // A failed ask frees its slot; nothing new starts until the next page.
        await relay.answer(turn(1), nil)
        await eventually("slots freed") { await edges.asking == Set([turn(2), turn(4)]) }
        await relay.clearAsked()
        try? await Task.sleep(nanoseconds: 20_000_000)
        let idle = await relay.asked
        XCTAssertEqual(idle, [], "no loop of its own: finished asks start nothing")
        let next = await edges.offer(await cache.candidates())
        XCTAssertEqual(next, [turn(5), turn(6)], "the next page asks turns never asked before")
        await edges.cancel()
        await relay.drain()
    }

    func testAnOlderTurnSettlesAfterMoreThanThreeNonfinalAnswers() async {
        let relay = Relay(), cache = Cache(edgeBacked(1...2)), edges = checker(relay, cache)
        let replies: [String?] = ["pending", "uncertain", nil, "pending", "uncertain"]
        for (n, reply) in replies.enumerated() {
            let started = await edges.offer(await cache.candidates())
            XCTAssertEqual(Set(started), [turn(1), turn(2)], "page \(n + 1)")
            await eventually("ask 1 open") { await relay.open(turn(1)) }
            await eventually("ask 2 open") { await relay.open(turn(2)) }
            await relay.answer(turn(1), reply)
            await relay.answer(turn(2), "pending")
            await eventually("asks done") { await edges.asking.isEmpty }
            let settled = await cache.answered(turn(1))
            XCTAssertFalse(settled, "still awaiting after page \(n + 1)")
        }
        let sixth = await edges.offer(await cache.candidates())
        XCTAssertEqual(Set(sixth), [turn(1), turn(2)], "page 6: the older turn is still asked")
        await eventually("ask open") { await relay.open(turn(1)) }
        await relay.answer(turn(1), "replied")
        await eventually("older turn settled") { await cache.answered(turn(1)) }
        let header1 = await cache.store.items.first { $0.guid == "h1" }?.turn?.state
        XCTAssertEqual(header1, "replied")
        await relay.answer(turn(2), "pending")
        await eventually("asks done") { await edges.asking.isEmpty }
        let after = await edges.offer(await cache.candidates())
        XCTAssertEqual(after, [turn(2)], "settled turns leave the rotation")
        await edges.cancel()
        await relay.drain()
    }

    func testRotationReachesEveryTurnAndNewTurnsGoFirst() {
        var rotation = ReplyEdgeChecks()
        let ids = (1...10).map(turn)
        var asked = [UUID]()
        for _ in 0..<3 { asked += rotation.take(ids, limit: 4) }
        XCTAssertEqual(Set(asked), Set(ids), "every turn within ceil(10 / 4) pages, none starved")
        XCTAssertEqual(rotation.take(ids, limit: 4), [turn(3), turn(4), turn(5), turn(6)], "least recently asked first")
        XCTAssertEqual(rotation.take(ids + [turn(11)], limit: 1), [turn(11)], "a turn never asked goes first")
        // 1, 2, 9 and 10 were all asked on pass 3 and 7, 8 on pass 2; with 7 and 8 excluded, the four
        // equal-age turns tie and come back in cache order.
        XCTAssertEqual(rotation.take(ids, limit: 4, excluding: [turn(7), turn(8)]), [turn(1), turn(2), turn(9), turn(10)],
                       "equal age: cache order")
        XCTAssertEqual(rotation.take(ids, limit: 0), [])
    }

    func testRotationNeverDoublesAnAskInFlight() {
        var rotation = ReplyEdgeChecks()
        let ids = (1...6).map(turn)
        XCTAssertEqual(rotation.take(ids, limit: 2, excluding: [turn(1), turn(2)]), [turn(3), turn(4)])
        XCTAssertEqual(rotation.take(ids, limit: 6, excluding: Set(ids)), [], "every turn already in flight")
        XCTAssertEqual(rotation.take(ids, limit: 6, excluding: [turn(5)]), [turn(1), turn(2), turn(6), turn(3), turn(4)],
                       "never asked first, then oldest; the excluded turn is left out")
    }

    func testOnlyTheExactReceiptIsDeliveredAndCancelDropsLateAnswers() async {
        let relay = Relay(), cache = Cache(edgeBacked(1...2)), edges = checker(relay, cache)
        await edges.offer(await cache.candidates())
        await eventually("ask 1 open") { await relay.open(turn(1)) }
        await eventually("ask 2 open") { await relay.open(turn(2)) }
        await relay.answer(turn(1), "replied", as: turn(2)) // A receipt for another turn.
        await eventually("ask done") { await !edges.asking.contains(turn(1)) }
        let wrong = await cache.delivered
        XCTAssertEqual(wrong, [], "a receipt naming another turn is not delivered")
        await edges.cancel()                                // Session ends: origin or pairing changed.
        await relay.answer(turn(2), "replied")
        try? await Task.sleep(nanoseconds: 20_000_000)
        let late = await cache.delivered, answered2 = await cache.answered(turn(2)), asking = await edges.asking
        XCTAssertEqual(late, [], "a superseded answer is dropped")
        XCTAssertFalse(answered2)
        XCTAssertTrue(asking.isEmpty)
        var store = ThreadStore()
        store.apply(page([header(1)]), kind: .newest)
        XCTAssertFalse(store.settle(turn: turn(1), state: "pending"))
        XCTAssertFalse(store.settle(turn: turn(1), state: "uncertain"))
        XCTAssertFalse(store.settle(turn: turn(2), state: "replied"), "a turn this cache doesn't hold")
        XCTAssertTrue(store.settle(turn: turn(1), state: "removed"))
        XCTAssertFalse(store.answered(turn: turn(1)), "removed is not answered")
        await relay.drain()
    }

    /// Holds one delivery right before it writes, until the test lets it go.
    private actor Parking {
        private var held: [CheckedContinuation<Void, Never>] = []
        func park() async { await withCheckedContinuation { held.append($0) } }
        var parked: Int { held.count }
        func release() { for next in held { next.resume() }; held = [] }
    }

    /// The app's write, reduced to what the fence guards: one cache, one count of state writes.
    private final class Sink: @unchecked Sendable {
        var store: ThreadStore
        var writes = 0
        init(_ store: ThreadStore) { self.store = store }
        func settle(_ id: UUID, _ state: String) { if store.settle(turn: id, state: state) { writes += 1 } }
        /// Read on the main actor, where the fenced writes land.
        func snapshot(_ id: UUID) async -> (writes: Int, answered: Bool) {
            await MainActor.run { (writes: writes, answered: store.answered(turn: id)) }
        }
    }

    /// A completion latch: each fenced delivery records, once it is over, whether its commit wrote.
    /// Tests wait for the delivery itself to finish instead of sleeping a fixed time.
    private actor Completions {
        private(set) var committed: [Bool] = []
        func record(_ wrote: Bool) { committed.append(wrote) }
    }

    /// The sink the app builds per sync session: park (the test's stand-in for a queued main-actor hop),
    /// then commit through the fence on the main actor, exactly as LaneThreads.syncThread does.
    private func fencedChecker(_ relay: Relay, _ sink: Sink, _ fence: SyncSessionFence, _ session: UInt64,
                               parking: Parking?, done: Completions? = nil) -> ReplyEdgeChecker {
        ReplyEdgeChecker(status: { try await relay.status($0) }, deliver: { id, state in
            if let parking { await parking.park() }
            let wrote = await MainActor.run { fence.commit(session) { sink.settle(id, state) } }
            await done?.record(wrote)
        })
    }

    func testAParkedDeliveryFromAReplacedSessionWritesNothing() async {
        let relay = Relay(), sink = Sink(edgeBacked(1...1)), fence = SyncSessionFence(), parking = Parking()
        let done = Completions()
        // Old session: the relay's answer is accepted and its delivery is parked just before the write.
        let old = fence.begin()
        let oldEdges = fencedChecker(relay, sink, fence, old, parking: parking, done: done)
        await oldEdges.offer(sink.store.replyEdgeTurns())
        await eventually("old ask open") { await relay.open(turn(1)) }
        await relay.answer(turn(1), "replied")
        await eventually("old delivery parked") { await parking.parked == 1 }
        // Replaced at the same origin and pairing (visibility, foreground or view change), then the old
        // session's cleanup runs late; it must not close the replacement.
        let new = fence.begin()
        await oldEdges.cancel()
        fence.end(old)
        XCTAssertTrue(fence.isCurrent(new), "old cleanup leaves the replacement alone")
        XCTAssertFalse(fence.isCurrent(old))
        // The old delivery is let go: zero state writes.
        await parking.release()
        await eventually("old delivery over") { await done.committed.count == 1 }
        let oldCommits = await done.committed
        XCTAssertEqual(oldCommits, [false], "the old delivery ran to its end and its commit was refused")
        let afterOld = await sink.snapshot(turn(1))
        XCTAssertEqual(afterOld.writes, 0, "a delivery from a replaced session writes nothing")
        XCTAssertFalse(afterOld.answered)
        // The new session asks again and settles.
        let newEdges = fencedChecker(relay, sink, fence, new, parking: nil)
        let started = await newEdges.offer(sink.store.replyEdgeTurns())
        XCTAssertEqual(started, [turn(1)])
        await eventually("new ask open") { await relay.open(turn(1)) }
        await relay.answer(turn(1), "replied")
        await eventually("new session settled") { await sink.snapshot(turn(1)).writes == 1 }
        let afterNew = await sink.snapshot(turn(1))
        XCTAssertTrue(afterNew.answered)
        await newEdges.cancel()
        await relay.drain()
    }

    func testAParkedDeliveryFromACancelledSessionWritesNothing() async {
        let relay = Relay(), sink = Sink(edgeBacked(1...1)), fence = SyncSessionFence(), parking = Parking()
        let done = Completions()
        let session = fence.begin()
        let edges = fencedChecker(relay, sink, fence, session, parking: parking, done: done)
        await edges.offer(sink.store.replyEdgeTurns())
        await eventually("ask open") { await relay.open(turn(1)) }
        await relay.answer(turn(1), "replied")
        await eventually("delivery parked") { await parking.parked == 1 }
        let stillAsking = await edges.asking
        XCTAssertEqual(stillAsking, [turn(1)], "the ask stays owned until its delivery is over")
        fence.end(session) // Cancelled with no replacement.
        await edges.cancel()
        await parking.release()
        await eventually("delivery over") { await done.committed.count == 1 }
        let commits = await done.committed
        XCTAssertEqual(commits, [false], "the delivery ran to its end and its commit was refused")
        let after = await sink.snapshot(turn(1))
        XCTAssertEqual(after.writes, 0)
        XCTAssertFalse(after.answered)
        XCTAssertFalse(fence.commit(session) {}, "a closed session commits nothing")
        await eventually("ask released after delivery") { await edges.asking.isEmpty }
        await relay.drain()
    }

    func testTwelveEdgeBackedTurnsCloseOnBothClients() async {
        for _ in 0..<2 { // iPhone, then Mac: each with its own cache and checker.
            let relay = Relay(), cache = Cache(edgeBacked(1...12)), edges = checker(relay, cache)
            await cache.apply(page([header(13)], after: "v3:300:0000000000000000"), kind: .after) // No edge.
            for _ in 0..<3 {
                let started = await edges.offer(await cache.candidates())
                for id in started {
                    await eventually("ask open") { await relay.open(id) }
                    await relay.answer(id, "replied")
                }
                await eventually("asks done") { await edges.asking.isEmpty }
            }
            for n in 1...12 {
                let answered = await cache.answered(turn(n))
                XCTAssertTrue(answered, "turn \(n), the ninth included")
            }
            let thirteenth = await cache.answered(turn(13)), asked = await relay.asked
            XCTAssertFalse(thirteenth)
            XCTAssertFalse(asked.contains(turn(13)), "no edge, never asked")
            XCTAssertEqual(asked.count, 12, "each turn asked once")
        }
    }

    func testNoGuessedCorrelationFromTextTimeOrPosition() async {
        var store = ThreadStore()
        // Same words, a second later, right below the ask, but no reply edge; and an edge to a different row.
        store.apply(page([header(1), ThreadItem(guid: "plain", ts: 11, text: "ask 1"),
                          ThreadItem(guid: "other", ts: 12, text: "x"), nativeReply(2, to: "other")]), kind: .newest)
        XCTAssertEqual(store.replyEdgeTurns(), [])
        // Even with an edge, the relay's own answer decides: two native replies are not unique, so it stays pending.
        store.apply(page([nativeReply(3, to: "h1"), nativeReply(4, to: "h1")], after: "v3:11:0000000000000000"), kind: .after)
        let relay = Relay(), cache = Cache(store), edges = checker(relay, cache)
        for _ in 0..<5 {
            let started = await edges.offer(await cache.candidates())
            XCTAssertEqual(started, [turn(1)])
            await eventually("ask open") { await relay.open(turn(1)) }
            await relay.answer(turn(1), "pending")
            await eventually("ask done") { await edges.asking.isEmpty }
        }
        let asked = await relay.asked, answered = await cache.answered(turn(1))
        let state = await cache.store.items.first { $0.guid == "h1" }?.turn?.state
        XCTAssertEqual(asked.count, 5, "one ask per page, never a guess")
        XCTAssertFalse(answered)
        XCTAssertEqual(state, "pending")
    }

    func testRacingDuplicateOrResetPagesCannotReopenASettledTurn() throws {
        var store = ThreadStore()
        store.apply(page([header(1), header(2), nativeReply(1, to: "h1")]), kind: .newest)
        XCTAssertTrue(store.settle(turn: turn(1), state: "replied"))
        XCTAssertFalse(store.settle(turn: turn(1), state: "replied"))
        store.apply(page([header(1)]), kind: .after)
        store.apply(page([header(1)]), kind: .before)
        store.apply(page([header(1), header(2)], reset: true), kind: .after)
        XCTAssertEqual(state(store, "h1"), "replied")
        XCTAssertEqual(state(store, "h2"), "pending")
        let restored = try JSONDecoder().decode(ThreadStore.self, from: JSONEncoder().encode(store.persisted()))
        XCTAssertEqual(state(restored, "h1"), "replied")
        var other = restored
        other.apply(page([header(1)], epoch: "e2"), kind: .newest)
        XCTAssertFalse(other.answered(turn: turn(1)), "another conversation starts with nothing settled")
    }

    private func entry(_ id: UUID, _ at: Double, state: SavedHistoryEntry.State = .accepted, answer: String? = nil) -> SavedHistoryEntry {
        SavedHistoryEntry(id: id, acceptedAt: at, state: state, text: "row \(at)", answer: answer)
    }

    func testSavedReadFreshnessSurvivesAnOlderCompletionAfterNewerFailure() {
        let firstRow = entry(UUID(), 1), delayedRow = entry(UUID(), 2), freshRow = entry(UUID(), 3)
        var view = SavedHistoryView()
        XCTAssertTrue(view.accept([firstRow], read: view.begin()))
        let delayed = view.begin(), failed = view.begin()
        view.fail(read: failed)
        XCTAssertTrue(view.showingStaleCopy)
        XCTAssertEqual(view.entries, [firstRow])
        XCTAssertTrue(view.accept([delayedRow], read: delayed), "retain the newest complete snapshot")
        XCTAssertEqual(view.entries, [delayedRow])
        XCTAssertTrue(view.showingStaleCopy, "A delayed older success must not erase the latest failure")
        XCTAssertTrue(view.accept([freshRow], read: view.begin()))
        XCTAssertFalse(view.showingStaleCopy, "only a fresh completed read clears the warning")
        view.fail(read: failed)
        XCTAssertFalse(view.showingStaleCopy, "an older failure cannot make a fresh copy stale")
        XCTAssertEqual(view.entries, [freshRow])
    }

    func testSavedReadFreshnessLabelsDelayedFirstSnapshotStaleAndClearsOnTeardown() {
        let row = entry(UUID(), 1)
        var view = SavedHistoryView()
        let delayed = view.begin(), failed = view.begin()
        view.fail(read: failed)
        XCTAssertTrue(view.needsConnection)
        XCTAssertTrue(view.accept([row], read: delayed))
        XCTAssertFalse(view.needsConnection)
        XCTAssertTrue(view.showingStaleCopy, "The delayed first snapshot must still be labeled stale")
        let inFlight = view.begin()
        view.clear()
        XCTAssertTrue(view.needsConnection)
        XCTAssertFalse(view.showingStaleCopy)
        XCTAssertFalse(view.accept([row], read: inFlight))
        XCTAssertTrue(view.entries.isEmpty)
    }

    func testSavedViewTakesOnlyTheNewestCompleteSnapshotWithoutACap() {
        let older = UUID(), removed = UUID(), replacement = UUID(), added = UUID()
        var view = SavedHistoryView()
        let asks = (1...12).map { _ in UUID() }
        XCTAssertTrue(view.accept([entry(older, 1, answer: "old"), entry(removed, 2)] + asks.enumerated().map { entry($1, 10 + Double($0)) },
                                  read: view.begin()))
        let early = view.begin(), late = view.begin()
        let authority = [entry(older, 1, answer: "old"), entry(removed, 2, state: .removed), entry(replacement, 3), entry(added, 4)]
            + asks.enumerated().map { entry($1, 10 + Double($0), answer: $0 == 8 ? "ninth answered" : nil) }
        XCTAssertTrue(view.accept(authority, read: late), "newer read lands first")
        XCTAssertFalse(view.accept([entry(older, 1), entry(removed, 2)], read: early), "older read lands late")
        XCTAssertFalse(view.accept(authority, read: late), "duplicate delivery")
        XCTAssertFalse(view.accept(nil, read: view.begin()), "partial or failed read")
        XCTAssertEqual(view.entries, authority)
        XCTAssertEqual(view.entries.first { $0.id == asks[8] }?.answer, "ninth answered")
        XCTAssertNil(view.entries.first { $0.id == removed }?.text)
        var reversed = SavedHistoryView()
        let first = reversed.begin(), second = reversed.begin()
        XCTAssertTrue(reversed.accept([entry(older, 1)], read: first))
        XCTAssertTrue(reversed.accept(authority, read: second), "a newer read is never dropped")
        let inFlight = view.begin()
        view.clear()
        XCTAssertTrue(view.entries.isEmpty)
        XCTAssertFalse(view.accept(authority, read: inFlight), "a read from before a disconnect")
    }
}
