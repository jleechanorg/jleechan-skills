import Foundation
import MaironCore
import SwiftUI

@main
struct MaironApp: App {
    @StateObject private var reviews = FixtureReviews()

    var body: some Scene {
        WindowGroup("Mairon") { ReviewWorkspace(reviews: reviews) }
    }
}

private final class FixtureReviews: ObservableObject {
    private static let demo = ReviewCard(
        id: PullRequestID(repository: "example/review", number: 42),
        title: "Example review",
        head: String(repeating: "a", count: 40)
    )
    @Published private(set) var queue: ReviewQueue
    @Published private(set) var readFailed = false
    private let file = ReviewHistoryFile(
        url: URL.applicationSupportDirectory.appending(path: "Mairon/fixture-history.json")
    )

    init() {
        queue = ReviewQueue(cards: [Self.demo])
        do {
            queue = ReviewQueue(cards: [Self.demo], decisions: try file.load())
        } catch {
            readFailed = true
        }
    }

    func record(_ input: DecisionInput, displayed: ReviewCard) throws {
        guard !readFailed else { throw CocoaError(.fileReadCorruptFile) }
        var next = queue
        try next.record(input, for: displayed)
        try file.save(next.decisions)
        queue = next
    }
}

private struct ReviewWorkspace: View {
    @ObservedObject var reviews: FixtureReviews

    @State private var displayed: ReviewCard?
    @State private var typed = ""
    @State private var notice = ""

    var body: some View {
        TabView {
            ConversationWorkspace()
                .tabItem { Label("Chat", systemImage: "bubble.left.and.bubble.right") }

            NavigationStack {
                List {
                    Section("Local fixtures · No remote actions") {
                        ForEach(reviews.queue.cards) { card in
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
                    if reviews.readFailed { Text("Local History could not be read. Existing data was left untouched.") }
                    if !notice.isEmpty { Text(notice).accessibilityIdentifier("decision-notice") }
                }
                .navigationTitle("Review queue")
            }
            .tabItem { Label("Queue", systemImage: "tray") }

            NavigationStack {
                List(reviews.queue.decisions) { decision in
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
            try reviews.record(input, displayed: displayed)
            typed = ""
            notice = "Decision recorded locally."
        } catch DecisionError.staleCard {
            notice = "This revision is no longer current. Open the updated card to decide."
        } catch DecisionError.missingCard {
            notice = "This review card is no longer in the queue."
        } catch DecisionError.unsupportedInput {
            notice = "Enter approve or request changes."
        } catch {
            notice = "Local History could not be saved. No decision was recorded."
        }
    }
}

/// No remote dispatch: all controls exercise the local fixture model.
private struct ConversationWorkspace: View {
    @State private var conversation: Conversation
    @State private var client = InstinctClient()
    @State private var draft = ""
    @State private var connected: Bool

    init() {
        let scenario = ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"]
        var fixture = Conversation()
        if scenario == "ambiguity" { fixture.offerExisting(workID: "W17") }
        if scenario == "denied" { fixture.setAccessDenied() }
        if scenario == "offline" { fixture.setOffline(true) }
        _conversation = State(initialValue: fixture)
        _connected = State(initialValue: scenario != "offline")
    }

    var body: some View {
        NavigationStack {
            List {
                Section("Local fixtures · No remote actions") {
                    switch conversation.status {
                    case .denied:
                        Text("Access denied").accessibilityIdentifier("chat-denied")
                        Text("No goal was sent. Use the existing direct conversation to check access.")
                    case .ambiguous(let workID):
                        Text("This goal may belong to \(workID).").accessibilityIdentifier("chat-ambiguity")
                        Button("Attach to existing work") { conversation.resolve(.attach) }
                            .accessibilityIdentifier("chat-attach")
                        Button("Create separate work") { conversation.resolve(.create) }
                            .accessibilityIdentifier("chat-create")
                    case .empty:
                        Text("No work yet").accessibilityIdentifier("chat-empty")
                        goalInput
                    case .offline:
                        Text("Offline. Pending goals have not been accepted.")
                            .accessibilityIdentifier("chat-offline")
                        goalInput
                        Button("Reconnect fixture") { reconnect() }
                    case .ready:
                        if let workID = conversation.workID {
                            Text("Work \(workID)").accessibilityIdentifier("chat-work-id")
                            if conversation.stopStatus == .requested {
                                Text("Stop requested · awaiting confirmation")
                            } else if conversation.stopStatus == .confirmed {
                                Text("Stop confirmed")
                            } else {
                                Button("Request stop") { conversation.requestStop(workID: workID) }
                            }
                        }
                        goalInput
                    }
                    ForEach(conversation.messages) { message in
                        VStack(alignment: .leading) {
                            Text(message.text)
                            Text(message.delivery == .accepted ? "Accepted locally" : "Pending delivery")
                                .font(.caption)
                        }
                    }
                }

                Section("All work") {
                    if conversation.status == .denied {
                        Text("Work details are unavailable without access.")
                    } else if let workID = conversation.workID {
                        Text(workID)
                    } else {
                        Text("No linked work.")
                    }
                }
            }
            .navigationTitle("Mairon chat")
        }
    }

    private var goalInput: some View {
        VStack {
            TextField("Ask Instinct", text: $draft).accessibilityIdentifier("chat-goal")
            Button("Send fixture goal", action: send).accessibilityIdentifier("chat-send")
                .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    private func send() {
        let id = UUID().uuidString
        let value = draft
        conversation.enqueue(id: id, text: value)
        draft = ""
        if client.submit(id: id, text: value, connected: connected) {
            conversation.acknowledge(id: id)
        }
    }

    private func reconnect() {
        connected = true
        conversation.setOffline(false)
        for message in conversation.messages where message.delivery == .pending {
            client.submit(id: message.id, text: message.text, connected: true)
            if client.accepted(id: message.id, text: message.text) {
                conversation.acknowledge(id: message.id)
            }
        }
    }
}
