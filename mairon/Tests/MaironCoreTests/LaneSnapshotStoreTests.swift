import Foundation
import XCTest
@testable import MaironCore

final class LaneSnapshotStoreTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)
    private let origin = "https://relay.example.invalid"

    private func fixture(_ test: (URL) throws -> Void) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        try test(root)
    }

    private func lane(_ id: String = "lane-a", name: String = "Synthetic") -> ChatLane {
        ChatLane(id: id, name: name, kind: "https", online: true, attachments: true,
                 multipleAttachments: false, maxAttachments: 1, revision: "synthetic-revision",
                 attachmentKinds: ["image", "file"], threadedReplies: true,
                 accountName: "Synthetic account", accountEmail: "synthetic@example.invalid")
    }

    func testRoundTripPrivacyAndInjectedAgeBoundary() throws {
        try fixture { root in
            let initial = now
            var clock = initial
            let store = LaneSnapshotStore(root: root, clock: { clock })
            let value = lane()
            XCTAssertNil(store.readLanes())
            XCTAssertNil(store.readOrigin())
            try store.writeLanes([value])
            try store.writeOrigin(origin)

            let reopened = LaneSnapshotStore(root: root, clock: { clock })
            let snapshot = try XCTUnwrap(reopened.readLanes())
            XCTAssertEqual(snapshot.lanes, [LaneSnapshotStore.Lane(value)])
            XCTAssertEqual(snapshot.updatedAt, initial)
            XCTAssertEqual(reopened.readOrigin(), origin)
            XCTAssertEqual(reopened.age(of: snapshot), 0)
            clock = initial.addingTimeInterval(60)
            XCTAssertEqual(reopened.age(of: snapshot), 60)
            XCTAssertFalse(reopened.isStale(snapshot))
            clock = initial.addingTimeInterval(61)
            XCTAssertTrue(reopened.isStale(snapshot))

            let encoded = try XCTUnwrap(JSONSerialization.jsonObject(with: bytes(root, "lanes.json")) as? [String: Any])
            XCTAssertEqual(Set(encoded.keys), Set(["updatedAt", "lanes"]))
            let lanes = try XCTUnwrap(encoded["lanes"] as? [[String: Any]])
            let keys = try XCTUnwrap(lanes.first).keys
            XCTAssertEqual(Set(keys), Set(["id", "name", "kind", "attachments", "attachment_kinds", "multiple_attachments"]))
            let originRecord = try XCTUnwrap(JSONSerialization.jsonObject(with: bytes(root, "origin.json")) as? [String: String])
            XCTAssertEqual(originRecord, ["origin": origin])
        }
    }

    func testCorruptFilesReturnNilAndIndependentWritesRecover() throws {
        try fixture { root in
            let store = LaneSnapshotStore(root: root)
            try Data("{broken".utf8).write(to: root.appendingPathComponent("lanes.json"))
            try Data("{broken".utf8).write(to: root.appendingPathComponent("origin.json"))
            XCTAssertNil(store.readLanes())
            XCTAssertNil(store.readOrigin())
            try store.writeLanes([])
            XCTAssertEqual(store.readLanes()?.lanes, [])
            XCTAssertNil(store.readOrigin())
            try store.writeOrigin(origin)
            XCTAssertEqual(store.readOrigin(), origin)
        }
    }

    func testOriginWriterRefusesCredentialsQueryAndPathWithoutReplacingOrigin() throws {
        try fixture { root in
            let store = LaneSnapshotStore(root: root)
            try store.writeOrigin(origin)
            for invalid in [
                "https://synthetic:fake@relay.example.invalid",
                origin + "?token=synthetic",
                origin + "/v1/chat",
                origin + "#synthetic",
            ] {
                XCTAssertThrowsError(try store.writeOrigin(invalid))
                XCTAssertEqual(store.readOrigin(), origin)
            }
        }
    }

    func testLastLaneWriterWinsAndInboxTransitionsDoNotRewriteSnapshot() throws {
        try fixture { root in
            let initial = now
            let refreshed = now.addingTimeInterval(20)
            let firstWriter = LaneSnapshotStore(root: root, clock: { initial })
            let secondWriter = LaneSnapshotStore(root: root, clock: { refreshed })
            let inbox = ShareInbox(root: root.appendingPathComponent("inbox"))
            try firstWriter.writeOrigin(origin)
            try firstWriter.writeLanes([lane(name: "Old label")])
            let oldSnapshot = try bytes(root, "lanes.json")
            let oldOrigin = try bytes(root, "origin.json")
            let item = ShareInbox.Manifest(id: UUID(), laneID: "lane-a", relayOrigin: origin,
                                           text: "synthetic", createdAt: initial, attachment: nil)
            try inbox.stage(item)
            XCTAssertEqual(try bytes(root, "lanes.json"), oldSnapshot)

            let updatedLane = lane("lane-b", name: "Refreshed lane")
            try secondWriter.writeLanes([updatedLane])
            let currentSnapshot = try bytes(root, "lanes.json")
            XCTAssertNotEqual(currentSnapshot, oldSnapshot)
            XCTAssertEqual(firstWriter.readLanes()?.lanes, [LaneSnapshotStore.Lane(updatedLane)])
            XCTAssertEqual(firstWriter.readLanes()?.updatedAt, refreshed)

            XCTAssertThrowsError(try inbox.stage(item)) { XCTAssertEqual($0 as? ShareInbox.Refusal, .duplicateID) }
            XCTAssertEqual(try bytes(root, "lanes.json"), currentSnapshot)
            XCTAssertEqual(try inbox.read(item.id, pairedOrigin: origin).laneID, "lane-a")
            // Acknowledge the synthetic import, then prune a separate expired item.
            try inbox.finishImport(item.id)
            XCTAssertEqual(try bytes(root, "lanes.json"), currentSnapshot)
            XCTAssertThrowsError(try inbox.stage(item)) { XCTAssertEqual($0 as? ShareInbox.Refusal, .duplicateID) }
            let expired = ShareInbox.Manifest(id: UUID(), laneID: "lane-b", relayOrigin: origin,
                                              text: "synthetic", createdAt: initial.addingTimeInterval(-8 * 86_400),
                                              attachment: nil)
            try inbox.stage(expired)
            try inbox.prune(now: refreshed)
            XCTAssertEqual(try inbox.pendingIDs(), [])
            XCTAssertEqual(try bytes(root, "lanes.json"), currentSnapshot)
            XCTAssertEqual(try bytes(root, "origin.json"), oldOrigin)
        }
    }

    private func bytes(_ root: URL, _ file: String) throws -> Data {
        try Data(contentsOf: root.appendingPathComponent(file))
    }
}
