import Foundation
import XCTest
#if canImport(UserNotifications)
import UserNotifications
#endif
@testable import MaironCore

final class AttentionDeviceAdaptersTests: XCTestCase {
    func testPersistedBaselineAndAttemptSurviveReopenWithoutRealerting() async throws {
        let directory = try makeDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let binding = UUID()
        let store = AttentionDeviceStore(directory: directory)
        var index = try await store.activate(binding: binding)
        let first = try replies("old")
        let next = try replies("new")
        XCTAssertEqual(index.apply(replies: first).alerts, 0)
        XCTAssertEqual(index.apply(replies: next).alerts, 1)
        let attempt = UUID()
        XCTAssertTrue(try index.recordAlertAttempt(attempt))
        try await store.save(index)

        let reopened = AttentionDeviceStore(directory: directory)
        var recovered = try await reopened.activate(binding: binding)
        let replay = recovered.apply(replies: next)
        XCTAssertEqual(replay.unread, 1)
        XCTAssertEqual(replay.alerts, 0)
        XCTAssertFalse(try recovered.recordAlertAttempt(attempt))
    }

    func testNewBindingStartsQuietAndOldIndexCannotOverwriteOrRevokeIt() async throws {
        let directory = try makeDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = AttentionDeviceStore(directory: directory)
        let originalBinding = UUID()
        let nextBinding = UUID()
        var original = try await store.activate(binding: originalBinding)
        _ = original.apply(replies: try replies("first"))
        _ = original.apply(replies: try replies("second"))
        let attempt = UUID()
        XCTAssertTrue(try original.recordAlertAttempt(attempt))
        try await store.save(original)

        var next = try await store.activate(binding: nextBinding)
        let snapshot = next.apply(replies: try replies("second"))
        XCTAssertEqual(snapshot.unread, 0)
        XCTAssertEqual(snapshot.alerts, 0)
        XCTAssertTrue(try next.recordAlertAttempt(attempt))
        try await store.save(next)
        do {
            try await store.save(original)
            XCTFail("stale binding saved")
        } catch {
            XCTAssertEqual(error as? AttentionDeviceStore.Error, .inactiveBinding)
        }
        try await store.revoke(binding: originalBinding)
        let retained = try await store.activate(binding: nextBinding)
        XCTAssertEqual(retained.binding, nextBinding)
        var retry = retained
        XCTAssertFalse(try retry.recordAlertAttempt(attempt))
        try await store.revoke(binding: nextBinding)
        do {
            try await store.save(next)
            XCTFail("revoked binding saved")
        } catch {
            XCTAssertEqual(error as? AttentionDeviceStore.Error, .inactiveBinding)
        }
        let reopened = AttentionDeviceStore(directory: directory)
        var reset = try await reopened.activate(binding: nextBinding)
        XCTAssertTrue(try reset.recordAlertAttempt(attempt))
    }

    func testStaleCopyCannotEraseCommittedAttemptOrBaselineOnSameBinding() async throws {
        let directory = try makeDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = AttentionDeviceStore(directory: directory)
        let binding = UUID()
        let original = try await store.activate(binding: binding)
        var updated = original
        _ = updated.apply(replies: try replies("first"))
        _ = updated.apply(replies: try replies("second"))
        let attempt = UUID()
        XCTAssertTrue(try updated.recordAlertAttempt(attempt))
        let saved = try await store.save(updated)
        // The returned copy is the only one that can continue writing.
        try await store.save(saved)

        do {
            try await store.save(original)
            XCTFail("stale same-binding copy overwrote committed state")
        } catch {
            XCTAssertEqual(error as? AttentionDeviceStore.Error, .staleSnapshot)
        }

        let reopened = AttentionDeviceStore(directory: directory)
        var recovered = try await reopened.activate(binding: binding)
        let replay = recovered.apply(replies: try replies("second"))
        XCTAssertEqual(replay.unread, 1)
        XCTAssertEqual(replay.alerts, 0)
        XCTAssertFalse(try recovered.recordAlertAttempt(attempt))
    }

