import Foundation
import XCTest
@testable import MaironCore

final class ShareCombinationTests: XCTestCase {
    private typealias Classifier = ShareItemClassifier

    func testClassifiedImageAndLinkKeepTheirDestinationThroughInboxLifecycle() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }

        let start = Date(timeIntervalSince1970: 1_800_000_000)
        let origin = "https://relay.example.invalid"
        let link = try XCTUnwrap(URL(string: "https://story.example.invalid/scene"))
        let imageBytes = Data([0x89, 0x50, 0x4E, 0x47])
        let image = Classifier.Item.media(.image, name: "synthetic.png", contentType: "image/png",
                                          payload: .bytes(imageBytes))
        let snapshots = LaneSnapshotStore(root: root, clock: { start })
        let inbox = ShareInbox(root: root.appendingPathComponent("inbox"))
        try snapshots.writeOrigin(origin)
        try snapshots.writeLanes([ChatLane(id: "lane-a", name: "Original", kind: "https", online: true,
                                           attachments: true, multipleAttachments: false, attachmentKinds: ["image"])])
        let lane = try XCTUnwrap(try XCTUnwrap(snapshots.readLanes()).lanes.first)
        let pairedOrigin = try XCTUnwrap(snapshots.readOrigin())
        let original = try snapshotBytes(root)

        let refusedID = UUID()
        XCTAssertThrowsError(try stage([.url(link), image, image], id: refusedID, lane: lane,
                                       origin: pairedOrigin, date: start, inbox: inbox)) {
            XCTAssertEqual($0 as? Classifier.Refusal, .multipleAttachments)
        }
        XCTAssertEqual(try inbox.pendingIDs(), [])
        XCTAssertFalse(FileManager.default.fileExists(atPath: inbox.root.path))
        XCTAssertEqual(try snapshotBytes(root), original)

        let id = UUID()
        try stage([.url(link), image], id: id, lane: lane, origin: pairedOrigin, date: start, inbox: inbox)
        XCTAssertEqual(try snapshotBytes(root), original)
        XCTAssertEqual(try inbox.pendingIDs(), [id])
        let staged = try inbox.read(id, pairedOrigin: pairedOrigin)
        XCTAssertEqual(staged.id, id)
        XCTAssertEqual(staged.laneID, "lane-a")
        XCTAssertEqual(staged.relayOrigin, origin)
        XCTAssertEqual(staged.text, "Synthetic note\nhttps://story.example.invalid/scene")
        let attachment = try XCTUnwrap(staged.attachment)
        XCTAssertEqual(attachment.kind, "image")
        XCTAssertEqual(attachment.byteCount, Int64(imageBytes.count))
        let directory = inbox.root.appendingPathComponent(id.uuidString)
        XCTAssertEqual(Set(try FileManager.default.contentsOfDirectory(atPath: directory.path)),
                       Set(["manifest.json", "payload"]))
        XCTAssertEqual(try Data(contentsOf: directory.appendingPathComponent(attachment.file)), imageBytes)

        XCTAssertThrowsError(try stage([.url(link), image], id: id, lane: lane,
                                       origin: pairedOrigin, date: start, inbox: inbox)) {
            XCTAssertEqual($0 as? ShareInbox.Refusal, .duplicateID)
        }
        XCTAssertEqual(try snapshotBytes(root), original)

        let refresh = LaneSnapshotStore(root: root, clock: { start.addingTimeInterval(30) })
        try refresh.writeLanes([ChatLane(id: "lane-b", name: "Refreshed", kind: "https", online: true)])
        let refreshed = try snapshotBytes(root)
        XCTAssertNotEqual(refreshed.lanes, original.lanes)
        XCTAssertEqual(refreshed.origin, original.origin)
        XCTAssertEqual(refresh.readLanes()?.lanes.map(\.id), ["lane-b"])
        XCTAssertEqual(try inbox.read(id, pairedOrigin: pairedOrigin), staged)
        XCTAssertThrowsError(try inbox.read(id, pairedOrigin: "https://changed.example.invalid")) {
            XCTAssertEqual($0 as? ShareInbox.Refusal, .destinationChanged)
        }

        // This acknowledges a synthetic import; it does not exercise app queue persistence or sending.
        try inbox.finishImport(id)
        XCTAssertEqual(try snapshotBytes(root), refreshed)
        let reopened = ShareInbox(root: inbox.root)
        XCTAssertTrue(reopened.isImported(id))
        XCTAssertThrowsError(try stage([.url(link), image], id: id, lane: lane,
                                       origin: pairedOrigin, date: start, inbox: reopened)) {
            XCTAssertEqual($0 as? ShareInbox.Refusal, .duplicateID)
        }
        XCTAssertEqual(try snapshotBytes(root), refreshed)

        let partial = reopened.root.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: partial, withIntermediateDirectories: false)
        try FileManager.default.setAttributes([.modificationDate: start.addingTimeInterval(-3_601)],
                                              ofItemAtPath: partial.path)
        try reopened.prune(now: start)
        XCTAssertFalse(FileManager.default.fileExists(atPath: partial.path))
        XCTAssertEqual(try reopened.pendingIDs(), [])
        XCTAssertEqual(try snapshotBytes(root), refreshed)
    }

    private func stage(_ items: [Classifier.Item], id: UUID, lane: LaneSnapshotStore.Lane,
                       origin: String, date: Date, inbox: ShareInbox) throws {
        let allowedKinds = lane.attachmentKinds.map { Set($0.compactMap(Classifier.Kind.init(rawValue:))) }
        let classified = try Classifier.classify(items, note: "Synthetic note",
                                                  attachmentsAllowed: lane.attachments == true,
                                                  allowedKinds: allowedKinds)
        let attachment = classified.attachment.map { value in
            let count: Int64
            switch value.payload {
            case .bytes(let bytes): count = Int64(bytes.count)
            case .file(_, let byteCount): count = byteCount
            }
            return ShareInbox.Manifest.Attachment(name: value.name, kind: value.kind.rawValue,
                                                   contentType: value.contentType, byteCount: count)
        }
        let manifest = ShareInbox.Manifest(id: id, laneID: lane.id, relayOrigin: origin,
                                           text: classified.text, createdAt: date, attachment: attachment)
        try inbox.stage(manifest, payload: classified.attachment?.payload)
    }

    private struct SnapshotBytes: Equatable {
        let lanes: Data
        let origin: Data
    }

    private func snapshotBytes(_ root: URL) throws -> SnapshotBytes {
        SnapshotBytes(lanes: try Data(contentsOf: root.appendingPathComponent("lanes.json")),
                      origin: try Data(contentsOf: root.appendingPathComponent("origin.json")))
    }
}
