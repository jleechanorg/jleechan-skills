import MaironCore
import SwiftUI

@main
struct MaironApp: App {
    var body: some Scene {
        WindowGroup("Mairon") { ReviewWorkspace() }
    }
}

private struct ReviewWorkspace: View {
    private static let demo = ReviewCard(
        id: PullRequestID(repository: "example/review", number: 42),
        title: "Example review",
        head: String(repeating: "a", count: 40)
    )
    @State private var queue = ReviewQueue(cards: [Self.demo])
    @State private var displayed: ReviewCard?
    @State private var typed = ""
    @State private var notice = ""

    var body: some View {
        TabView {
            NavigationStack {
                List {
                    Section("Local fixtures · No remote actions") {
                        ForEach(queue.cards) { card in
                            Button {
                                displayed = card
                                typed = ""
                                notice = ""
                            } label: {
                                VStack(alignment: .leading) {
                                    Text(card.title)
                                    Text("\(card.id.repository) #\(card.id.number)")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                    if let displayed {
                        Section("Reviewed revision") {
                            Text(displayed.head)
                                .font(.system(.caption, design: .monospaced))
                                .textSelection(.enabled)
                            Button("Approve") { record(.tap(.approve), displayed: displayed) }
                            Button("Request changes") { record(.tap(.requestChanges), displayed: displayed) }
                            TextField("approve or request changes", text: $typed)
                                .onSubmit { record(.typed(typed), displayed: displayed) }
                            Button("Record typed decision") { record(.typed(typed), displayed: displayed) }
                        }
                    }
                    if !notice.isEmpty { Text(notice).accessibilityIdentifier("decision-notice") }
                }
                .navigationTitle("Review queue")
            }
            .tabItem { Label("Queue", systemImage: "tray") }

            NavigationStack {
                List(queue.decisions) { decision in
                    VStack(alignment: .leading) {
                        Text(decision.action.rawValue.capitalized)
                        Text("\(decision.pullRequest.repository) #\(decision.pullRequest.number)")
                            .font(.caption)
                        Text(decision.head)
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                    }
                }
                .navigationTitle("Local history")
            }
            .tabItem { Label("History", systemImage: "clock") }
        }
    }

    private func record(_ input: DecisionInput, displayed: ReviewCard) {
        do {
            try queue.record(input, for: displayed)
            typed = ""
            notice = "Decision recorded locally."
        } catch DecisionError.staleCard {
            notice = "This revision is no longer current. Open the updated card to decide."
        } catch DecisionError.missingCard {
            notice = "This review card is no longer in the queue."
        } catch {
            notice = "Enter approve or request changes."
        }
    }
}
