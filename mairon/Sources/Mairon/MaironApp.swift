import Foundation
import MaironCore
import SwiftUI

@main
struct MaironApp: App {
    @StateObject private var reviews = FixtureReviews()

    var body: some Scene {
        WindowGroup("Mairon") {
            if ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] == nil {
                ConversationWorkspace()
            } else {
                ReviewWorkspace(reviews: reviews)
            }
        }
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
    @State private var liveStatus = "Set up the private supervisor in Settings."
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

    @State private var loadedOrigin = ""
    @State private var settingsOpen = false
    @State private var talkingToInstinct = true

    var body: some View {
        if ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] != nil {
            fixtureChat
        } else {
            NavigationStack {
                VStack(spacing: 0) {
                    Picker("Destination", selection: $talkingToInstinct) {
                        Text("Instinct").tag(true)
                        Text("Supervisor").tag(false)
                    }
                    .pickerStyle(.segmented)
                    .padding(.horizontal)
                    .padding(.vertical, 10)

                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 18) {
                            if talkingToInstinct {
                                introduction("Instinct", "What would you like me to work on?",
                                             "Review and send in Messages. Replies arrive there. Mairon requests Instinct inference only.")
                                if instinctContact.isEmpty {
                                    Button("Add Instinct contact") { settingsOpen = true }
                                        .buttonStyle(.bordered)
                                } else if !instinctMessageDraft.isEmpty && messagesURL == nil {
                                    Text("Enter one Instinct address in Settings.").foregroundStyle(.secondary)
                                }
                            } else {
                                if supervisorJobs.isEmpty {
                                    introduction("Mairon", "What should I run?",
                                                 "Choose a worker and a task below. Agent analysis needs a separate grant.")
                                }
                                Text(liveStatus).foregroundStyle(.secondary).font(.footnote)
                                    .accessibilityIdentifier("live-status")
                                ForEach(supervisorJobs.sorted { $0.updatedAt > $1.updatedAt }) { job in
                                    workExchange(job)
                                }
                            }
                        }
                        .frame(maxWidth: 680, alignment: .leading)
                        .padding()
                    }
                    .scrollDismissesKeyboard(.interactively)
                    composer
                }
                .navigationTitle("Mairon")
                .toolbar {
                    if !talkingToInstinct {
                        Button("Refresh work", systemImage: "arrow.clockwise", action: refreshLiveWork)
                    }
                    Button("Settings", systemImage: "gearshape") { settingsOpen = true }
                        .accessibilityIdentifier("connection-settings")
                }
                .sheet(isPresented: $settingsOpen) { settings }
                .task {
                    if await importPairing() { return }
                    if pendingLiveSubmission != nil { talkingToInstinct = false }
                    else if !supervisorEndpoint.isEmpty { liveStatus = "Ready to refresh work." }
                }
                .onChange(of: supervisorEndpoint) { _, newValue in
                    if loadedOrigin != newValue {
                        supervisorJobs = []
                        loadedOrigin = ""
                        liveStatus = "Refresh work to check this connection."
                    }
                }
                .onChange(of: talkingToInstinct) { _, instinct in
                    if !instinct { resumeLiveWork() }
                }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active && !talkingToInstinct { resumeLiveWork() }
                }
            }
        }
    }

    private func importPairing() async -> Bool {
        #if os(iOS)
        let directory = URL.cachesDirectory
        let file = directory.appendingPathComponent("mairon-pair.json")
        guard FileManager.default.fileExists(atPath: file.path) else { return false }
        do {
            let pair = try DevicePairing.consume(file) { endpoint, value in
                try KeychainCredentialStore(endpoint: endpoint).save(value)
            }
            let origin = pair.endpoint.absoluteString
            supervisorJobs = []
            loadedOrigin = origin
            supervisorEndpoint = origin
            instinctContact = pair.contact
            liveStatus = "Checking the private supervisor…"
            let jobs = await pair.check(using: InstinctClient(endpoint: pair.endpoint),
                                        result: directory.appendingPathComponent("mairon-pair-result.json"))
            guard supervisorEndpoint == origin else { return true }
            if let jobs {
                supervisorJobs = jobs
                liveStatus = "Connected · " + workSummary(jobs)
            } else {
                liveStatus = "Paired. Check Tailscale, then refresh work."
            }
        } catch {
            liveStatus = "Setup could not finish. Retry pairing from the Mac."
        }
        return true
        #else
        return false
        #endif
    }

    private func workSummary(_ jobs: [WorkItem]) -> String {
        let active = jobs.filter { ["claimed", "running", "stop_requested"].contains($0.status) }.count
        let queued = jobs.filter { $0.status == "queued" }.count
        return "\(active) in progress · \(queued) queued · \(jobs.count) total"
    }

    private func introduction(_ name: String, _ title: String, _ subtitle: String) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(name, systemImage: "bubble.left.fill").font(.headline).foregroundStyle(.teal)
            Text(title).font(.title2.weight(.semibold))
            Text(subtitle).foregroundStyle(.secondary)
        }
        .padding(.top, 20)
    }

    private var composer: some View {
        VStack(spacing: 10) {
            Divider()
            if !talkingToInstinct {
                HStack {
                    Picker("Host", selection: $liveHost) {
                        Text("Linux").tag("linux")
                        Text("Mac").tag("mac")
                    }
                    Picker("Work type", selection: $liveKind) {
                        Text("Check").tag("check")
                        Text("Recovery").tag("recovery")
                        Text("Agent analysis").tag("agent")
                    }
                }
                .disabled(liveSubmitting || pendingLiveSubmission != nil)
            }
            HStack(alignment: .bottom, spacing: 10) {
                if talkingToInstinct {
                    TextField("Message Instinct", text: $instinctMessageDraft, axis: .vertical)
                        .accessibilityIdentifier("instinct-message")
                    if let url = messagesURL {
                        Link(destination: url) {
                            Image(systemName: "arrow.up.circle.fill").font(.title)
                        }
                        .accessibilityLabel("Review in Messages")
                    } else {
                        Image(systemName: "arrow.up.circle.fill").font(.title).foregroundStyle(.tertiary)
                    }
                } else {
                    TextField("Describe the task", text: $livePayload, axis: .vertical)
                        .accessibilityIdentifier("supervisor-goal")
                        .disabled(liveSubmitting || pendingLiveSubmission != nil)
                    Button(action: submitLiveWork) {
                        Image(systemName: pendingLiveSubmission == nil ? "arrow.up.circle.fill" : "arrow.clockwise.circle.fill")
                            .font(.title)
                    }
                    .accessibilityLabel(pendingLiveSubmission == nil ? "Submit to supervisor" : "Retry saved request")
                    .accessibilityIdentifier("supervisor-submit")
                    .disabled(liveSubmitting || livePayload.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .lineLimit(1...6)
            .textFieldStyle(.plain)
            .padding(12)
            .background(.quaternary, in: RoundedRectangle(cornerRadius: 22))
            .padding(.horizontal)
            .padding(.bottom, 10)
        }
        .frame(maxWidth: 720)
    }

    private func workExchange(_ job: WorkItem) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(job.payload).textSelection(.enabled).padding(12)
                .background(.teal.opacity(0.13), in: RoundedRectangle(cornerRadius: 16))
                .frame(maxWidth: .infinity, alignment: .trailing)
            Label("Mairon · \(job.host) · \(job.kind)", systemImage: "bubble.left.fill")
                .font(.caption.weight(.semibold)).foregroundStyle(.teal)
            Text(job.displayStatus).font(.headline)
            if let note = job.instinctNote { Text("Instinct · \(note)").textSelection(.enabled) }
            if let last = job.evidence?.last, case .object(let fields) = last.value,
               case .string(let output) = fields["output"] {
                Text(output).lineLimit(6).textSelection(.enabled)
            }
            Text(job.id).font(.caption.monospaced()).textSelection(.enabled)
            DisclosureGroup("Evidence") {
                ForEach(Array((job.evidence ?? []).enumerated()), id: \.offset) { _, item in
                    Text("\(item.sha256) · \(item.value.displayText)")
                        .font(.caption).textSelection(.enabled)
                }
            }
            if let link = InstinctMessageHandoff.url(contact: instinctContact, message: "Please reply MAIRON \(job.id) | followed by your status for this work ID.") {
                Link("Ask Instinct about this job", destination: link)
            }
            if ["queued", "claimed", "running"].contains(job.status) {
                Button("Request stop") { stopLiveWork(job.id) }
            }
            Divider()
        }
    }

    private var settings: some View {
        NavigationStack {
            Form {
                Section("Instinct · Messages") {
                    TextField("Instinct phone number or address", text: $instinctContact)
                        .autocorrectionDisabled()
                        .accessibilityIdentifier("instinct-contact")
                }
                Section("Supervisor · Private HTTPS") {
                    TextField("HTTPS supervisor base URL", text: $supervisorEndpoint)
                        .autocorrectionDisabled()
                        .accessibilityIdentifier("supervisor-endpoint")
                    if let pending = pendingLiveSubmission,
                       supervisorEndpoint.trimmingCharacters(in: .whitespacesAndNewlines) != pending.endpoint {
                        Button("Use saved request endpoint") { supervisorEndpoint = pending.endpoint }
                            .accessibilityIdentifier("restore-pending-endpoint")
                    }
                    SecureField("Bearer credential", text: $bearerDraft)
                        .accessibilityIdentifier("supervisor-token")
                    Button("Save credential in Keychain", action: saveCredential)
                        .disabled(bearerDraft.isEmpty)
                    Text(liveStatus).font(.caption).accessibilityIdentifier("settings-status")
                }
            }
            .navigationTitle("Settings")
            .toolbar { Button("Done") { settingsOpen = false } }
        }
        .onDisappear { bearerDraft = "" }
    }

    private var fixtureChat: some View {
        NavigationStack {
            List {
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
        liveStatus = "Waiting for supervisor acceptance…"
        Task {
            defer { liveSubmitting = false }
            do {
                let response = try await client.send(submission.request)
                guard let job = response.job, submission.matches(job, at: supervisorEndpoint) else {
                    throw InstinctClientError.invalidResponse
                }
                guard pendingLiveSubmission?.id == submission.id,
                      PendingWorkSubmission.validatedEndpoint(supervisorEndpoint) == submission.endpoint else { return }
                loadedOrigin = supervisorEndpoint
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
        let origin = supervisorEndpoint
        guard let client = configuredClient() else { return }
        Task {
            do {
                guard let jobs = try await client.send(.list()).jobs else { throw InstinctClientError.invalidResponse }
                guard origin == supervisorEndpoint else { return }
                loadedOrigin = origin
                supervisorJobs = jobs
                if let pending = pendingLiveSubmission,
                   let job = supervisorJobs.first(where: { pending.matches($0, at: origin) }) {
                    pendingLiveSubmission = nil
                    pendingSubmissionData = ""
                    if livePayload == pending.payload { livePayload = "" }
                    liveStatus = "Supervisor acceptance confirmed for \(job.id)."
                    return
                }
                liveStatus = "Work list refreshed. " + workSummary(jobs)
            } catch { if origin == supervisorEndpoint { liveStatus = errorMessage(error) } }
        }
    }

    private func stopLiveWork(_ id: String) {
        let origin = supervisorEndpoint
        guard loadedOrigin == origin, let client = configuredClient() else { return }
        Task {
            do {
                _ = try await client.send(.stop(id: id))
                guard origin == supervisorEndpoint else { return }
                liveStatus = "Stop requested. Refresh to check its status."
            } catch { if origin == supervisorEndpoint { liveStatus = errorMessage(error) } }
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
