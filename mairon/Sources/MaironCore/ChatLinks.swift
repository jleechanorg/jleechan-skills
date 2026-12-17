import Foundation

public enum ChatLinks {
    private static let pattern = try! NSRegularExpression(
        pattern: #"(?<![\p{L}\p{N}_:/@.=%+\-])https://[^\s\x00-\x1f\x7f<>"“”‘’`]+"#,
        options: [.caseInsensitive]
    )

    public static func formatted(_ message: String) -> AttributedString {
        var output = AttributedString()
        var end = message.startIndex
        for match in pattern.matches(in: message, range: NSRange(message.startIndex..., in: message)) {
            guard let range = Range(match.range, in: message) else { continue }
            var label = message[range]
            var previous: Substring
            repeat {
                previous = label
                while let last = label.last, ".,;:!?'".contains(last) { label = label.dropLast() }
                for (open, close): (Character, Character) in [("(", ")"), ("[", "]"), ("{", "}")] {
                    if label.last == close,
                       label.filter({ $0 == close }).count > label.filter({ $0 == open }).count {
                        label = label.dropLast()
                    }
                }
            } while label != previous
            let authority = label.dropFirst(8).prefix { !"/?#".contains($0) }
            guard !authority.isEmpty, !authority.contains("@"), !label.contains("\\"),
                  let parsed = URLComponents(string: String(label)),
                  parsed.scheme?.lowercased() == "https", let host = parsed.host, !host.isEmpty,
                  parsed.user == nil, parsed.password == nil, let url = parsed.url else { continue }
            output += AttributedString(String(message[end..<range.lowerBound]))
            var link = AttributedString(String(label))
            link.link = url
            output += link
            end = label.endIndex
        }
        output += AttributedString(String(message[end...]))
        return output
    }
}

/// A device-local browser bookmark, never a chat destination or relay credential.
public struct WebChatShortcut: Codable, Identifiable, Equatable, Sendable {
    public let id: UUID
    public let name: String
    private let address: String

    public init?(name: String, address: String) {
        let label = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !label.isEmpty, label.count <= 60, Self.browserURL(address) != nil else { return nil }
        id = UUID()
        self.name = label
        self.address = address.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    // Revalidate on read too: Codable can otherwise bypass the validating initializer.
    public var url: URL? { Self.browserURL(address) }

    private static func browserURL(_ raw: String) -> URL? {
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.count <= 2048, !value.contains("\\"),
              value.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil,
              let parts = URLComponents(string: value), parts.scheme?.lowercased() == "https",
              let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil,
              parts.query == nil, parts.fragment == nil else { return nil }
        return parts.url
    }
}
