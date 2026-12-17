import Foundation

/// Headless check, no window and no browser: `bash mac/test-link-handoff.sh`.
@main
struct LinkHandoffTests {
    static func main() {
        let url = URL(string: "https://example.invalid/bot/fixture-42")!
        var seen: [URL] = []
        let accepted = LinkHandoff.perform(url) { seen.append($0); return true }
        precondition(accepted == nil, "accepted handoff must not report a notice")
        precondition(seen == [url], "opener must be called once with the exact URL")
        seen = []
        let declined = LinkHandoff.perform(url) { seen.append($0); return false }
        precondition(declined == LinkHandoff.declinedNotice, "declined handoff must be observable")
        precondition(seen == [url], "declined path still calls the opener exactly once")
        print("LinkHandoff: 2 cases passed")
    }
}
