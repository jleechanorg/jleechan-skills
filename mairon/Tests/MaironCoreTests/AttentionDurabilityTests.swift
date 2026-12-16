import Foundation
import XCTest
@testable import MaironCore

final class AttentionDurabilityTests: XCTestCase {
    func testSaturatedAttemptLedgerKeepsCountsAndDistinctAlertsMovingAcrossReopen() async throws {
        let root = try directory()
        defer { try? FileManager.default.removeItem(at: root) }
        let binding = UUID()
        struct LegacyIndex: Codable {
            let binding: UUID
            let attention: Attention
            let alertAttempts: Set<UUID>
        }
        struct LegacyDiskIndex: Codable {
            let version: Int
            let index: LegacyIndex
        }
        let priorAttempts = (0..<1_024).map { _ in UUID() }
        let preexistingReply = Attention.Reply(route: "chat", guid: "already-unread")
        let preexistingDecision = Attention.Decision(workflow: "review", repository: "org/repo",
                                                     number: 99, head: "prior-head", actionable: true)
        var priorAttention = Attention()
        _ = priorAttention.apply(scope: binding.uuidString,
                                 replies: [.init(route: "chat", guid: "baseline", historical: true)], decisions: [])
        _ = priorAttention.apply(scope: binding.uuidString,
                                 replies: [preexistingReply], decisions: [preexistingDecision])
        let legacy = LegacyDiskIndex(version: 1, index: LegacyIndex(
            binding: binding, attention: priorAttention, alertAttempts: Set(priorAttempts)
        ))
        let legacyData = try JSONEncoder().encode(legacy)
        try legacyData.write(to: root.appendingPathComponent("attention-index.json"))
        let store = AttentionDeviceStore(directory: root)
        var full = try await store.activate(binding: binding)
        // Set encoding order is unspecified; verify membership rather than position.
        XCTAssertFalse(try full.recordAlertAttempt(priorAttempts[0]), "the legacy Set encoding remains readable")
        _ = try await store.save(full)

        let platform = RecordingPlatform()
        let resolver = SuspendedResolver()
        let coordinator = AttentionCoordinator(
            binding: binding, indexStore: store, platform: platform,
            consent: MemoryConsentStore(), tapResolver: resolver
        )
        let activated = try await coordinator.activate()
        XCTAssertEqual(activated.unread, 1, "loading the legacy index retains previously unread state")
        XCTAssertEqual(activated.decisions, 1, "loading the legacy index retains previously actionable decisions")
        _ = try await coordinator.reconcile(binding: binding,
            replies: [.init(route: "chat", guid: "baseline", historical: true), preexistingReply],
            decisions: [preexistingDecision])

        let firstReplyID = UUID()
        let firstDecisionID = UUID()
        let firstReply = Attention.Reply(route: "chat", guid: "reply-1")
        let firstDecision = Attention.Decision(workflow: "review", repository: "org/repo",
                                               number: 1, head: "head-1", actionable: true)
        let first = try await coordinator.reconcile(
            binding: binding, replies: [firstReply], decisions: [preexistingDecision, firstDecision],
            candidates: [
                .init(id: firstReplyID, route: "chat", item: .reply(.init(route: "chat", guid: "reply-1"))),
                .init(id: firstDecisionID, route: "queue", item: .decision(.init(
                    workflow: "review", repository: "org/repo", number: 1, head: "head-1"
                )))
            ]
        )
        XCTAssertEqual(first.unread, 2)
        XCTAssertEqual(first.decisions, 2)
        XCTAssertEqual(first.alerts, 2)

        let secondReplyID = UUID()
        let secondDecisionID = UUID()
        let secondReply = Attention.Reply(route: "chat", guid: "reply-2")
        let secondDecision = Attention.Decision(workflow: "review", repository: "org/repo",
                                                number: 2, head: "head-2", actionable: true)
        let second = try await coordinator.reconcile(
            binding: binding, replies: [firstReply, secondReply],
            decisions: [preexistingDecision, firstDecision, secondDecision],
            candidates: [
                .init(id: secondReplyID, route: "chat", item: .reply(.init(route: "chat", guid: "reply-2"))),
                .init(id: secondDecisionID, route: "queue", item: .decision(.init(
                    workflow: "review", repository: "org/repo", number: 2, head: "head-2"
                )))
            ]
        )
        XCTAssertEqual(second.unread, 3)
        XCTAssertEqual(second.decisions, 3)
        XCTAssertEqual(second.alerts, 2)
        let scheduled = await platform.scheduledCount()
        XCTAssertEqual(scheduled, 4)

        let recentStore = AttentionDeviceStore(directory: root)
        var recent = try await recentStore.activate(binding: binding)
        XCTAssertFalse(try recent.recordAlertAttempt(secondReplyID), "the newest attempt remains deduplicated after reopen")
        XCTAssertFalse(try recent.recordAlertAttempt(secondDecisionID), "the newest decision remains deduplicated after reopen")
        for _ in 0..<1_024 {
            XCTAssertTrue(try recent.recordAlertAttempt(UUID()))
        }
        _ = try await recentStore.save(recent)

        var evicted = try await AttentionDeviceStore(directory: root).activate(binding: binding)
        XCTAssertTrue(try evicted.recordAlertAttempt(firstReplyID), "the older attempt ID has aged out of the bounded ledger")
        let reopened = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root), platform: platform,
            consent: MemoryConsentStore(), tapResolver: SuspendedResolver()
        )
        _ = try await reopened.activate()
        let duplicate = try await reopened.reconcile(
            binding: binding, replies: [firstReply, secondReply],
            decisions: [preexistingDecision, firstDecision, secondDecision],
            candidates: [.init(id: firstReplyID, route: "chat", item: .reply(.init(route: "chat", guid: "reply-1")))]
        )
        XCTAssertEqual(duplicate.unread, 3)
        XCTAssertEqual(duplicate.decisions, 3)
        XCTAssertEqual(duplicate.alerts, 0, "the reducer's persisted already-seen state suppresses duplicates after ID eviction")
        let afterReplay = await platform.scheduledCount()
        XCTAssertEqual(afterReplay, 4)
    }

    func testGlobalOptOutWhileResolverIsSuspendedPreventsScheduling() async throws {
        let harness = try await preparedHarness()
        defer { try? FileManager.default.removeItem(at: harness.root) }
        let pending = try await startReplyReconcile(harness)
        await harness.resolver.waitUntilRegistrationSuspends()
        await harness.coordinator.setAlertsOptedIn(false)
        await harness.resolver.resumeRegistration()
        _ = try await pending.value
        let scheduled = await harness.platform.scheduledCount()
        XCTAssertEqual(scheduled, 0)
    }

    func testReplyCategoryOptOutWhileResolverIsSuspendedPreventsScheduling() async throws {
        let harness = try await preparedHarness()
        defer { try? FileManager.default.removeItem(at: harness.root) }
        let pending = try await startReplyReconcile(harness)
        await harness.resolver.waitUntilRegistrationSuspends()
        await harness.coordinator.setReplyAlertsOptedIn(false)
        await harness.resolver.resumeRegistration()
        _ = try await pending.value
        let scheduled = await harness.platform.scheduledCount()
        XCTAssertEqual(scheduled, 0)
    }

    func testAuthorizationRevocationWhileResolverIsSuspendedPreventsScheduling() async throws {
        let harness = try await preparedHarness()
        defer { try? FileManager.default.removeItem(at: harness.root) }
        let pending = try await startReplyReconcile(harness)
        await harness.resolver.waitUntilRegistrationSuspends()
        await harness.platform.setAuthorization(.init(status: .denied, alertsEnabled: false, badgesEnabled: false))
        let refreshed = await harness.coordinator.refreshAuthorization(binding: harness.binding)
        XCTAssertTrue(refreshed)
        await harness.resolver.resumeRegistration()
        _ = try await pending.value
        let scheduled = await harness.platform.scheduledCount()
        XCTAssertEqual(scheduled, 0)
    }

    func testBindingChangeWhileResolverIsSuspendedPreventsScheduling() async throws {
        let harness = try await preparedHarness()
        defer { try? FileManager.default.removeItem(at: harness.root) }
        let pending = try await startReplyReconcile(harness)
        await harness.resolver.waitUntilRegistrationSuspends()
        let nextBinding = UUID()
        let switching = Task { try await harness.coordinator.activate(binding: nextBinding) }
        var observedSwitch = false
        for _ in 0..<100 {
            _ = await harness.coordinator.resolveTap(UUID())
            if await harness.resolver.lastResolvedBinding() == nextBinding {
                observedSwitch = true
                break
            }
            await Task.yield()
        }
        XCTAssertTrue(observedSwitch)
        await harness.resolver.resumeRegistration()
        do {
            _ = try await pending.value
            XCTFail("the old binding reconcile completed after the switch")
        } catch {
            XCTAssertEqual(error as? AttentionCoordinator.Error, .bindingChanged)
        }
        _ = try await switching.value
        let scheduled = await harness.platform.scheduledCount()
        XCTAssertEqual(scheduled, 0)
    }

    private typealias Harness = (root: URL, binding: UUID, coordinator: AttentionCoordinator,
                                 platform: RecordingPlatform, resolver: SuspendedResolver)

    private func preparedHarness() async throws -> Harness {
        let root = try directory()
        let binding = UUID()
        let platform = RecordingPlatform()
        let resolver = SuspendedResolver()
        let coordinator = AttentionCoordinator(
            binding: binding, indexStore: AttentionDeviceStore(directory: root),
            platform: platform, consent: MemoryConsentStore(), tapResolver: resolver
        )
        _ = try await coordinator.activate()
        _ = try await coordinator.reconcile(binding: binding,
            replies: [.init(route: "chat", guid: "baseline", historical: true)])
        await resolver.suspendNextRegistration()
        return (root, binding, coordinator, platform, resolver)
    }

    private func startReplyReconcile(_ harness: Harness) async throws -> Task<AttentionSummary, Error> {
        let reply = Attention.Reply(route: "chat", guid: "unread-during-registration")
        return Task {
            try await harness.coordinator.reconcile(
                binding: harness.binding,
                replies: [reply],
                candidates: [.init(id: UUID(), route: "chat", item: .reply(.init(
                    route: "chat", guid: "unread-during-registration"
                )))]
            )
        }
    }

    private func directory() throws -> URL {
        let value = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: value, withIntermediateDirectories: false)
        return value
    }
}

