import Foundation

/// Filesystem handoff only. The caller supplies the inbox directory and owns delivery.
public struct ShareInbox {
    public struct Manifest: Codable, Equatable, Sendable {
        public struct Attachment: Codable, Equatable, Sendable {
            public let name: String
            public let kind: String
            public let contentType: String?
            public let byteCount: Int64
            public let file: String

            public init(name: String, kind: String, contentType: String?, byteCount: Int64) {
                self.name = name
                self.kind = kind
                self.contentType = contentType
                self.byteCount = byteCount
                self.file = "payload"
            }
        }

        public let id: UUID
        public let laneID: String
        public let relayOrigin: String
        public let text: String
        public let createdAt: Date
        public let attachment: Attachment?

        public init(id: UUID, laneID: String, relayOrigin: String, text: String,
                    createdAt: Date, attachment: Attachment?) {
            self.id = id
            self.laneID = laneID
            self.relayOrigin = relayOrigin
            self.text = text
            self.createdAt = createdAt
            self.attachment = attachment
        }
    }

    public enum Refusal: Error, Equatable {
        case incomplete, invalidManifest, invalidPayload, destinationChanged, duplicateID, alreadyImported
    }

    public let root: URL
    private let files = FileManager.default

    public init(root: URL) {
        self.root = root
    }

    private var markers: URL { root.appendingPathComponent(".imported", isDirectory: true) }
    private func item(_ id: UUID) -> URL { root.appendingPathComponent(id.uuidString, isDirectory: true) }
    private func manifestURL(_ id: UUID) -> URL { item(id).appendingPathComponent("manifest.json") }
    private func marker(_ id: UUID) -> URL { markers.appendingPathComponent(id.uuidString) }

    public func stage(_ manifest: Manifest, payload: ShareItemClassifier.Payload? = nil) throws {
        try validate(manifest)
        let dir = item(manifest.id)
        try files.createDirectory(at: root, withIntermediateDirectories: true)
        try excludeFromBackup(root)
        guard !isImported(manifest.id) else { throw Refusal.duplicateID }
        do {
            // Exclusive across producer processes: a UUID never overwrites another staged item.
            try files.createDirectory(at: dir, withIntermediateDirectories: false)
        } catch let error as NSError where error.domain == NSCocoaErrorDomain &&
            error.code == CocoaError.Code.fileWriteFileExists.rawValue {
            throw Refusal.duplicateID
        }
        do {
            // A marker may have appeared while the prior copy of this UUID was being removed.
            guard !isImported(manifest.id) else { throw Refusal.duplicateID }
            switch (manifest.attachment, payload) {
            case (nil, nil): break
            case let (attachment?, payload?):
                try writePayload(payload, to: dir.appendingPathComponent("payload"), expected: attachment.byteCount)
            default: throw Refusal.invalidPayload
            }
            // Publish only after the payload has been closed. The atomic rename is the commit point.
            try JSONEncoder().encode(manifest).write(to: manifestURL(manifest.id), options: protectedAtomic)
        } catch {
            try? files.removeItem(at: dir)
            throw error
        }
    }

    /// Includes corrupt published items so a caller can show a failure and offer dismissal.
    public func pendingIDs() throws -> [UUID] {
        try directories().filter {
            !isImported($0) && exists(manifestURL($0))
        }.sorted { $0.uuidString < $1.uuidString }
    }

    public func read(_ id: UUID, pairedOrigin: String?) throws -> Manifest {
        guard !isImported(id) else { throw Refusal.alreadyImported }
        let manifest = try load(id)
        guard let pairedOrigin, manifest.relayOrigin == pairedOrigin else {
            throw Refusal.destinationChanged
        }
        if let attachment = manifest.attachment,
           (try? regularSize(item(id).appendingPathComponent(attachment.file))) != attachment.byteCount {
            throw Refusal.invalidPayload
        }
        return manifest
    }

    public func isImported(_ id: UUID) -> Bool { exists(marker(id)) }

    /// The single importer calls this only after durably saving the bound message with this UUID.
    /// The message store must also deduplicate the UUID across a crash before this acknowledgment.
    public func finishImport(_ id: UUID) throws {
        if !isImported(id) {
            guard exists(manifestURL(id)) else { throw Refusal.incomplete }
            try files.createDirectory(at: markers, withIntermediateDirectories: true)
            try Data([1]).write(to: marker(id), options: protectedAtomic)
        }
        try discard(id)
    }

