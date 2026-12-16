import Foundation
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

/// Standalone storage for a caller-owned scratch directory. No app state or delivery APIs.
public struct ScratchShareQueueStore: ShareQueueWriter {
    public enum Refusal: Error, Equatable {
        case invalidRoot, invalidPayload, corruptRecord, conflictingRecord
    }

    public struct Record: Codable, Equatable, Sendable {
        public enum Phase: String, Codable, Sendable {
            case queued, uncertain
        }

        public let manifest: ShareInbox.Manifest
        public let payload: Data?
        public let phase: Phase
    }

    private let root: URL
    private let publish: (URL, URL) throws -> Void
    private let sync: (Int32) throws -> Void
    private let files = FileManager.default

    public init(root: URL) {
        self.init(root: root) { try FileManager.default.linkItem(at: $0, to: $1) }
    }

    init(
        root: URL,
        sync: @escaping (Int32) throws -> Void = { fd in
            guard fsync(fd) == 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        },
        publish: @escaping (URL, URL) throws -> Void
    ) {
        self.root = root
        self.publish = publish
        self.sync = sync
    }

    /// Reads only. A missing record is nil; malformed or inaccessible state is an error.
    public func lookup(_ id: UUID) throws -> Record? {
        guard root.isFileURL,
              try files.attributesOfItem(atPath: root.path)[.type] as? FileAttributeType == .typeDirectory
        else { throw Refusal.invalidRoot }
        let file = recordURL(id)
        let attributes: [FileAttributeKey: Any]
        do {
            attributes = try files.attributesOfItem(atPath: file.path)
        } catch let error as NSError where error.domain == NSCocoaErrorDomain &&
            [CocoaError.Code.fileReadNoSuchFile.rawValue, CocoaError.Code.fileNoSuchFile.rawValue].contains(error.code) {
            return nil
        }
        guard attributes[.type] as? FileAttributeType == .typeRegular else { throw Refusal.corruptRecord }
        let data = try Data(contentsOf: file)
        guard let record = try? JSONDecoder().decode(Record.self, from: data),
              record.manifest.id == id, Self.valid(record.manifest, bytes: record.payload) else {
            throw Refusal.corruptRecord
        }
        return record
    }

    public func saveIfAbsent(_ manifest: ShareInbox.Manifest, payloadAt payloadURL: URL?) throws -> ShareQueueSaveResult {
        let existing = try lookup(manifest.id)
        let payload = try readPayload(payloadURL, for: manifest)
        guard Self.valid(manifest, bytes: payload) else { throw Refusal.invalidPayload }
        let destination = recordURL(manifest.id)
        if let existing {
            return try acceptExisting(existing, manifest: manifest, payload: payload, at: destination)
        }

        // Commit one envelope so acknowledgment never refers to bytes in the inbox.
        let envelope = try JSONEncoder().encode(Record(manifest: manifest, payload: payload, phase: .queued))
        let temporary = root.appendingPathComponent(".pending-" + UUID().uuidString)
        guard files.createFile(atPath: temporary.path, contents: nil, attributes: [.posixPermissions: 0o600])
        else { throw CocoaError(.fileWriteUnknown) }
        defer { try? files.removeItem(at: temporary) }
        let handle = try FileHandle(forWritingTo: temporary)
        defer { try? handle.close() }
        try handle.write(contentsOf: envelope)
        try handle.synchronize()
        try handle.close()

        do {
            // Same-directory hard link publishes complete bytes without overwriting a winner.
            try publish(temporary, destination)
        } catch {
            // Only a verified complete record can resolve a collision or uncertain publish.
            guard let winner = try lookup(manifest.id) else { throw error }
            return try acceptExisting(winner, manifest: manifest, payload: payload, at: destination)
        }
        try syncDirectory()
        return .saved
    }

    private func acceptExisting(_ existing: Record, manifest: ShareInbox.Manifest,
                                payload: Data?, at destination: URL) throws -> ShareQueueSaveResult {
        guard existing.manifest == manifest, existing.payload == payload else { throw Refusal.conflictingRecord }
        // The earlier attempt may have linked the record but failed to sync the directory.
        let handle = try FileHandle(forUpdating: destination)
        defer { try? handle.close() }
        try handle.synchronize()
        try syncDirectory()
        return .alreadySaved
    }

    private func recordURL(_ id: UUID) -> URL {
        root.appendingPathComponent(id.uuidString + ".json")
    }

    private static func valid(_ manifest: ShareInbox.Manifest, bytes: Data?) -> Bool {
        guard !manifest.laneID.isEmpty, !manifest.relayOrigin.isEmpty else { return false }
        guard let attachment = manifest.attachment else {
            return bytes == nil && !manifest.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
        guard let bytes else { return false }
        return attachment.file == "payload" && !attachment.name.isEmpty
            && ShareItemClassifier.Kind(rawValue: attachment.kind) != nil
            && attachment.byteCount > 0 && attachment.byteCount <= ShareItemClassifier.maximumBytes
            && Int64(bytes.count) == attachment.byteCount
    }

    private func readPayload(_ url: URL?, for manifest: ShareInbox.Manifest) throws -> Data? {
        guard let attachment = manifest.attachment else {
            guard url == nil else { throw Refusal.invalidPayload }
            return nil
        }
        guard let url, url.isFileURL, attachment.byteCount > 0,
              attachment.byteCount <= ShareItemClassifier.maximumBytes else { throw Refusal.invalidPayload }
        let attributes = try files.attributesOfItem(atPath: url.path)
        guard attributes[.type] as? FileAttributeType == .typeRegular,
              (attributes[.size] as? NSNumber)?.int64Value == attachment.byteCount else {
            throw Refusal.invalidPayload
        }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var bytes = Data()
        while let chunk = try handle.read(upToCount: 64 * 1024), !chunk.isEmpty {
            guard Int64(bytes.count) + Int64(chunk.count) <= attachment.byteCount else {
                throw Refusal.invalidPayload
            }
            bytes.append(chunk)
        }
        guard Int64(bytes.count) == attachment.byteCount else { throw Refusal.invalidPayload }
        return bytes
    }

    private func syncDirectory() throws {
        let fd = open(root.path, O_RDONLY | O_DIRECTORY)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        defer { _ = close(fd) }
        try sync(fd)
    }
}
