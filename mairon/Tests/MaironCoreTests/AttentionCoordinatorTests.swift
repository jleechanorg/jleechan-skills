import Foundation
import XCTest
@testable import MaironCore

final class AttentionCoordinatorTests: XCTestCase {
    func testReadSurvivesRestartAndStaleSnapshotsHoldLastBadge() async throws {
        let root = try directory()
        defer { try? FileManager.default.removeItem(at: root) }
        let binding = UUID()
        let platform = FakePlatform(status: .authorized)
        let domain = "AttentionCoordinatorReadTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: domain))
        defer { defaults.removePersistentDomain(forName: domain) }
        let consent = UserDefaultsAttentionConsentStore(defaults: defaults)
        let store = AttentionDeviceStore(directory: root)
        let coordinator = AttentionCoordinator(
            binding: binding, indexStore: store, platform: platform,
            consent: consent, tapResolver: FakeTapResolver()
        )
        _ = try await coordinator.activate()
        let old = try replies([
            ["route": "route-a", "guid": "old", "historical": true],
        ])
        let seeded = try await coordinator.reconcile(binding: binding, replies: old)
        XCTAssertEqual(seeded.unread, 0)
        let current = try replies([
            ["route": "route-a", "guid": "one"],
            ["route": "route-b", "guid": "two"],
        ])
        let synced = try await coordinator.reconcile(binding: binding, replies: current)
        XCTAssertEqual(synced.unread, 2)
        let summary = try await coordinator.markRead(.init(route: "route-a", guid: "one"), binding: binding)
        XCTAssertEqual(summary.unread, 1)

        let stale = try await coordinator.reconcile(binding: binding, replies: [], stale: true)
        XCTAssertTrue(stale.stale)
        XCTAssertEqual(stale.badge, 1)

        let reopened = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root),
            platform: platform, consent: consent, tapResolver: FakeTapResolver()
        )
        _ = try await reopened.activate()
        let replay = try await reopened.reconcile(binding: binding, replies: current)
        XCTAssertEqual(replay.unread, 1)
        XCTAssertEqual(replay.alerts, 0)
    }

    func testAlertsAskOnceAfterOptInAndCoalescePerRouteWithOpaqueTapIDs() async throws {
        let root = try directory()
        defer { try? FileManager.default.removeItem(at: root) }
        let binding = UUID()
        let platform = FakePlatform(status: .notDetermined, requestedStatus: .authorized)
        let domain = "AttentionCoordinatorTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: domain))
        defer { defaults.removePersistentDomain(forName: domain) }
        let consent = UserDefaultsAttentionConsentStore(defaults: defaults)
        let resolver = FakeTapResolver()
        let coordinator = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root),
            platform: platform, consent: consent, tapResolver: resolver
        )
        _ = try await coordinator.activate()
        var platformState = await platform.snapshot()
        XCTAssertEqual(platformState.requests, 0)
        async let first: Void = coordinator.setAlertsOptedIn(true)
        async let second: Void = coordinator.setAlertsOptedIn(true)
        _ = await (first, second)
        platformState = await platform.snapshot()
        XCTAssertEqual(platformState.requests, 1)

        let old = try replies([["route": "route-a", "guid": "old", "historical": true]])
        _ = try await coordinator.reconcile(binding: binding, replies: old)
        let new = try replies([
            ["route": "route-a", "guid": "a1", "turn": "turn-a1"],
            ["route": "route-a", "turn": "turn-a1"],
            ["route": "route-a", "guid": "a2"],
            ["route": "route-b", "guid": "b1"],
        ])
        let candidates = [
            AttentionAlertCandidate(id: UUID(), route: "route-a", item: .reply(.init(route: "route-a", guid: "a1", turn: "turn-a1"))),
            AttentionAlertCandidate(id: UUID(), route: "route-a", item: .reply(.init(route: "route-a", turn: "turn-a1"))),
            AttentionAlertCandidate(id: UUID(), route: "route-a", item: .reply(.init(route: "route-a", guid: "a2"))),
            AttentionAlertCandidate(id: UUID(), route: "route-b", item: .reply(.init(route: "route-b", guid: "b1"))),
        ]
        let summary = try await coordinator.reconcile(binding: binding, replies: new, candidates: candidates)
        XCTAssertEqual(summary.unread, 3)
        platformState = await platform.snapshot()
        XCTAssertEqual(platformState.alerts.count, 2)
        XCTAssertTrue(platformState.alerts.allSatisfy {
            $0.title == "Mairon" && $0.body == "New activity in Mairon"
        })
        XCTAssertEqual(platformState.alerts.map(\.opaqueID).count, 2)
        let tappedID = platformState.alerts[0].opaqueID
        let destination = await coordinator.resolveTap(tappedID)
        XCTAssertEqual(destination, .chat(route: "route-a", item: "a2"))
        let otherBinding = UUID()
        _ = try await coordinator.activate(binding: otherBinding)
        let revokedDestination = await coordinator.resolveTap(tappedID)
        XCTAssertNil(revokedDestination)

        let reopened = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root),
            platform: platform, consent: consent, tapResolver: resolver
        )
        _ = try await reopened.activate()
        await reopened.setAlertsOptedIn(true)
        platformState = await platform.snapshot()
        XCTAssertEqual(platformState.requests, 1)
        let replay = try await reopened.reconcile(binding: binding, replies: new, candidates: candidates)
        XCTAssertEqual(replay.alerts, 0)
        platformState = await platform.snapshot()
        XCTAssertEqual(platformState.alerts.count, 2)
    }

    func testQueuedOldBindingSnapshotCannotCrossBindingSwitch() async throws {
        let root = try directory()
        defer { try? FileManager.default.removeItem(at: root) }
        let first = UUID()
        let second = UUID()
        let platform = SuspendedPlatform()
        let resolver = FakeTapResolver()
        let coordinator = AttentionCoordinator(
            binding: first, indexStore: AttentionDeviceStore(directory: root),
            platform: platform, consent: FakeConsentForBindingTests(),
            tapResolver: resolver
        )
        _ = try await coordinator.activate()
        await platform.pauseNextAuthorization()

        let firstReplies = try replies([["route": "old", "guid": "reply-from-first-binding"]])
        let inFlight = Task {
            try await coordinator.reconcile(binding: first, replies: firstReplies)
        }
        await platform.waitUntilPaused()

        let switchBinding = Task { try await coordinator.activate(binding: second) }
        var observedSecond = false
        for _ in 0..<100 {
            _ = await coordinator.resolveTap(UUID())
            if await resolver.lastBinding() == second {
                observedSecond = true
                break
            }
            await Task.yield()
        }
        XCTAssertTrue(observedSecond)

        do {
            _ = try await coordinator.reconcile(
                binding: first,
                replies: try replies([["route": "old", "guid": "late-first-binding-reply"]])
            )
            XCTFail("a queued old-binding snapshot crossed into the new binding")
        } catch {
            XCTAssertEqual(error as? AttentionCoordinator.Error, .bindingChanged)
        }

        await platform.resumeAuthorization()
        do {
            _ = try await inFlight.value
            XCTFail("an authorization callback from the retired binding was accepted")
        } catch {
            XCTAssertEqual(error as? AttentionCoordinator.Error, .bindingChanged)
        }
        let active = try await switchBinding.value
        XCTAssertEqual(active.unread, 0)
        let current = try await coordinator.reconcile(
            binding: second,
            replies: try replies([["route": "new", "guid": "new-binding-baseline", "historical": true]])
        )
        XCTAssertEqual(current.unread, 0)
    }

    func testReplyAlertPreferenceKeepsUnreadBadgeAndMigratesOlderConsent() async throws {
        let old = try XCTUnwrap(JSONDecoder().decode(
            AttentionConsent.self,
            from: Data(#"{"alertsOptedIn":true,"badgeOptedIn":true,"permissionRequested":true}"#.utf8)
        ))
        XCTAssertTrue(old.alertsOptedIn)
        XCTAssertTrue(old.replyAlertsOptedIn)
        XCTAssertTrue(old.decisionAlertsOptedIn)

        let root = try directory()
        defer { try? FileManager.default.removeItem(at: root) }
        let binding = UUID()
        let platform = FakePlatform(status: .authorized)
        let domain = "AttentionCoordinatorCategoryTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: domain))
        defer { defaults.removePersistentDomain(forName: domain) }
        let consent = UserDefaultsAttentionConsentStore(defaults: defaults)
        let coordinator = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root),
            platform: platform, consent: consent, tapResolver: FakeTapResolver()
        )
        _ = try await coordinator.activate()
        await coordinator.setBadgeOptedIn(true)
        await coordinator.setAlertsOptedIn(true)
        await coordinator.setReplyAlertsOptedIn(false)
        _ = try await coordinator.reconcile(binding: binding, replies: try replies([
            ["route": "instinct", "guid": "historic", "historical": true]
        ]))
        let candidate = AttentionAlertCandidate(
            id: UUID(), route: "instinct", item: .reply(.init(route: "instinct", guid: "new-reply"))
        )
        let result = try await coordinator.reconcile(
            binding: binding,
            replies: try replies([["route": "instinct", "guid": "new-reply"]]),
            candidates: [candidate]
        )
        XCTAssertEqual(result.unread, 1)
        let state = await platform.snapshot()
        XCTAssertTrue(state.alerts.isEmpty)
        XCTAssertEqual(state.badges.last, 1)
    }

    func testOffLaneTurnReceiptAliasesItsExactReplyGUIDAndScopesSameGUIDByRoute() async throws {
        let root = try directory()
        defer { try? FileManager.default.removeItem(at: root) }
        let binding = UUID()
        let platform = FakePlatform(status: .authorized)
        let domain = "AttentionCoordinatorOffLaneTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: domain))
        defer { defaults.removePersistentDomain(forName: domain) }
        let coordinator = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root), platform: platform,
            consent: UserDefaultsAttentionConsentStore(defaults: defaults), tapResolver: FakeTapResolver()
        )
        _ = try await coordinator.activate()
        await coordinator.setAlertsOptedIn(true)
        _ = try await coordinator.reconcile(binding: binding, replies: try replies([
            ["route": "origin|mac", "guid": "old", "historical": true]
        ]))

        let turn = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        let receipt = AttentionReplyIdentity(route: "origin|mac", turn: turn)
        let receiptCandidate = AttentionAlertCandidate(
            id: UUID(), route: receipt.route, item: .reply(receipt)
        )
        let first = try await coordinator.reconcile(
            binding: binding,
            replies: try replies([["route": receipt.route, "turn": turn]]),
            candidates: [receiptCandidate]
        )
        XCTAssertEqual(first.unread, 1)
        XCTAssertEqual(first.alerts, 1)

        let canonical = AttentionReplyIdentity(route: receipt.route, guid: "reply-guid", turn: turn)
        let duplicateCandidate = AttentionAlertCandidate(
            id: UUID(), route: canonical.route, item: .reply(canonical)
        )
        let aliased = try await coordinator.reconcile(
            binding: binding,
            replies: try replies([["route": canonical.route, "guid": "reply-guid", "turn": turn]]),
            candidates: [duplicateCandidate]
        )
        XCTAssertEqual(aliased.unread, 1)
        XCTAssertEqual(aliased.alerts, 0)

        let otherRoute = "origin|linux"
        let other = AttentionReplyIdentity(route: otherRoute, guid: "reply-guid")
        let separate = try await coordinator.reconcile(
            binding: binding,
            replies: try replies([
                ["route": canonical.route, "guid": "reply-guid", "turn": turn],
                ["route": otherRoute, "guid": "reply-guid"]
            ]),
            candidates: [AttentionAlertCandidate(id: UUID(), route: otherRoute, item: .reply(other))]
        )
        XCTAssertEqual(separate.unread, 2)
        XCTAssertEqual(separate.alerts, 1)
        let state = await platform.snapshot()
        XCTAssertEqual(state.alerts.count, 2)
    }

    private func directory() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: false)
        return url
    }

    private func replies(_ values: [[String: Any]]) throws -> [Attention.Reply] {
        try JSONDecoder().decode([Attention.Reply].self, from: JSONSerialization.data(withJSONObject: values))
    }
}

