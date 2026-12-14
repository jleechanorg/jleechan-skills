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
    @Environment(\.scenePhase) private var scenePhase
    @State private var draft = ""
    @State private var connected: Bool
    @AppStorage("supervisorEndpoint") private var supervisorEndpoint = ""
    @AppStorage("instinctMessagesContact") private var instinctContact = ""
    @AppStorage("mairon.instinctMessageDraft") private var instinctMessageDraft = ""
    @AppStorage("mairon.pendingWorkSubmission") private var pendingSubmissionData = ""
    @State private var bearerDraft = ""
    @State private var supervisorJobs: [WorkItem] = []
    @State private var liveStatus = "Supervisor is not configured. Fixture mode is available."
    @State private var livePayload = ""
    @State private var liveHost = "linux"
    @State private var liveKind = "check"
    @State private var pendingLiveSubmission: PendingWorkSubmission?
    @State private var liveSubmitting = false

    init() {
        let scenario = ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"]
        var fixture = Conversation()
        if scenario == "ambiguity" { fixture.offerExisting(workID: "W17") }
        if scenario == "denied" { fixture.setAccessDenied() }
        if scenario == "offline" { fixture.setOffline(true) }
        _conversation = State(initialValue: fixture)
        _connected = State(initialValue: scenario != "offline")
        _pendingLiveSubmission = State(initialValue: try? PendingWorkSubmission.decode(
            UserDefaults.standard.string(forKey: "mairon.pendingWorkSubmission") ?? ""
        ))
        if let pending = try? PendingWorkSubmission.decode(
            UserDefaults.standard.string(forKey: "mairon.pendingWorkSubmission") ?? ""
        ) {
            _livePayload = State(initialValue: pending.payload)
            _liveHost = State(initialValue: pending.host)
            _liveKind = State(initialValue: pending.kind)
        }
    }

    var body: some View {
        NavigationStack {
            List {
                if ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] == nil {
                    Section("Connection") {
                        TextField("HTTPS supervisor base URL", text: $supervisorEndpoint)
                            .autocorrectionDisabled()
                            .accessibilityIdentifier("supervisor-endpoint")
                        if let pending = pendingLiveSubmission,
                           supervisorEndpoint.trimmingCharacters(in: .whitespacesAndNewlines) != pending.endpoint {
                            Button("Use saved request endpoint") {
                                supervisorEndpoint = pending.endpoint
                            }
                            .accessibilityIdentifier("restore-pending-endpoint")
                        }
                        SecureField("Bearer credential", text: $bearerDraft)
                            .accessibilityIdentifier("supervisor-token")
                        Button("Save credential in Keychain", action: saveCredential)
                            .disabled(bearerDraft.isEmpty)
                        TextField("Instinct phone number or address", text: $instinctContact)
                            .autocorrectionDisabled()
                            .accessibilityIdentifier("instinct-contact")
                        TextField("Message to Instinct", text: $instinctMessageDraft, axis: .vertical)
                            .accessibilityIdentifier("instinct-message")
                        if let messageURL = messagesURL {
                            Link("Continue conversation with Instinct in Messages", destination: messageURL)
                        }
                        Text(liveStatus).font(.caption).accessibilityIdentifier("live-status")
                    }
                    Section("Supervisor work") {
                        TextField("Goal for the supervisor", text: $livePayload)
                            .accessibilityIdentifier("supervisor-goal")
                            .disabled(liveSubmitting || pendingLiveSubmission != nil)
                        Picker("Host", selection: $liveHost) {
                            Text("Linux").tag("linux")
                            Text("Mac").tag("mac")
                        }.disabled(liveSubmitting || pendingLiveSubmission != nil)
                        Picker("Work type", selection: $liveKind) {
                            Text("Check").tag("check")
                            Text("Recovery").tag("recovery")
                            Text("Agent analysis").tag("agent")
                        }.disabled(liveSubmitting || pendingLiveSubmission != nil)
                        Button(pendingLiveSubmission == nil ? "Submit to supervisor" : "Retry saved request", action: submitLiveWork)
                            .disabled(liveSubmitting || livePayload.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                                      (pendingLiveSubmission.map { $0.endpoint != supervisorEndpoint.trimmingCharacters(in: .whitespacesAndNewlines) } ?? false))
                            .accessibilityIdentifier("supervisor-submit")
                        Button("Refresh work", action: refreshLiveWork)
                        ForEach(supervisorJobs) { job in
                            VStack(alignment: .leading) {
                                Text("\(job.kind) · \(job.host) · \(job.status)")
                                Text(job.id).font(.caption2).textSelection(.enabled)
                                Text(Date(timeIntervalSince1970: TimeInterval(job.updatedAt)), style: .relative)
                                    .font(.caption2)
                                Text(job.payload).font(.caption)
                                if let note = job.instinctNote {
                                    Text("Instinct · \(note)").font(.callout).textSelection(.enabled)
                                }
                                if let link = InstinctMessageHandoff.url(contact: instinctContact, message: "Please reply MAIRON \(job.id) | followed by your status for this work ID.") {
                                    Link("Ask Instinct about this job", destination: link)
                                        .buttonStyle(.borderless)
                                }
                                if let evidence = job.evidence {
                                    ForEach(Array(evidence.enumerated()), id: \.offset) { _, item in
                                        Text("\(item.sha256) · \(item.value.displayText)")
                                            .font(.caption2).textSelection(.enabled)
                                    }
                                }
                                if ["queued", "claimed", "running"].contains(job.status) {
                                    Button("Request stop") { stopLiveWork(job.id) }
                                }
                            }
                        }
                    }
                }
                Section("Chat fixture · Local only, no remote actions") {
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
            .task { resumeLiveWork() }
            .onChange(of: scenePhase) { _, phase in
                if phase == .active { resumeLiveWork() }
            }
        }
    }

    private var goalInput: some View {
        VStack {
            TextField("Fixture goal · local only", text: $draft).accessibilityIdentifier("chat-goal")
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

    private var messagesURL: URL? {
        InstinctMessageHandoff.url(contact: instinctContact, message: instinctMessageDraft)
    }

    private func saveCredential() {
        do {
            guard let address = PendingWorkSubmission.validatedEndpoint(supervisorEndpoint),
                  let endpoint = URL(string: address) else {
                liveStatus = "Enter the HTTPS origin without a path before saving its credential."
                return
            }
            try KeychainCredentialStore(endpoint: endpoint).save(bearerDraft)
            bearerDraft = ""
            liveStatus = "Credential saved on this device."
        } catch {
            bearerDraft = ""
            liveStatus = "Could not save the credential. Check device Keychain access."
        }
    }

    private func configuredClient() -> InstinctClient? {
        guard let address = PendingWorkSubmission.validatedEndpoint(supervisorEndpoint),
              let url = URL(string: address) else {
            liveStatus = "Enter the HTTPS supervisor address provided by your administrator."
            return nil
        }
        return InstinctClient(endpoint: url)
    }

    private func submitLiveWork() {
        if let pending = pendingLiveSubmission {
            sendLiveWork(pending)
            return
        }
        guard let endpoint = PendingWorkSubmission.validatedEndpoint(supervisorEndpoint) else {
            liveStatus = "Enter the HTTPS origin without a path, credentials or URL parameters."
            return
        }
        guard !liveSubmitting, !livePayload.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              configuredClient() != nil else { return }
        let submission = PendingWorkSubmission(endpoint: endpoint, host: liveHost, kind: liveKind, payload: livePayload)
        guard let encoded = try? submission.encoded() else {
            liveStatus = "Could not save the request for a safe retry."
            return
        }
        pendingSubmissionData = encoded
        pendingLiveSubmission = submission
        liveStatus = "Request saved. Waiting for supervisor acceptance."
        sendLiveWork(submission)
    }

    private func resumeLiveWork() {
        guard ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] == nil else { return }
        if let pending = pendingLiveSubmission {
            sendLiveWork(pending)
        } else {
            refreshLiveWork()
        }
    }

    private func sendLiveWork(_ submission: PendingWorkSubmission) {
        guard !liveSubmitting else { return }
        guard PendingWorkSubmission.validatedEndpoint(supervisorEndpoint) == submission.endpoint else {
            liveStatus = "A request is saved for a different endpoint. Restore its endpoint to retry."
            return
        }
        guard let client = configuredClient() else { return }
        liveSubmitting = true
        Task {
            defer { liveSubmitting = false }
            do {
                let response = try await client.send(submission.request)
                guard let job = response.job, submission.matches(job) else {
                    throw InstinctClientError.invalidResponse
                }
                guard pendingLiveSubmission?.id == submission.id else { return }
                supervisorJobs.removeAll { $0.id == job.id }
                supervisorJobs.insert(job, at: 0)
                pendingLiveSubmission = nil
                pendingSubmissionData = ""
                if livePayload == submission.payload { livePayload = "" }
                liveStatus = "Supervisor accepted the request."
            } catch {
                if pendingLiveSubmission?.id == submission.id {
                    liveStatus = "Request remains saved for retry. \(errorMessage(error))"
                }
            }
        }
    }

    private func refreshLiveWork() {
        guard let client = configuredClient() else { return }
        Task {
            do {
                supervisorJobs = try await client.send(.list()).jobs ?? []
                if let pending = pendingLiveSubmission,
                   let job = supervisorJobs.first(where: pending.matches) {
                    pendingLiveSubmission = nil
                    pendingSubmissionData = ""
                    if livePayload == pending.payload { livePayload = "" }
                    liveStatus = "Supervisor acceptance confirmed for \(job.id)."
                    return
                }
                liveStatus = "Work list refreshed."
            } catch { liveStatus = errorMessage(error) }
        }
    }

    private func stopLiveWork(_ id: String) {
        guard let client = configuredClient() else { return }
        Task {
            do {
                _ = try await client.send(.stop(id: id))
                liveStatus = "Stop requested. Refresh to check its status."
            } catch { liveStatus = errorMessage(error) }
        }
    }

    private func errorMessage(_ error: Error) -> String {
        switch error {
        case InstinctClientError.invalidEndpoint: return "Enter a valid HTTPS supervisor address."
        case InstinctClientError.missingCredential: return "Save the supervisor credential in Keychain first."
        case InstinctClientError.unauthorized: return "Supervisor access was denied. Check the credential."
        case InstinctClientError.server(let status): return "Supervisor returned HTTP \(status)."
        default: return "Could not reach the supervisor. Pending work was not confirmed."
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
