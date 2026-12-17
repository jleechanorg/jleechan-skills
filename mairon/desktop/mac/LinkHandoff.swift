import Foundation

/// Hands an https link to the system and reports a declined handoff.
/// An accepted handoff is not proof that a page loaded or that anything was signed in.
enum LinkHandoff {
    static let declinedNotice = "macOS declined to open that link. Nothing was opened."

    /// Returns a notice when the opener declined, nil when the system accepted the handoff.
    static func perform(_ url: URL, using opener: (URL) -> Bool) -> String? {
        opener(url) ? nil : declinedNotice
    }
}