private actor FakePlatform: AttentionPlatformDriving {
    private(set) var requestCount = 0
    private(set) var alerts: [AttentionLocalAlert] = []
    private(set) var badges: [Int] = []
    private var status: AttentionAuthorization.Status
    private let requestedStatus: AttentionAuthorization.Status

    init(status: AttentionAuthorization.Status, requestedStatus: AttentionAuthorization.Status = .denied) {
        self.status = status
        self.requestedStatus = requestedStatus
    }

    func authorization() async -> AttentionAuthorization {
        .init(status: status, alertsEnabled: status == .authorized, badgesEnabled: status == .authorized)
    }

    func requestAuthorization() async -> AttentionAuthorization {
        requestCount += 1
        try? await Task.sleep(for: .milliseconds(30))
        status = requestedStatus
        return await authorization()
    }

    func setBadge(_ count: Int) async { badges.append(count) }
    func schedule(_ alert: AttentionLocalAlert) async { alerts.append(alert) }

    func snapshot() -> (requests: Int, alerts: [AttentionLocalAlert], badges: [Int]) {
        (requestCount, alerts, badges)
    }
}

private actor FakeTapResolver: AttentionTapResolving {
    struct Key: Hashable {
        let id: UUID
        let binding: UUID
    }

    var routes: [Key: AttentionTapDestination] = [:]
    private(set) var lastResolvedBinding: UUID?

    func register(_ id: UUID, destination: AttentionTapDestination, binding: UUID) async {
        routes[Key(id: id, binding: binding)] = destination
    }

    func resolve(_ id: UUID, binding: UUID) async -> AttentionTapDestination? {
        lastResolvedBinding = binding
        return routes[Key(id: id, binding: binding)]
    }

    func lastBinding() -> UUID? { lastResolvedBinding }
}

