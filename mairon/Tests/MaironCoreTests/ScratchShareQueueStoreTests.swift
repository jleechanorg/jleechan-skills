import Foundation
import XCTest
@testable import MaironCore

final class ScratchShareQueueStoreTests: XCTestCase {
    private let bytes = Data([0x00, 0x42, 0xFF])
    private let origin = "https://relay.example.invalid"

    private func fixture(_ test: (URL, ShareInbox, ShareInbox.Manifest, URL) throws -> Void) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        let queue = root.appendingPathComponent("queue")
        try FileManager.default.createDirectory(at: queue, withIntermediateDirectories: false)
        let inbox = ShareInbox(root: root.appendingPathComponent("inbox"))
        let manifest = ShareInbox.Manifest(
            id: UUID(), laneID: "original", relayOrigin: origin, text: "Synthetic",
            createdAt: Date(timeIntervalSince1970: 1_800_000_000),
            attachment: .init(name: "fixture.bin", kind: "file", contentType: "application/octet-stream",
                              byteCount: Int64(bytes.count))
        )
        try inbox.stage(manifest, payload: .bytes(bytes))
        let payload = inbox.root.appendingPathComponent(manifest.id.uuidString).appendingPathComponent("payload")
        try test(queue, inbox, manifest, payload)
    }

    func testLookupDoesNotWriteAndImportOwnsBytesAfterReopen() throws {
        try fixture { root, inbox, manifest, stagedPayload in
            let writer = ScratchShareQueueStore(root: root)
            let missingRoot = root.appendingPathComponent("not-created")
            XCTAssertThrowsError(try ScratchShareQueueStore(root: missingRoot).lookup(manifest.id))
            XCTAssertFalse(FileManager.default.fileExists(atPath: missingRoot.path))
            XCTAssertNil(try writer.lookup(manifest.id))
            XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])
            let importer = ShareQueueImport(inbox: inbox, queue: writer)
            XCTAssertEqual(try importer.run(manifest.id, pairedOrigin: origin), .saved)
            XCTAssertFalse(FileManager.default.fileExists(atPath: stagedPayload.path))
            XCTAssertTrue(inbox.isImported(manifest.id))

            let url = root.appendingPathComponent(manifest.id.uuidString + ".json")
            let before = try Data(contentsOf: url)
            let modified = Date(timeIntervalSince1970: 1_700_000_000)
            try FileManager.default.setAttributes([.modificationDate: modified], ofItemAtPath: url.path)
            let reopened = ScratchShareQueueStore(root: root)
            let record = try XCTUnwrap(reopened.lookup(manifest.id))
            XCTAssertEqual(record.manifest, manifest)
            XCTAssertEqual(record.payload, bytes)
            XCTAssertEqual(record.phase, .queued)
            XCTAssertEqual(try Data(contentsOf: url), before)
            XCTAssertEqual(try FileManager.default.attributesOfItem(atPath: url.path)[.modificationDate] as? Date, modified)
            XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [url.lastPathComponent])
        }
    }

    func testDuplicatePreservesUncertainRecordVerbatim() throws {
        try fixture { root, inbox, manifest, _ in
            let url = root.appendingPathComponent(manifest.id.uuidString + ".json")
            let record = ScratchShareQueueStore.Record(manifest: manifest, payload: bytes, phase: .uncertain)
            let before = try JSONEncoder().encode(record)
            try before.write(to: url)
            let writer = ScratchShareQueueStore(root: root)
            let importer = ShareQueueImport(inbox: inbox, queue: writer)
            XCTAssertEqual(try importer.run(manifest.id, pairedOrigin: origin), .alreadySaved)
            XCTAssertEqual(try writer.lookup(manifest.id), record)
            XCTAssertEqual(try Data(contentsOf: url), before)
            XCTAssertTrue(inbox.isImported(manifest.id))
            XCTAssertEqual(try inbox.pendingIDs(), [])
        }
    }

    func testConflictsAndCorruptRecordsLeaveInboxAndQueueUntouched() throws {
        try fixture { root, inbox, manifest, _ in
            let url = root.appendingPathComponent(manifest.id.uuidString + ".json")
            let wrong = ShareInbox.Manifest(id: manifest.id, laneID: "other-lane", relayOrigin: origin,
                                            text: manifest.text, createdAt: manifest.createdAt,
                                            attachment: manifest.attachment)
            let encoder = JSONEncoder()
            let otherLane = try encoder.encode(ScratchShareQueueStore.Record(manifest: wrong, payload: bytes, phase: .queued))
            let otherBytes = try encoder.encode(ScratchShareQueueStore.Record(manifest: manifest, payload: Data([1, 2, 3]), phase: .queued))
            let importer = ShareQueueImport(inbox: inbox, queue: ScratchShareQueueStore(root: root))
            for (contents, expected) in [
                (otherLane, ScratchShareQueueStore.Refusal.conflictingRecord),
                (otherBytes, .conflictingRecord),
                (Data("{partial".utf8), .corruptRecord),
            ] {
                try contents.write(to: url, options: .atomic)
                XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                    XCTAssertEqual($0 as? ScratchShareQueueStore.Refusal, expected)
                }
                XCTAssertEqual(try Data(contentsOf: url), contents)
                XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
                XCTAssertFalse(inbox.isImported(manifest.id))
            }
        }
    }

    func testPublishedRecordWaitsForDirectorySyncBeforeAcknowledgment() throws {
        try fixture { root, inbox, manifest, stagedPayload in
            var syncCalls = 0
            let visible = root.appendingPathComponent(manifest.id.uuidString + ".json")
            let failing = ScratchShareQueueStore(root: root, sync: { _ in
                syncCalls += 1
                XCTAssertTrue(FileManager.default.fileExists(atPath: visible.path))
                throw POSIXError(.EIO)
            }, publish: { try FileManager.default.linkItem(at: $0, to: $1) })

            let expected = ScratchShareQueueStore.Record(manifest: manifest, payload: bytes, phase: .queued)
            let importer = ShareQueueImport(inbox: inbox, queue: failing)
            for attempt in 1...2 {
                XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                    XCTAssertEqual(($0 as? POSIXError)?.code, .EIO)
                }
                XCTAssertEqual(syncCalls, attempt)
                XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
                XCTAssertFalse(inbox.isImported(manifest.id))
                XCTAssertEqual(try Data(contentsOf: stagedPayload), bytes)
                XCTAssertEqual(try failing.lookup(manifest.id), expected)
                XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [visible.lastPathComponent])
            }

            let publishedBytes = try Data(contentsOf: visible)
            let reopenedInbox = ShareInbox(root: inbox.root)
            let reopenedStore = ScratchShareQueueStore(root: root)
            let retry = ShareQueueImport(inbox: reopenedInbox, queue: reopenedStore)
            XCTAssertEqual(try retry.run(manifest.id, pairedOrigin: origin), .alreadySaved)
            XCTAssertTrue(reopenedInbox.isImported(manifest.id))
            XCTAssertEqual(try reopenedInbox.pendingIDs(), [])
            XCTAssertFalse(FileManager.default.fileExists(atPath: stagedPayload.path))
            XCTAssertEqual(try reopenedStore.lookup(manifest.id), expected)
            XCTAssertEqual(try Data(contentsOf: visible), publishedBytes)
            XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [visible.lastPathComponent])
        }
    }

    func testCollisionBetweenLookupAndLinkConfirmsOnlyExactWinner() throws {
        enum Variant: CaseIterable { case matching, differentLane, differentBytes }

        for variant in Variant.allCases {
            try fixture { root, inbox, manifest, payload in
                let secondStore = ScratchShareQueueStore(root: root)
                let winnerManifest = variant == .differentLane
                    ? ShareInbox.Manifest(id: manifest.id, laneID: "other-lane", relayOrigin: origin,
                                          text: manifest.text, createdAt: manifest.createdAt,
                                          attachment: manifest.attachment)
                    : manifest
                let winnerPayload: URL
                let winnerBytes: Data
                if variant == .differentBytes {
                    winnerPayload = root.deletingLastPathComponent().appendingPathComponent("winner-payload")
                    winnerBytes = Data([1, 2, 3])
                    try winnerBytes.write(to: winnerPayload)
                } else {
                    winnerPayload = payload
                    winnerBytes = bytes
                }

                let destination = root.appendingPathComponent(manifest.id.uuidString + ".json")
                var winnerEnvelope: Data?
                var losingLinks = 0
                let firstStore = ScratchShareQueueStore(root: root, publish: { temporary, target in
                    XCTAssertEqual(target, destination)
                    XCTAssertNil(try secondStore.lookup(manifest.id))
                    XCTAssertFalse(inbox.isImported(manifest.id))
                    XCTAssertEqual(try secondStore.saveIfAbsent(winnerManifest, payloadAt: winnerPayload), .saved)
                    winnerEnvelope = try Data(contentsOf: target)
                    XCTAssertFalse(inbox.isImported(manifest.id))
                    XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])

                    do {
                        try FileManager.default.linkItem(at: temporary, to: target)
                        XCTFail("Losing link unexpectedly overwrote the winner")
                    } catch let error as NSError {
                        let fileExists = error.domain == NSCocoaErrorDomain
                            && error.code == CocoaError.Code.fileWriteFileExists.rawValue
                        let existsPOSIX = error.domain == NSPOSIXErrorDomain
                            && error.code == Int(POSIXErrorCode.EEXIST.rawValue)
                        XCTAssertTrue(fileExists || existsPOSIX)
                        losingLinks += 1
                        throw error
                    }
                })
                let importer = ShareQueueImport(inbox: inbox, queue: firstStore)
                if variant == .matching {
                    XCTAssertEqual(try importer.run(manifest.id, pairedOrigin: origin), .alreadySaved)
                    XCTAssertTrue(inbox.isImported(manifest.id))
                    XCTAssertEqual(try inbox.pendingIDs(), [])
                } else {
                    XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                        XCTAssertEqual($0 as? ScratchShareQueueStore.Refusal, .conflictingRecord)
                    }
                    XCTAssertFalse(inbox.isImported(manifest.id))
                    XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
                    XCTAssertEqual(try Data(contentsOf: payload), bytes)
                }
                XCTAssertEqual(losingLinks, 1)
                XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [destination.lastPathComponent])
                XCTAssertEqual(try Data(contentsOf: destination), try XCTUnwrap(winnerEnvelope))
                let winner = try XCTUnwrap(secondStore.lookup(manifest.id))
                XCTAssertEqual(winner.manifest, winnerManifest)
                XCTAssertEqual(winner.payload, winnerBytes)
                XCTAssertEqual(winner.phase, .queued)
            }
        }
    }

    func testPublishFailureLeavesPendingAndNoQueueRecord() throws {
        try fixture { root, inbox, manifest, _ in
            let writer = ScratchShareQueueStore(root: root) { _, _ in throw CocoaError(.fileWriteNoPermission) }
            let importer = ShareQueueImport(inbox: inbox, queue: writer)
            XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                XCTAssertEqual(($0 as? CocoaError)?.code, .fileWriteNoPermission)
            }
            XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
            XCTAssertFalse(inbox.isImported(manifest.id))
            XCTAssertNil(try writer.lookup(manifest.id))
            XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])
            XCTAssertEqual(try inbox.read(manifest.id, pairedOrigin: origin), manifest)
        }
    }
}