    func testReactivatingSameBindingRejectsCopyFromPriorActivation() async throws {
        let directory = try makeDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = AttentionDeviceStore(directory: directory)
        let binding = UUID()
        let original = try await store.activate(binding: binding)
        var current = try await store.activate(binding: binding)
        // Check activation before any later save has a chance to rotate the token.
        do {
            try await store.save(original)
            XCTFail("reactivating the same binding accepted the prior activation before a new save")
        } catch {
            XCTAssertEqual(error as? AttentionDeviceStore.Error, .staleSnapshot)
        }

        let attempt = UUID()
        XCTAssertTrue(try current.recordAlertAttempt(attempt))
        try await store.save(current)

        do {
            try await store.save(original)
            XCTFail("copy from previous activation overwrote current state")
        } catch {
            XCTAssertEqual(error as? AttentionDeviceStore.Error, .staleSnapshot)
        }
        var recovered = try await store.activate(binding: binding)
        XCTAssertFalse(try recovered.recordAlertAttempt(attempt))
    }

    func testMalformedOrOversizedIndexIsNotReplacedOrActivated() async throws {
        let directory = try makeDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let url = directory.appendingPathComponent("attention-index.json")
        let binding = UUID()
        let index = AttentionDeviceIndex(binding: binding)
        for (data, expected) in [(Data("bad".utf8), AttentionDeviceStore.Error.invalidIndex),
                                 (Data(repeating: 0, count: 262_145), .oversizedIndex)] {
            try data.write(to: url)
            let store = AttentionDeviceStore(directory: directory)
            do {
                _ = try await store.activate(binding: binding)
                XCTFail("unreadable index activated")
            } catch {
                XCTAssertEqual(error as? AttentionDeviceStore.Error, expected)
            }
            do {
                try await store.save(index)
                XCTFail("invalid index overwritten")
            } catch {
                XCTAssertEqual(error as? AttentionDeviceStore.Error, .inactiveBinding)
            }
            XCTAssertEqual(try Data(contentsOf: url), data)
        }
    }

    func testAuthorizationSnapshotSeparatesCapabilityAndOptIn() {
        let notAsked = AttentionAuthorization(status: .notDetermined, alertsEnabled: true, badgesEnabled: true)
        let denied = AttentionAuthorization(status: .denied, alertsEnabled: true, badgesEnabled: true)
        let provisional = AttentionAuthorization(status: .provisional, alertsEnabled: true, badgesEnabled: true)
        let granted = AttentionAuthorization(status: .authorized, alertsEnabled: true, badgesEnabled: false)
        for snapshot in [notAsked, denied, provisional] {
            XCTAssertFalse(snapshot.allowsAlert(optedIn: true))
            XCTAssertFalse(snapshot.allowsBadge(optedIn: true))
        }
        XCTAssertTrue(granted.allowsAlert(optedIn: true))
        XCTAssertFalse(granted.allowsAlert(optedIn: false))
        XCTAssertFalse(granted.allowsBadge(optedIn: true))
    }

    #if canImport(UserNotifications)
    func testSystemMappingUsesActualAlertAndBadgeSettings() {
        let snapshot = AttentionSystemAuthorizationReader.map(.authorized, alert: .disabled, badge: .enabled)
        XCTAssertFalse(snapshot.allowsAlert(optedIn: true))
        XCTAssertTrue(snapshot.allowsBadge(optedIn: true))
        let provisional = AttentionSystemAuthorizationReader.map(.provisional, alert: .enabled, badge: .enabled)
        XCTAssertEqual(provisional.status, .provisional)
        XCTAssertFalse(provisional.allowsAlert(optedIn: true))
    }
    #endif

    private func makeDirectory() throws -> URL {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        return directory
    }

    private func replies(_ identifier: String) throws -> [Attention.Reply] {
        let data = try JSONSerialization.data(withJSONObject: [["route": "fixture", "guid": identifier]])
        return try JSONDecoder().decode([Attention.Reply].self, from: data)
    }
}
