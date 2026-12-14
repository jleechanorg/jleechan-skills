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
    private enum SupervisorQueueState: Equatable {
        case loading
        case refreshing
        case stale
        case offline
        case verifiedEmpty
        case loaded
    }

    @State private var conversation: Conversation
    @State private var client = InstinctClient()
    @Environment(\.scenePhase) private var scenePhase
    @State private var draft = ""
    @State private var connected: Bool
    @AppStorage("supervisorEndpoint") private var supervisorEndpoint = ""
    @AppStorage("instinctMessagesContact") private var instinctContact = ""
    @AppStorage("mairon.pendingWorkSubmission") private var pendingSubmissionData = ""
    @State private var bearerDraft = ""
    @State private var supervisorJobs: [WorkItem] = []
    @State private var liveStatus = "Set up the private supervisor in Settings."
    @State private var livePayload = ""
    @State private var liveHost = "linux"
    @State private var liveKind = "check"
    @State private var pendingLiveSubmission: PendingWorkSubmission?
    @State private var liveSubmitting = false
    @State private var taskFormOpen = false
    @State private var queueState: SupervisorQueueState = .loading
    @State private var reviewsFresh = false
    @State private var workReloadID = UUID()
    @State private var startedWork = false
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
            TabView {
                NavigationStack {
                    List {
                        Section {
                            HStack(spacing: 16) {
                                metric(confirmedWorkCount(active.count), "Running", "waveform.path.ecg")
                                Divider()
                                metric(confirmedWorkCount(queued.count), "Queued", "clock")
                                Divider()
                                metric(confirmedWorkCount(ordered.count), "Tracked", "tray.full")
                            }.padding(.vertical, 6)
                        }
                        Section("Supervisor-tracked work") {
                            if let queueMessage = queueStateMessage {
                                Text(queueMessage)
                                    .foregroundStyle(queueState == .offline ? .secondary : .primary)
                                    .accessibilityIdentifier("supervisor-queue-state")
                            }
                            if !ordered.isEmpty { workRows(ordered) }
                        }
                        if !awaiting.isEmpty {
                            Section("Needs your decision (\(awaiting.count))") {
                                cardRows(Array(awaiting.prefix(3)))
                                if awaiting.count > 3 {
                                    NavigationLink("All \(awaiting.count) decisions") {
                                        List { cardRows(awaiting) }.navigationTitle("Decisions")
                                    }
                                }
                            }
                        }
                        Section {
                            NavigationLink { catchUp } label: { Label("Catch up", systemImage: "text.badge.star") }
                                .accessibilityIdentifier("catch-up")
                        }
                        Section { connectionFooter.font(.footnote).foregroundStyle(.secondary) }
                    }
                    .navigationTitle("Queue")
                    .toolbar {
                        Button("Refresh", systemImage: "arrow.clockwise") { refreshAll() }.disabled(!startedWork)
                        Button("Settings", systemImage: "gearshape") { settingsOpen = true }
                            .accessibilityIdentifier("connection-settings")
                    }
                    .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
                }
                .tabItem { Label("Queue", systemImage: "tray.full") }
                LaneThreads()
                    .safeAreaInset(edge: .top, spacing: 0) {
                        HStack {
                            Spacer()
                            Button { taskFormOpen = true } label: {
                                Label("Start tracked task", systemImage: "plus.circle.fill")
                            }
                            .accessibilityIdentifier("start-tracked-task")
                        }
                        .padding(.horizontal)
                        .padding(.vertical, 7)
                        .background(.bar)
                    }
                    .sheet(isPresented: $taskFormOpen) {
                        NavigationStack {
                            workForm
                                .toolbar { Button("Done") { taskFormOpen = false } }
                        }
                    }
                    .tabItem { Label("Chat", systemImage: "bubble.left.and.bubble.right") }
                NavigationStack {
                    List {
                        Section("Pull requests") {
                            if cards.isEmpty { Text(reviewNotice ?? "No open pull requests") }
                            cardRows(cards)
                        }
                        Section("Work") { workRows(ordered) }
                    }
                    .navigationTitle("All Cards")
                    .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
                }
                .tabItem { Label("Cards", systemImage: "rectangle.stack") }
                NavigationStack {
                    List {
                        Section("Review decisions") {
                            if records.isEmpty { Text(reviewNotice ?? "No recorded decisions") }
                            ForEach(Array(records.enumerated()), id: \.offset) { _, record in
                                VStack(alignment: .leading, spacing: 6) {
                                    Text("\(record.repository) #\(record.number)").font(.headline)
                                    Text(record.action == "approve" ? "Approved" : "Changes requested")
                                    Text(record.head).font(.caption.monospaced()).textSelection(.enabled)
                                    Text(Date(timeIntervalSince1970: Double(record.at)), style: .date)
                                        .foregroundStyle(.secondary).font(.caption)
                                }
                            }
                        }
                        Section("Past work") { workRows(ordered.filter { !isActive($0) && $0.status != "queued" }) }
                    }
                    .navigationTitle("History")
                    .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
                }
                .tabItem { Label("History", systemImage: "clock.arrow.circlepath") }
            }
            .tint(Color(red: 0.015, green: 0.50, blue: 0.48))
            .sheet(isPresented: $settingsOpen) { settings }
            .task {
                if !(await importPairing()) { resumeLiveWork() }
                startedWork = true
                if let bridge = InstinctChatClient.paired() { Task { try? await bridge.ping() } }
                await loadReviews()
            }
            .onChange(of: supervisorEndpoint) { _, value in
                if loadedOrigin != value {
                    supervisorJobs = []
                    loadedOrigin = ""
                    workReloadID = UUID()
                    queueState = .loading
                }
            }
            .onChange(of: scenePhase) { _, phase in
                if phase == .active && startedWork { refreshAll() }
            }
        }
    }

    private var catchUp: some View {
        List {
            Section("Needs your decision") {
                if awaiting.isEmpty { Text(reviewNotice ?? (reviewsFresh ? "No decisions waiting" : "Waiting for current review state…")) }
                cardRows(awaiting)
            }
            Section("Updates since last review") {
                let updates = ordered.filter { $0.updatedAt > lastSeen }
                if updates.isEmpty {
                    Text(queueStateMessage ?? "No new supervisor-tracked updates.")
                        .foregroundStyle(.secondary)
                }
                workRows(updates)
                if let newest = updates.first {
                    Button("Mark updates as read") { lastSeen = Int(newest.updatedAt) }
                }
            }
        }
        .navigationTitle("Catch up")
        .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
    }

    @State private var cards: [LiveCard] = []
    @State private var records: [RecordedReview] = []
    @State private var reviewNotice: String? = "Checking for decisions…"
    @State private var reviewOrigin = ""
    @State private var reloadID = UUID()
    @State private var deciding = false
    @State private var decidingID = ""
    @State private var decisionNotice = ""
    @AppStorage("mairon.lastSeenByOrigin") private var seenData = Data()
    private var lastSeen: Int {
        get { (try? JSONDecoder().decode([String:Int].self, from: seenData))?[supervisorEndpoint] ?? 0 }
        nonmutating set {
            var seen = (try? JSONDecoder().decode([String:Int].self, from: seenData)) ?? [:]
            seen[supervisorEndpoint] = newValue
            if let bytes = try? JSONEncoder().encode(seen) { seenData = bytes }
        }
    }
    private var ordered: [WorkItem] { supervisorJobs.sorted { $0.updatedAt > $1.updatedAt } }
    private func isActive(_ job: WorkItem) -> Bool { ["claimed", "running", "stop_requested"].contains(job.status) }
    private var active: [WorkItem] { ordered.filter(isActive) }
    private var queued: [WorkItem] { ordered.filter { $0.status == "queued" } }
    private var awaiting: [LiveCard] {
        guard reviewsFresh else { return [] }
        return cards.filter { $0.needsDecision && $0.decisions && $0.decision == nil }
    }

    private var queueStateMessage: String? {
        switch queueState {
        case .loading: return "Loading supervisor-tracked work…"
        case .refreshing: return "Refreshing supervisor-tracked work…"
        case .stale: return "Refresh failed. Showing the last confirmed supervisor-tracked work."
        case .offline: return "Supervisor is offline. Tracked work cannot be refreshed."
        case .verifiedEmpty: return "No supervisor-tracked work was returned by the last successful refresh."
        case .loaded: return nil
        }
    }

    private func confirmedWorkCount(_ count: Int) -> Int? {
        switch queueState {
        case .refreshing, .stale, .loaded, .verifiedEmpty: return count
        case .loading, .offline: return nil
        }
    }

    private func metric(_ count: Int?, _ title: String, _ icon: String) -> some View {
        VStack(spacing: 5) {
            Image(systemName: icon).foregroundStyle(.teal)
            if let count { Text(count, format: .number).font(.title.bold()).monospacedDigit() }
            else { Text("—").font(.title.bold()).monospacedDigit() }
            Text(title).font(.caption).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity)
    }

    private var connectionFooter: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(liveStatus)
            if let reviewNotice { Text(reviewNotice) }
        }
    }

    private func refreshAll() {
        refreshLiveWork()
        Task { await loadReviews() }
    }

    private func loadReviews() async {
        let current = UUID()
        reloadID = current
        reviewsFresh = false
        guard let bridge = InstinctChatClient.paired() else {
            cards = []; records = []; reviewOrigin = ""
            reviewNotice = "Waiting for the paired Mac."
            return
        }
        if bridge.origin != reviewOrigin { cards = []; records = []; reviewOrigin = bridge.origin }
        do {
            let snapshot = try await bridge.reviews()
            guard current == reloadID else { return }
            cards = snapshot.cards
            records = snapshot.history
            reviewNotice = snapshot.errors.isEmpty ? nil : snapshot.errors.joined(separator: "\n")
            reviewsFresh = snapshot.errors.isEmpty
        } catch {
            guard current == reloadID else { return }
            reviewNotice = "Couldn’t update reviews. Pull down to retry."
        }
    }

    private func cardRows(_ items: [LiveCard]) -> some View {
        ForEach(items) { card in
            NavigationLink {
                reviewDetail(card)
            } label: {
                VStack(alignment: .leading, spacing: 5) {
                    Text("\(card.repository)  #\(card.number)").font(.caption).foregroundStyle(.secondary)
                    Text(card.title).font(.headline).lineLimit(3)
                    Text(card.decision ?? (card.needsDecision ? "Decision requested" : "Read only"))
                        .font(.caption.weight(.medium)).foregroundStyle(.teal)
                }.padding(.vertical, 5)
            }
        }
    }

    private func reviewDetail(_ card: LiveCard) -> some View {
        List {
            Section {
                Text(card.title).font(.title3.bold())
                if let url = card.pullRequest { Link("\(card.repository) #\(card.number)", destination: url) }
                Text(card.head).font(.caption.monospaced()).textSelection(.enabled)
                Label(card.workflow, systemImage: "list.bullet.clipboard")
            }
            Section("Evidence") {
                ForEach(Array(card.evidence.enumerated()), id: \.offset) { _, item in
                    Text(item).font(.callout).textSelection(.enabled)
                }
                ForEach(Array((card.media ?? []).enumerated()), id: \.offset) { _, group in
                    ThreadMedia(lane: group.lane, turnID: group.turnID, attachments: group.attachments)
                }
            }
            Section {
                if let current = cards.first(where: { $0.id == card.id }),
                   reviewsFresh, current.needsDecision, current.decisions, current.decision == nil {
                    Button("Approve this revision") { decide(.approve, card) }.disabled(deciding)
                    Button("Request changes") { decide(.requestChanges, card) }.disabled(deciding)
                } else { Text("No decision available for this revision.") }
                if decidingID == card.id && !decisionNotice.isEmpty { Text(decisionNotice).foregroundStyle(.secondary) }
            } header: { Text("Decision") }
              footer: { Text("Recorded on the paired Mac for this commit only. This does not merge or post to GitHub.") }
        }.navigationTitle("Review").onAppear { decisionNotice = "" }
    }

    private func decide(_ action: DecisionAction, _ card: LiveCard) {
        guard reviewsFresh, card.needsDecision, card.decisions, card.decision == nil,
              !deciding, let bridge = InstinctChatClient.paired(), bridge.origin == reviewOrigin else { return }
        deciding = true
        decidingID = card.id
        Task {
            defer { deciding = false }
            do {
                try await bridge.decide(action, card: card)
                decisionNotice = "Recorded for \(card.head.prefix(12))."
            } catch InstinctClientError.server(409) {
                decisionNotice = "Revision changed. Review the updated card."
            } catch { decisionNotice = "Couldn’t confirm this decision. Check History before retrying." }
            await loadReviews()
        }
    }

    private func workRows(_ jobs: [WorkItem]) -> some View {
        ForEach(jobs) { job in
            NavigationLink { List { workExchange(job) }.navigationTitle("Work details") } label: {
                VStack(alignment: .leading, spacing: 5) {
                    Text("\(job.host.capitalized) · \(job.kind.capitalized)").font(.caption.bold()).foregroundStyle(.secondary)
                    Text(job.payload).lineLimit(2)
                    Text(job.displayStatus.capitalized).font(.caption).foregroundStyle(.teal)
                }.padding(.vertical, 4)
            }
        }
    }

    private var workForm: some View {
        Form {
            Section("New task") {
                Picker("Worker", selection: $liveHost) {
                    Text("Linux").tag("linux")
                    Text("Mac").tag("mac")
                }
                .disabled(liveSubmitting || pendingLiveSubmission != nil)
                Picker("Action", selection: $liveKind) {
                    Text("Check").tag("check")
                    Text("Recovery").tag("recovery")
                    Text("Agent analysis").tag("agent")
                }
                .disabled(liveSubmitting || pendingLiveSubmission != nil)
                TextField("Describe the work", text: $livePayload, axis: .vertical)
                    .accessibilityIdentifier("supervisor-goal")
                    .disabled(liveSubmitting || pendingLiveSubmission != nil)
                Button(pendingLiveSubmission == nil ? "Start task" : "Retry saved task", action: submitLiveWork)
                    .accessibilityIdentifier("supervisor-submit")
                    .disabled(liveSubmitting || livePayload.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            Text(liveStatus).font(.footnote).accessibilityIdentifier("supervisor-submit-status")
        }.navigationTitle("Start tracked task")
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
            loadedOrigin = ""
            supervisorEndpoint = origin
            instinctContact = pair.contact
            liveStatus = "Checking the private supervisor…"
            let jobs = await pair.check(using: InstinctClient(endpoint: pair.endpoint),
                                        result: directory.appendingPathComponent("mairon-pair-result.json"))
            guard supervisorEndpoint == origin else { return true }
            if let jobs {
                loadedOrigin = origin
                supervisorJobs = jobs
                queueState = jobs.isEmpty ? .verifiedEmpty : .loaded
                liveStatus = "Connected · " + workSummary(jobs)
            } else {
                queueState = .offline
                liveStatus = "Paired. Check Tailscale, then refresh work."
            }
        } catch {
            queueState = .offline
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
            Label("\(job.host.capitalized) · \(job.kind.capitalized)", systemImage: "terminal")
                .font(.caption.weight(.semibold)).foregroundStyle(.teal)
            Text(job.payload).textSelection(.enabled)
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
            if let link = InstinctMessageHandoff.url(contact: instinctContact, message: "What is the status of work \(job.id)?", id: job.id) {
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
            liveStatus = "Waiting for the paired supervisor."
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
                queueState = .loaded
                liveStatus = "Supervisor accepted the request."
                taskFormOpen = false
            } catch {
                if pendingLiveSubmission?.id == submission.id {
                    queueState = loadedOrigin == submission.endpoint ? .stale : .offline
                    liveStatus = "Request remains saved for retry. \(errorMessage(error))"
                }
            }
        }
    }

    private func refreshLiveWork() {
        let origin = supervisorEndpoint
        guard let client = configuredClient() else {
            workReloadID = UUID()
            queueState = .offline
            return
        }
        let current = UUID()
        workReloadID = current
        queueState = loadedOrigin == origin ? .refreshing : .loading
        Task {
            do {
                guard let jobs = try await client.send(.list()).jobs else { throw InstinctClientError.invalidResponse }
                guard current == workReloadID, origin == supervisorEndpoint else { return }
                loadedOrigin = origin
                supervisorJobs = jobs
                queueState = jobs.isEmpty ? .verifiedEmpty : .loaded
                if let pending = pendingLiveSubmission,
                   let job = supervisorJobs.first(where: { pending.matches($0, at: origin) }) {
                    pendingLiveSubmission = nil
                    pendingSubmissionData = ""
                    if livePayload == pending.payload { livePayload = "" }
                    liveStatus = "Supervisor acceptance confirmed for \(job.id)."
                    return
                }
                liveStatus = "Work list refreshed. " + workSummary(jobs)
            } catch {
                guard current == workReloadID, origin == supervisorEndpoint else { return }
                queueState = loadedOrigin == origin ? .stale : .offline
                liveStatus = errorMessage(error)
            }
        }
    }

    private func stopLiveWork(_ id: String) {
        let origin = supervisorEndpoint
        guard loadedOrigin == origin, let client = configuredClient() else { return }
        Task {
            do {
                _ = try await client.send(.stop(id: id))
                guard origin == supervisorEndpoint else { return }
                queueState = .stale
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
