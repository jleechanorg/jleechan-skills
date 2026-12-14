import Foundation
import MaironCore
import SwiftUI

private struct ChatLine: Codable, Identifiable {
    let id: UUID
    let turnID: UUID
    let isUser: Bool
    var text: String
    var pending: Bool
}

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
    @State private var chatClient: InstinctChatClient?
    @State private var chatOrigin = ""
    @State private var chatLines: [ChatLine] = []
    @State private var chatDraft = ""
    @State private var chatSending = false
    @State private var chatStatus = "Connecting to Instinct…"
    @State private var activityOpen = false
    @FocusState private var chatFocused: Bool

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

    var body: some View {
        if ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] != nil {
            fixtureChat
        } else {
            NavigationStack {
                VStack(spacing: 0) {
                    chatTranscript
                    chatComposer
                }
                .background(systemBackgroundColor)
                .navigationTitle("Mairon")
                #if os(iOS)
                .navigationBarTitleDisplayMode(.inline)
                #endif
                .toolbar {
                    ToolbarItem(placement: .principal) {
                        HStack(spacing: 8) {
                            Image("MaironPortrait")
                                .resizable().scaledToFill()
                                .frame(width: 32, height: 32)
                                .clipShape(Circle())
                                .overlay(Circle().stroke(.primary.opacity(0.08), lineWidth: 1))
                            VStack(alignment: .leading, spacing: 0) {
                                Text("Mairon").font(.headline)
                                Text("Instinct")
                                    .font(.caption2).foregroundStyle(.secondary)
                            }
                        }
                        .accessibilityElement(children: .combine)
                    }
                    ToolbarItemGroup(placement: .automatic) {
                        Button("Activity", systemImage: "tray") { activityOpen = true }
                            .accessibilityIdentifier("activity-open")
                    Button("Settings", systemImage: "gearshape") { settingsOpen = true }
                        .accessibilityIdentifier("connection-settings")
                    }
                }
                .sheet(isPresented: $settingsOpen) { settings }
                .sheet(isPresented: $activityOpen) { activity }
                .task {
                    Task { _ = await importPairing() }
                    await connectChat()
                }
                .onChange(of: supervisorEndpoint) { _, newValue in
                    if loadedOrigin != newValue {
                        supervisorJobs = []
                        loadedOrigin = ""
                        liveStatus = "Refresh work to check this connection."
                    }
                }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active { Task { await connectChat() }; resumeLiveWork() }
                }
            }
        }
    }

    private var chatTranscript: some View {
        ScrollViewReader { proxy in
            GeometryReader { geometry in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 22) {
                        if chatLines.isEmpty {
                            chatWelcome
                                .frame(minHeight: geometry.size.height, alignment: .center)
                                .accessibilityIdentifier("chat-welcome")
                        }
                        ForEach(chatLines) { line in
                            chatBubble(line).id(line.id)
                        }
                        if chatSending { ProgressView().controlSize(.small).padding(.leading, 4) }
                        Color.clear.frame(height: 1).id("chat-bottom")
                    }
                    .frame(maxWidth: 720, alignment: .leading)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 18)
                    .frame(maxWidth: .infinity)
                }
                .defaultScrollAnchor(.bottom)
                .scrollDismissesKeyboard(.interactively)
                .refreshable { await connectChat() }
                .onChange(of: chatLines.count) { _, _ in
                    withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("chat-bottom", anchor: .bottom) }
                }
            }
        }
    }

    private var chatWelcome: some View {
        VStack(alignment: .leading, spacing: 16) {
            Image("MaironPortrait")
                .resizable().scaledToFill()
                .frame(width: 58, height: 58).clipShape(Circle())
                .overlay(Circle().stroke(.primary.opacity(0.08), lineWidth: 1))
            Text("How can I help?")
                .font(.system(.title, design: .rounded).weight(.semibold))
        }
        .frame(maxWidth: .infinity, alignment: .center)
    }

    private var systemBackgroundColor: Color {
        #if os(iOS)
        Color(uiColor: .systemBackground)
        #else
        Color(nsColor: .windowBackgroundColor)
        #endif
    }

    private var secondaryBackgroundColor: Color {
        #if os(iOS)
        Color(uiColor: .secondarySystemBackground)
        #else
        Color(nsColor: .underPageBackgroundColor)
        #endif
    }


    @ViewBuilder private func chatBubble(_ line: ChatLine) -> some View {
        if line.isUser {
            Text(line.text)
                .font(.body)
                .padding(.horizontal, 16).padding(.vertical, 11)
                .foregroundStyle(.white)
                .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                .frame(maxWidth: 560, alignment: .trailing)
                .frame(maxWidth: .infinity, alignment: .trailing)
        } else {
            HStack(alignment: .top, spacing: 10) {
                Image("MaironPortrait").resizable().scaledToFill()
                    .frame(width: 28, height: 28).clipShape(Circle())
                VStack(alignment: .leading, spacing: 6) {
                    Text(line.text).font(.body).textSelection(.enabled)
                    if line.pending { Text("Waiting for Instinct…").font(.caption).foregroundStyle(.secondary) }
                }
                .frame(maxWidth: 540, alignment: .leading)
                Spacer(minLength: 20)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var chatComposer: some View {
        VStack(spacing: 8) {
            if !chatStatus.isEmpty {
                Text(chatStatus).font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: 700, alignment: .leading)
            }
            HStack(alignment: .bottom, spacing: 10) {
                TextField("Message Instinct", text: $chatDraft, axis: .vertical)
                    .lineLimit(1...6).textFieldStyle(.plain)
                    .focused($chatFocused)
                    .accessibilityIdentifier("instinct-message")
                    .onSubmit { sendChat() }
                Button(action: sendChat) {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 32))
                }
                .accessibilityLabel("Send to Instinct")
                .accessibilityIdentifier("instinct-send")
                .disabled(chatSending || chatDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || chatClient == nil)
            }
            .padding(.horizontal, 16).padding(.vertical, 11)
            .background(secondaryBackgroundColor, in: RoundedRectangle(cornerRadius: 25, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 25, style: .continuous).stroke(.primary.opacity(0.05), lineWidth: 1))
            HStack(spacing: 16) {
                if let url = messagesURL {
                    Link(destination: url) {
                        Label("Open in Messages", systemImage: "message").font(.caption)
                    }
                    .accessibilityIdentifier("messages-fallback")
                }
                Spacer()
                Text("Instinct inference only").font(.caption2).foregroundStyle(.tertiary)
            }
            .frame(maxWidth: 700)
        }
        .padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 8)
        .background(.bar)
    }

    private var activity: some View {
        NavigationStack {
            VStack(spacing: 0) {
                HStack {
                    Text(liveStatus).font(.footnote).foregroundStyle(.secondary)
                    Spacer()
                    Button("Refresh", systemImage: "arrow.clockwise", action: refreshLiveWork)
                        .labelStyle(.iconOnly)
                }.padding()
                List {
                    Section("New task") {
                        Picker("Worker", selection: $liveHost) {
                            Text("Linux").tag("linux")
                            Text("Mac").tag("mac")
                        }
                        Picker("Action", selection: $liveKind) {
                            Text("Check").tag("check")
                            Text("Recovery").tag("recovery")
                            Text("Agent analysis").tag("agent")
                        }
                        TextField("Describe the work", text: $livePayload, axis: .vertical)
                            .accessibilityIdentifier("supervisor-goal")
                            .disabled(liveSubmitting || pendingLiveSubmission != nil)
                        Button(pendingLiveSubmission == nil ? "Start task" : "Retry saved task", action: submitLiveWork)
                            .accessibilityIdentifier("supervisor-submit")
                            .disabled(liveSubmitting || livePayload.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                    Section("Recent work") {
                        if supervisorJobs.isEmpty { Text("No recent tasks") }
                        ForEach(supervisorJobs.sorted { $0.updatedAt > $1.updatedAt }) { job in
                            VStack(alignment: .leading, spacing: 12) { workExchange(job) }
                        }
                    }
                }
                #if os(iOS)
                .listStyle(.insetGrouped)
                #endif
            }
            .navigationTitle("Activity")
            .toolbar { ToolbarItem(placement: .automatic) { Button("Done") { activityOpen = false } } }
            .task { await importPairing(); resumeLiveWork() }
        }
    }

    private func connectChat() async {
        guard let next = InstinctChatClient.paired() else {
            chatClient = nil
            chatStatus = "Waiting for your phone to pair with Instinct."
            return
        }
        if chatOrigin != next.origin {
            chatOrigin = next.origin
            chatLines = []
            let key = "mairon.chat.\(next.origin)"
            if let data = UserDefaults.standard.data(forKey: key),
               let saved = try? JSONDecoder().decode([ChatLine].self, from: data) {
                chatLines = saved
            }
        }
        do {
            try await next.ping()
        } catch {
            chatClient = nil
            chatStatus = "Instinct is unreachable. Check that Tailscale is connected."
            return
        }
        chatClient = next
        chatStatus = "Connected to Instinct"
        for pending in chatLines.filter({ !$0.isUser && $0.pending }) {
            do {
                let turn = try await next.status(id: pending.turnID)
                apply(turn, origin: next.origin)
            } catch { chatStatus = "Waiting for an Instinct reply. Your message was sent once." }
        }
    }

    private func sendChat() {
        let message = chatDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !message.isEmpty, !chatSending, let chatClient else { return }
        let turnID = UUID()
        let user = ChatLine(id: UUID(), turnID: turnID, isUser: true, text: message, pending: false)
        let assistant = ChatLine(id: UUID(), turnID: turnID, isUser: false, text: "", pending: true)
        chatLines.append(contentsOf: [user, assistant])
        chatDraft = ""
        persistChat(origin: chatClient.origin)
        chatSending = true
        chatStatus = "Sending to Instinct…"
        let origin = chatClient.origin
        Task {
            defer { chatSending = false }
            do {
                let turn = try await chatClient.send(id: turnID, text: message)
                guard self.chatOrigin == origin else { return }
                apply(turn, origin: origin)
                for _ in 0..<12 {
                    guard turn.state == "pending" else { break }
                    try await Task.sleep(for: .seconds(3))
                    let update = try await chatClient.status(id: turnID)
                    guard self.chatOrigin == origin else { return }
                    apply(update, origin: origin)
                    if update.state != "pending" { break }
                }
                if self.chatOrigin == origin && chatLines.contains(where: { $0.turnID == turnID && $0.pending }) {
                    chatStatus = "Still waiting for Instinct. Your message was sent once."
                }
            } catch {
                guard self.chatOrigin == origin else { return }
                chatStatus = "Could not reach Instinct. Your message was not retried."
            }
        }
    }

    private func apply(_ turn: ChatTurn, origin: String) {
        guard chatOrigin == origin else { return }
        guard let index = chatLines.firstIndex(where: { !$0.isUser && $0.turnID == turn.id }) else { return }
        if let reply = turn.reply {
            chatLines[index].text = reply
            chatLines[index].pending = false
            chatStatus = "Instinct replied"
        } else if turn.state == "uncertain" {
            chatLines[index].text = "Delivery status is uncertain. Check Instinct before sending again."
            chatLines[index].pending = false
            chatStatus = "Check the Instinct conversation before retrying."
        }
        persistChat(origin: origin)
    }

    private func persistChat(origin: String) {
        guard let data = try? JSONEncoder().encode(chatLines) else { return }
        UserDefaults.standard.set(data, forKey: "mairon.chat.\(origin)")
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
        InstinctMessageHandoff.url(contact: instinctContact, message: chatDraft)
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
