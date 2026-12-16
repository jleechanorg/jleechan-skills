import XCTest
@testable import MaironCore

final class VerifiedLaneSnapshotStoreTests: XCTestCase {
    func testOfflineReloadReusesSnapshotOnlyForSamePairing() throws {
        let suite = "VerifiedLaneSnapshotStoreTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = VerifiedLaneSnapshotStore(defaults: defaults)
        let origin = "https://relay.example"
        let firstPairing = "11111111-1111-4111-8111-111111111111"
        let secondPairing = "22222222-2222-4222-8222-222222222222"
        let oldLane = ChatLane(id: "mac", name: "Old account", kind: "assistant", online: true,
                               revision: "old-revision", accountName: "Old account label",
                               accountEmail: "old@example.invalid")

        store.save([oldLane], origin: origin, pairing: firstPairing)

        // Offline reload for the same verified pair may show its last snapshot.
        XCTAssertEqual(store.load(origin: origin, pairing: firstPairing), [oldLane])

        // Re-pairing at the same origin cannot read the previous account's IDs,
        // revisions, or display labels before the new live response arrives.
        XCTAssertNil(store.load(origin: origin, pairing: secondPairing))
        let newLane = ChatLane(id: "mac", name: "New account", kind: "assistant", online: true,
                               revision: "new-revision", accountName: "New account label",
                               accountEmail: "new@example.invalid")
        store.save([newLane], origin: origin, pairing: secondPairing)
        XCTAssertEqual(store.load(origin: origin, pairing: firstPairing), [oldLane])
        XCTAssertEqual(store.load(origin: origin, pairing: secondPairing), [newLane])
    }

    func testUnverifiedPairingDoesNotLoadOrWriteSnapshot() throws {
        let suite = "VerifiedLaneSnapshotStoreUnverifiedTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = VerifiedLaneSnapshotStore(defaults: defaults)

        XCTAssertNil(store.load(origin: "https://relay.example", pairing: ""))
        store.save([ChatLane(id: "mac", name: "Unverified", kind: "assistant", online: true)],
                   origin: "https://relay.example", pairing: "not-a-uuid")
        XCTAssertNil(store.load(origin: "https://relay.example", pairing: "not-a-uuid"))
    }
}