private final class MemoryConsentStore: AttentionConsentStoring, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [UUID: AttentionConsent] = [:]

    func load(binding: UUID) -> AttentionConsent {
        lock.lock()
        defer { lock.unlock() }
        return values[binding] ?? AttentionConsent(alertsOptedIn: true, replyAlertsOptedIn: true,
                                                   decisionAlertsOptedIn: true, permissionRequested: true)
    }

    func save(_ consent: AttentionConsent, binding: UUID) {
        lock.lock()
        defer { lock.unlock() }
        values[binding] = consent
    }
}

private actor RecordingPlatform: AttentionPlatformDriving {
    private var value = AttentionAuthorization(status: .authorized, alertsEnabled: true, badgesEnabled: true)
    private var alerts: [AttentionLocalAlert] = []

    func authorization() async -> AttentionAuthorization { value }
    func requestAuthorization() async -> AttentionAuthorization { value }
    func setBadge(_ count: Int) async {}
    func schedule(_ alert: AttentionLocalAlert) async { alerts.append(alert) }
    func setAuthorization(_ authorization: AttentionAuthorization) { value = authorization }
    func scheduledCount() -> Int { alerts.count }
}

private actor SuspendedResolver: AttentionTapResolving {
    private var pauseNext = false
    private var registrationContinuation: CheckedContinuation<Void, Never>?
    private var lastBinding: UUID?

    func suspendNextRegistration() { pauseNext = true }

    func waitUntilRegistrationSuspends() async {
        while registrationContinuation == nil { await Task.yield() }
    }

    func resumeRegistration() {
        let pending = registrationContinuation
        registrationContinuation = nil
        pending?.resume()
    }

    func register(_ opaqueID: UUID, destination: AttentionTapDestination, binding: UUID) async {
        lastBinding = binding
        if pauseNext {
            pauseNext = false
            await withCheckedContinuation { registrationContinuation = $0 }
        }
    }

    func resolve(_ opaqueID: UUID, binding: UUID) async -> AttentionTapDestination? {
        lastBinding = binding
        return nil
    }

    func lastResolvedBinding() -> UUID? { lastBinding }
}
