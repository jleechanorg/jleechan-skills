import Foundation
import XCTest
@testable import MaironCore

final class ShareInboxTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)
    private let origin = "https://relay.example.invalid"

    private func fixture(_ block: (URL, ShareInbox) throws -> Void) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        try block(root, ShareInbox(root: root.appendingPathComponent("inbox")))
    }

    private func manifest(id: UUID = UUID(), createdAt: Date? = nil, count: Int64? = nil) -> ShareInbox.Manifest {
        ShareInbox.Manifest(
            id: id, laneID: "lane-a", relayOrigin: origin, text: "synthetic note",
            createdAt: createdAt ?? now, attachment: count.map {
                .init(name: "synthetic.txt", kind: "file", contentType: "text/plain", byteCount: $0)
            }
        )
    }

    private func refuses<T>(_ reason: ShareInbox.Refusal, _ operation: @autoclosure () throws -> T,
                            file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertThrowsError(try operation(), file: file, line: line) {
            XCTAssertEqual($0 as? ShareInbox.Refusal, reason, file: file, line: line)
        }
    }

    func testManifestIsTheLastPublicationStep() throws {
        try fixture { _, inbox in
            let value = manifest(count: 3)
            let dir = inbox.root.appendingPathComponent(value.id.uuidString)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try Data([1, 2, 3]).write(to: dir.appendingPathComponent("payload"))
            let temporary = dir.appendingPathComponent("manifest.tmp")
            try JSONEncoder().encode(value).write(to: temporary)
            XCTAssertEqual(try inbox.pendingIDs(), [])
            refuses(.incomplete, try inbox.read(value.id, pairedOrigin: origin))

            try FileManager.default.moveItem(at: temporary, to: dir.appendingPathComponent("manifest.json"))
            XCTAssertEqual(try inbox.pendingIDs(), [value.id])
            XCTAssertEqual(try inbox.read(value.id, pairedOrigin: origin), value)
        }
    }

    func testStreamedStageBindsDestinationAndPreservesPayload() throws {
        try fixture { root, inbox in
            let bytes = Data(repeating: 0x42, count: 150_003)
            let source = root.appendingPathComponent("original")
            try bytes.write(to: source)
            let value = manifest(count: Int64(bytes.count))
            try inbox.stage(value, payload: .file(source, byteCount: Int64(bytes.count)))
            XCTAssertEqual(try inbox.read(value.id, pairedOrigin: origin), value)
            refuses(.destinationChanged, try inbox.read(value.id, pairedOrigin: "https://other.example.invalid"))
            refuses(.destinationChanged, try inbox.read(value.id, pairedOrigin: nil))
            let copied = inbox.root.appendingPathComponent(value.id.uuidString).appendingPathComponent("payload")
            XCTAssertEqual(try Data(contentsOf: copied), bytes)
        }
    }

    func testIncompleteAndCorruptItemsAreNotReady() throws {
        try fixture { _, inbox in
            let value = manifest(count: 1)
            try inbox.stage(value, payload: .bytes(Data([0x42])))
            let dir = inbox.root.appendingPathComponent(value.id.uuidString)
            try FileManager.default.removeItem(at: dir.appendingPathComponent("payload"))
            XCTAssertEqual(try inbox.pendingIDs(), [value.id])
            refuses(.invalidPayload, try inbox.read(value.id, pairedOrigin: origin))
            try Data("not json".utf8).write(to: dir.appendingPathComponent("manifest.json"))
            refuses(.invalidManifest, try inbox.read(value.id, pairedOrigin: origin))
        }
    }

    func testDuplicateUUIDCannotOverwriteAndImportMarkerSurvivesReopen() throws {
        try fixture { _, inbox in
            let value = manifest()
            try inbox.stage(value)
            let changed = ShareInbox.Manifest(id: value.id, laneID: "lane-b", relayOrigin: origin,
                                              text: "replacement", createdAt: now, attachment: nil)
            refuses(.duplicateID, try inbox.stage(changed))
            XCTAssertEqual(try inbox.read(value.id, pairedOrigin: origin), value)

            try inbox.finishImport(value.id)
            let reopened = ShareInbox(root: inbox.root)
            XCTAssertTrue(reopened.isImported(value.id))
            XCTAssertEqual(try reopened.pendingIDs(), [])
            refuses(.alreadyImported, try reopened.read(value.id, pairedOrigin: origin))
            refuses(.duplicateID, try reopened.stage(changed))
            // A marker can survive even if the process stops before deleting the item.
            let residual = inbox.root.appendingPathComponent(value.id.uuidString)
            try FileManager.default.createDirectory(at: residual, withIntermediateDirectories: false)
            try JSONEncoder().encode(value).write(to: residual.appendingPathComponent("manifest.json"))
            XCTAssertEqual(try reopened.pendingIDs(), [])
            try reopened.finishImport(value.id)
            XCTAssertFalse(FileManager.default.fileExists(atPath: residual.path))
        }
    }

    func testInvalidSizesLeaveNoVisibleOrPartialItem() throws {
        try fixture { root, inbox in
            let size = ShareItemClassifier.maximumBytes + 1
            let source = root.appendingPathComponent("oversize")
            try Data().write(to: source)
            let file = try FileHandle(forWritingTo: source)
            try file.truncate(atOffset: UInt64(size))
            try file.close()
            let value = manifest(count: 2)
            refuses(.invalidPayload, try inbox.stage(value, payload: .file(source, byteCount: 2)))
            refuses(.invalidPayload, try inbox.stage(value, payload: .bytes(Data([1]))))
            refuses(.invalidManifest, try inbox.stage(manifest(count: 0), payload: .bytes(Data())))
            XCTAssertEqual(try inbox.pendingIDs(), [])
            XCTAssertFalse(FileManager.default.fileExists(atPath: inbox.root.appendingPathComponent(value.id.uuidString).path))
        }
    }

    func testPruneExpiresOldSharesAndAbandonedPartialsOnly() throws {
        try fixture { _, inbox in
            let expired = manifest(createdAt: now.addingTimeInterval(-8 * 86_400))
            let fresh = manifest(createdAt: now.addingTimeInterval(-60))
            try inbox.stage(expired)
            try inbox.stage(fresh)
            let stale = inbox.root.appendingPathComponent(UUID().uuidString)
            let recent = inbox.root.appendingPathComponent(UUID().uuidString)
            for dir in [stale, recent] {
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
                try FileManager.default.setAttributes(
                    [.modificationDate: now.addingTimeInterval(dir == stale ? -3_601 : -30)],
                    ofItemAtPath: dir.path
                )
            }
            try inbox.prune(now: now)
            XCTAssertEqual(try inbox.pendingIDs(), [fresh.id])
            XCTAssertFalse(FileManager.default.fileExists(atPath: stale.path))
            XCTAssertTrue(FileManager.default.fileExists(atPath: recent.path))
        }
    }
}