private actor SuspendedPlatform: AttentionPlatformDriving {
    private var shouldPauseAuthorization = false
    private var continuation: CheckedContinuation<Void, Never>?

    func pauseNextAuthorization() { shouldPauseAuthorization = true }

    func waitUntilPaused() async {
        while continuation == nil { await Task.yield() }
    }

    func resumeAuthorization() {
        let waiting = continuation
        continuation = nil
        waiting?.resume()
    }

    func authorization() async -> AttentionAuthorization {
        if shouldPauseAuthorization {
            shouldPauseAuthorization = false
            await withCheckedContinuation { continuation = $0 }
        }
        return AttentionAuthorization(status: .authorized, alertsEnabled: true, badgesEnabled: true)
    }

    func requestAuthorization() async -> AttentionAuthorization { await authorization() }
    func setBadge(_ count: Int) async {}
    func schedule(_ alert: AttentionLocalAlert) async {}
}

private final class FakeConsentForBindingTests: AttentionConsentStoring, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [UUID: AttentionConsent] = [:]

    func load(binding: UUID) -> AttentionConsent {
        lock.lock()
        defer { lock.unlock() }
        return values[binding] ?? AttentionConsent()
    }

    func save(_ consent: AttentionConsent, binding: UUID) {
        lock.lock()
        defer { lock.unlock() }
        values[binding] = consent
    }
}