    public func discard(_ id: UUID) throws {
        let dir = item(id)
        if exists(dir) { try files.removeItem(at: dir) }
    }

    public func prune(now: Date = Date()) throws {
        for id in try directories() {
            if isImported(id) {
                try discard(id)
                continue
            }
            let published = exists(manifestURL(id))
            let limit: TimeInterval = published ? 7 * 86_400 : 3_600
            let modified = try files.attributesOfItem(atPath: item(id).path)[.modificationDate] as? Date
            let createdAt = (published ? (try? load(id).createdAt) : nil) ?? modified
            if let createdAt, now.timeIntervalSince(createdAt) > limit { try discard(id) }
        }
    }

    private func exists(_ url: URL) -> Bool { files.fileExists(atPath: url.path) }

    private func directories() throws -> [UUID] {
        guard exists(root) else { return [] }
        return try files.contentsOfDirectory(at: root, includingPropertiesForKeys: nil).compactMap { url in
            guard let id = UUID(uuidString: url.lastPathComponent),
                  url.lastPathComponent == id.uuidString,
                  try files.attributesOfItem(atPath: url.path)[.type] as? FileAttributeType == .typeDirectory
            else { return nil }
            return id
        }
    }

    private func load(_ id: UUID) throws -> Manifest {
        let url = manifestURL(id)
        guard exists(url) else { throw Refusal.incomplete }
        do {
            _ = try regularSize(url)
            let value = try JSONDecoder().decode(Manifest.self, from: Data(contentsOf: url))
            guard value.id == id else { throw Refusal.invalidManifest }
            try validate(value)
            return value
        } catch {
            throw Refusal.invalidManifest
        }
    }

    private func validate(_ manifest: Manifest) throws {
        guard !manifest.laneID.isEmpty, !manifest.relayOrigin.isEmpty,
              manifest.attachment != nil || !manifest.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        else { throw Refusal.invalidManifest }
        if let attachment = manifest.attachment {
            guard attachment.file == "payload", !attachment.name.isEmpty,
                  ShareItemClassifier.Kind(rawValue: attachment.kind) != nil,
                  attachment.byteCount > 0, attachment.byteCount <= ShareItemClassifier.maximumBytes
            else { throw Refusal.invalidManifest }
        }
    }

    private func regularSize(_ url: URL) throws -> Int64 {
        let attrs = try files.attributesOfItem(atPath: url.path)
        guard attrs[.type] as? FileAttributeType == .typeRegular,
              let size = attrs[.size] as? NSNumber else { throw Refusal.invalidPayload }
        return size.int64Value
    }

    private func writePayload(_ payload: ShareItemClassifier.Payload, to destination: URL, expected: Int64) throws {
        switch payload {
        case .bytes(let data):
            guard data.count == Int(expected) else { throw Refusal.invalidPayload }
            try data.write(to: destination, options: protectedAtomic)
        case .file(let source, let count):
            guard source.isFileURL, count == expected, try regularSize(source) == expected else {
                throw Refusal.invalidPayload
            }
            var attributes: [FileAttributeKey: Any] = [.posixPermissions: 0o600]
            #if os(iOS)
            attributes[.protectionKey] = FileProtectionType.complete
            #endif
            guard files.createFile(atPath: destination.path, contents: nil, attributes: attributes) else {
                throw Refusal.invalidPayload
            }
            let input = try FileHandle(forReadingFrom: source)
            defer { try? input.close() }
            let output = try FileHandle(forWritingTo: destination)
            defer { try? output.close() }
            var written: Int64 = 0
            while let chunk = try input.read(upToCount: 64 * 1024), !chunk.isEmpty {
                written += Int64(chunk.count)
                guard written <= expected, written <= ShareItemClassifier.maximumBytes else {
                    throw Refusal.invalidPayload
                }
                try output.write(contentsOf: chunk)
            }
            guard written == expected else { throw Refusal.invalidPayload }
            try output.close()
        }
    }

    private var protectedAtomic: Data.WritingOptions {
        #if os(iOS)
        [.atomic, .completeFileProtection]
        #else
        .atomic
        #endif
    }

    private func excludeFromBackup(_ root: URL) throws {
        #if os(iOS)
        var url = root
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try url.setResourceValues(values)
        #endif
    }
}
