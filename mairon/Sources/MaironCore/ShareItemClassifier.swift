import Foundation

/// Classifies values already extracted by a platform adapter. The adapter resolves
/// type conformance first; this layer never opens a URL, reads a file, or sends.
public enum ShareItemClassifier {
    public static let maximumBytes: Int64 = 32 * 1024 * 1024

    public enum Kind: String, Hashable, Sendable {
        case image, video, file
    }

    public enum MediaType: Sendable {
        case image, movie, video, file, data

        fileprivate var kind: Kind {
            switch self {
            case .image: return .image
            case .movie, .video: return .video
            case .file, .data: return .file
            }
        }
    }

    public enum Payload: Equatable, Sendable {
        case bytes(Data)
        case file(URL, byteCount: Int64)

        fileprivate var byteCount: Int64 {
            switch self {
            case .bytes(let data): return Int64(data.count)
            case .file(_, let count): return count
            }
        }
    }

    public struct FileMetadata: Sendable {
        public let name: String
        public let contentType: String?
        public let byteCount: Int64

        public init(name: String, contentType: String?, byteCount: Int64) {
            self.name = name
            self.contentType = contentType
            self.byteCount = byteCount
        }
    }

    public enum Item: Sendable {
        case text(String)
        case url(URL, title: String? = nil, fileMetadata: FileMetadata? = nil)
        case media(MediaType, name: String, contentType: String?, payload: Payload)
        case unsupported
    }

    public struct Attachment: Equatable, Sendable {
        public let kind: Kind
        public let name: String
        public let contentType: String?
        public let payload: Payload
    }

    public struct ClassifiedShare: Equatable, Sendable {
        public let text: String
        public let attachment: Attachment?
    }

    public enum Refusal: Error, Equatable, Sendable {
        case emptyShare, unsupportedRepresentation, invalidWebURL, missingFileMetadata
        case invalidFileURL, multipleAttachments, emptyAttachment, attachmentTooLarge
        case attachmentsNotAllowed
        case kindNotAllowed(Kind)
    }

    /// Put the note first, then non-blank shared text and links in input order.
    /// The staging writer must still limit bytes while copying a file.
    public static func classify(
        _ items: [Item],
        note: String = "",
        attachmentsAllowed: Bool = true,
        allowedKinds: Set<Kind>? = nil
    ) throws -> ClassifiedShare {
        var text: [String] = []
        var attachment: Attachment?

        func appendText(_ value: String) {
            let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { text.append(trimmed) }
        }

        func attach(_ kind: Kind, name: String, contentType: String?, payload: Payload) throws {
            guard attachment == nil else { throw Refusal.multipleAttachments }
            guard attachmentsAllowed else { throw Refusal.attachmentsNotAllowed }
            guard allowedKinds?.contains(kind) != false else { throw Refusal.kindNotAllowed(kind) }
            if case .file(let url, _) = payload, !url.isFileURL { throw Refusal.invalidFileURL }
            guard payload.byteCount > 0 else { throw Refusal.emptyAttachment }
            guard payload.byteCount <= maximumBytes else { throw Refusal.attachmentTooLarge }
            attachment = Attachment(kind: kind, name: name, contentType: contentType, payload: payload)
        }

        for item in items {
            switch item {
            case .text(let value):
                appendText(value)
            case .url(let url, let title, let metadata):
                if url.isFileURL {
                    guard let metadata else { throw Refusal.missingFileMetadata }
                    try attach(.file, name: metadata.name, contentType: metadata.contentType,
                               payload: .file(url, byteCount: metadata.byteCount))
                } else {
                    guard metadata == nil, let scheme = url.scheme?.lowercased(),
                          scheme == "http" || scheme == "https", let host = url.host, !host.isEmpty,
                          url.user == nil, url.password == nil else { throw Refusal.invalidWebURL }
                    let label = title?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                    appendText(label.isEmpty ? url.absoluteString : "\(label) \(url.absoluteString)")
                }
            case .media(let type, let name, let contentType, let payload):
                try attach(type.kind, name: name, contentType: contentType, payload: payload)
            case .unsupported:
                throw Refusal.unsupportedRepresentation
            }
        }

        guard !text.isEmpty || attachment != nil else { throw Refusal.emptyShare }
        let prefix = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if !prefix.isEmpty { text.insert(prefix, at: 0) }
        return ClassifiedShare(text: text.joined(separator: "\n"), attachment: attachment)
    }
}
