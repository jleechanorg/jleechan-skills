import Foundation

/// Local cache only. No network, account credentials, or inbox state.
public struct LaneSnapshotStore {
    public struct Lane: Codable, Equatable, Sendable {
        public let id: String
        public let name: String
        public let kind: String
        public let attachments: Bool?
        public let attachmentKinds: [String]?
        public let multipleAttachments: Bool?

        public init(_ lane: ChatLane) {
            id = lane.id
            name = lane.name
            kind = lane.kind
            attachments = lane.attachments
            attachmentKinds = lane.attachmentKinds
            multipleAttachments = lane.multipleAttachments
        }

        private enum CodingKeys: String, CodingKey {
            case id, name, kind, attachments
            case attachmentKinds = "attachment_kinds"
            case multipleAttachments = "multiple_attachments"
        }
    }

    public struct Snapshot: Codable, Equatable, Sendable {
        public let updatedAt: Date
        public let lanes: [Lane]
    }

    private struct OriginRecord: Codable {
        let origin: String
    }

    public enum Refusal: Error, Equatable {
        case invalidOrigin
    }

    private let root: URL
    private let clock: () -> Date

    public init(root: URL, clock: @escaping () -> Date = Date.init) {
        self.root = root
        self.clock = clock
    }

    public func writeLanes(_ lanes: [ChatLane]) throws {
        try write(Snapshot(updatedAt: clock(), lanes: lanes.map(Lane.init)), to: "lanes.json")
    }

    public func readLanes() -> Snapshot? {
        read(Snapshot.self, from: "lanes.json")
    }

    public func age(of snapshot: Snapshot) -> TimeInterval {
        max(0, clock().timeIntervalSince(snapshot.updatedAt))
    }

    public func isStale(_ snapshot: Snapshot) -> Bool {
        age(of: snapshot) > 60
    }

    public func writeOrigin(_ origin: String) throws {
        guard Self.isOrigin(origin) else { throw Refusal.invalidOrigin }
        try write(OriginRecord(origin: origin), to: "origin.json")
    }

    public func readOrigin() -> String? {
        guard let value = read(OriginRecord.self, from: "origin.json"),
              Self.isOrigin(value.origin) else { return nil }
        return value.origin
    }

    private static func isOrigin(_ value: String) -> Bool {
        guard let parts = URLComponents(string: value),
              let scheme = parts.scheme?.lowercased(), scheme == "https" || scheme == "http",
              let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil
        else { return false }
        return parts.path.isEmpty || parts.path == "/"
    }

    private func write<Value: Encodable>(_ value: Value, to file: String) throws {
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(value)
        #if os(iOS)
        try data.write(to: root.appendingPathComponent(file), options: [.atomic, .completeFileProtection])
        #else
        try data.write(to: root.appendingPathComponent(file), options: .atomic)
        #endif
    }

    private func read<Value: Decodable>(_ type: Value.Type, from file: String) -> Value? {
        guard let data = try? Data(contentsOf: root.appendingPathComponent(file)) else { return nil }
        return try? JSONDecoder().decode(type, from: data)
    }
}
