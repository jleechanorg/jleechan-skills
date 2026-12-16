import Foundation
import MaironCore
import SwiftUI
#if os(iOS)
import UIKit
import UserNotifications
#endif

@main
struct MaironApp: App {
    @StateObject private var reviews = FixtureReviews()
    @StateObject private var attention = AttentionApplicationState()
    #if os(iOS)
    @UIApplicationDelegateAdaptor(AttentionNotificationDelegate.self) private var attentionDelegate
    #endif

    var body: some Scene {
        WindowGroup("Mairon") {
            Group {
                if ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] == nil {
                    ConversationWorkspace()
                } else {
                    ReviewWorkspace(reviews: reviews)
                }
            }
            .environmentObject(attention)
            .safeAreaInset(edge: .top, spacing: 0) {
                if !attention.tapStatus.isEmpty {
                    Text(attention.tapStatus)
                        .font(.caption)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 16).padding(.vertical, 10)
                        .background(.thinMaterial)
                        .accessibilityIdentifier("attention-tap-status")
                }
            }
            #if os(iOS)
            .onAppear { attentionDelegate.attach(attention) }
            #endif
        }
    }
}

#if os(iOS)
@MainActor
private final class AttentionNotificationDelegate: NSObject, UIApplicationDelegate {
    weak var attention: AttentionApplicationState?
    private var pendingResponses: [UUID] = []

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        if !AttentionApplicationState.isFixtureEnvironment {
            UNUserNotificationCenter.current().delegate = self
        }
        #if MAIRON_UI_TEST_FIXTURES
        if AttentionApplicationState.isFixtureEnvironment,
           let rawID = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_COLD_TAP_ID"],
           let opaqueID = UUID(uuidString: rawID) {
            pendingResponses.append(opaqueID)
        }
        #endif
        return true
    }

    func attach(_ attention: AttentionApplicationState) {
        self.attention = attention
        let pending = pendingResponses
        pendingResponses.removeAll()
        for opaqueID in pending {
            Task { await attention.openNotification(opaqueID) }
        }
    }

}

extension AttentionNotificationDelegate: UNUserNotificationCenterDelegate {
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        let opaqueID = (notification.request.content.userInfo["mairon_id"] as? String)
            .flatMap(UUID.init(uuidString:))
        Task { @MainActor [weak self] in
            guard let self, let opaqueID, let attention = self.attention,
                  await attention.shouldPresentLocalNotification(opaqueID) else {
                completionHandler([])
                return
            }
            completionHandler([.banner, .list])
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        let opaqueID = (response.notification.request.content.userInfo["mairon_id"] as? String)
            .flatMap(UUID.init(uuidString:))
        Task { @MainActor [weak self] in
            if let opaqueID {
                if let attention = self?.attention {
                    await attention.openNotification(opaqueID)
                } else {
                    self?.pendingResponses.append(opaqueID)
                }
            }
        }
        completionHandler()
    }
}
#endif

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
    @EnvironmentObject private var attention: AttentionApplicationState
    @StateObject private var threadSyncOwner = ThreadSyncWorkspaceOwner()
    private enum SupervisorQueueState: Equatable {
        case loading
        case refreshing
        case stale
        case offline
        case verifiedEmpty
        case loaded
    }

    private enum ReviewSnapshotState: Equatable {
        case loading
        case refreshing
        case stale
        case offline
        case loaded
    }

    private enum MainTab: Hashable { case chat, queue, cards, history }
    private struct DecisionDestination: Hashable, Identifiable {
        let workflow: String
        let repository: String
        let number: Int
        let head: String
        var id: String { "\(workflow)|\(repository)|\(number)|\(head)" }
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
    @State private var reviewSnapshotState: ReviewSnapshotState = .loading
    @State private var hasReviewSnapshot = false
    @State private var workReloadID = UUID()
    @State private var startedWork = false
    /// UI-test only: loads fixed Queue, Cards and History data instead of the paired services.
    private static let uiFixtureState = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_STATE"]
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
    @State private var selectedTab = MainTab.chat
    @State private var pendingDecisionDestination: DecisionDestination?
    @State private var visibleDecisionTargets = Set<AttentionDecisionIdentity>()
    @State private var visibleDecisionRowIDs = Set<String>()
    #if MAIRON_UI_TEST_FIXTURES
    @State private var attentionFixtureThreadState = "idle"
    #endif
    private enum InfoSheet: String, Identifiable {
        case settings, buildInfo
        var id: Self { self }
    }
    @State private var infoSheet: InfoSheet?

    var body: some View {
        if ProcessInfo.processInfo.environment["MAIRON_FIXTURE_SCENARIO"] != nil {
            fixtureChat
        } else {
            TabView(selection: $selectedTab) {
                LaneThreads(isVisible: selectedTab == .chat, threadSyncOwner: threadSyncOwner) { option in
                    switch option {
                    case .settings: infoSheet = .settings
                    case .buildInfo: infoSheet = .buildInfo
                    }
                }
                    .tabItem {
                        Label("Chat", systemImage: "bubble.left.and.bubble.right")
                            .accessibilityValue("\(attention.summary?.badge ?? 0) unread")
                    }
                    .tag(MainTab.chat)
                    .badge(attention.summary?.badge ?? 0)
                NavigationStack {
                    List {
                        #if MAIRON_UI_TEST_FIXTURES
                        if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_IMMEDIATE_PRESENT"] == "1" {
                            Section("Local notification presentation fixture · no OS calls") {
                                Text(attention.fixturePresentationResult)
                                    .accessibilityIdentifier("attention-fixture-presentation-result")
                            }
                        }
                        #endif
                        Section {
                            HStack(spacing: 16) {
                                metric(confirmedWorkCount(active.count), "Running", "waveform.path.ecg")
                                Divider()
                                metric(confirmedWorkCount(queued.count), "Queued", "clock")
                                Divider()
                                NavigationLink {
                                    trackedWorkList
                                } label: {
                                    metric(confirmedWorkCount(ordered.count), "Tracked", "tray.full", showsDisclosure: true)
                                }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("tracked-work-tile")
                                .accessibilityLabel(trackedWorkTileLabel)
                                .accessibilityHint("Opens the supervisor-tracked records returned by the configured supervisor.")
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
                        #if MAIRON_UI_TEST_FIXTURES
                        if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_DELAYED"] == "1" {
                            Section("Local attention fixture · no remote actions") {
                                Text(attentionFixtureThreadState)
                                    .accessibilityIdentifier("attention-fixture-thread-state")
                                Button("Release synthetic reply") {
                                    LaneThreads.releaseAttentionFixtureReply()
                                }
                                .accessibilityIdentifier("attention-fixture-release")
                            }
                        }
                        #endif
                        Section { connectionFooter.font(.footnote).foregroundStyle(.secondary) }
                    }
                    .navigationTitle("Queue")
                    .toolbar {
                        Button("Refresh", systemImage: "arrow.clockwise") { refreshAll() }.disabled(!startedWork)
                        Button("New task", systemImage: "plus.circle.fill") { taskFormOpen = true }
                            .accessibilityIdentifier("new-work")
                        Button("Settings", systemImage: "gearshape") { infoSheet = .settings }
                            .accessibilityIdentifier("connection-settings")
                    }
                    .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
                    .navigationDestination(item: $pendingDecisionDestination) { target in
                        if let card = cards.first(where: {
                            $0.workflow == target.workflow && $0.repository == target.repository
                                && $0.number == target.number && $0.head == target.head
                        }) {
                            reviewDetail(card)
                        } else {
                            ContentUnavailableView("Decision unavailable", systemImage: "checkmark.seal",
                                                   description: Text("Refresh the queue to verify this decision."))
                        }
                    }
                    .sheet(isPresented: $taskFormOpen) {
                        NavigationStack {
                            workForm
                                .toolbar { Button("Done") { taskFormOpen = false } }
                        }
                    }
                }
                .tabItem { Label("Queue", systemImage: "tray.full") }
                .tag(MainTab.queue)
                NavigationStack {
                    List {
                        #if MAIRON_UI_TEST_FIXTURES
                        if Self.uiFixtureState == "decision-queue" { DecisionQueueFixtureSection() }
                        #endif
                        Section("Pull requests") {
                            if let status = reviewStateMessage(empty: cards.isEmpty, surface: "review cards") {
                                Text(status).accessibilityIdentifier("cards-load-status")
                            }
                            cardRows(cards)
                        }
                    }
                    .navigationTitle("Cards")
                    .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
                }
                .tabItem { Label("Cards", systemImage: "rectangle.stack") }
                .tag(MainTab.cards)
                NavigationStack {
                    List {
                        Section("Review decisions") {
                            if let status = reviewStateMessage(empty: records.isEmpty, surface: "recorded review decisions") {
                                Text(status).accessibilityIdentifier("review-history-status")
                            }
                            ForEach(Array(records.enumerated()), id: \.offset) { _, record in
                                NavigationLink {
                                    recordedReviewDetail(record)
                                } label: {
                                    VStack(alignment: .leading, spacing: 6) {
                                        Text("\(record.repository) #\(record.number)").font(.headline)
                                        Text(record.action == "approve" ? "Approved" : "Changes requested")
                                        Text(record.head).font(.caption.monospaced()).textSelection(.enabled)
                                        Text(Date(timeIntervalSince1970: Double(record.at)), style: .date)
                                            .foregroundStyle(.secondary).font(.caption)
                                    }
                                }
                                .accessibilityIdentifier("review-history-row-\(record.repository)#\(record.number)@\(record.head)")
                            }
                        }
                        Section("Past supervisor-tracked work") {
                            if let status = pastWorkStateMessage { Text(status).accessibilityIdentifier("work-history-status") }
                            workRows(ordered.filter { !isActive($0) && $0.status != "queued" })
                        }
                    }
                    .navigationTitle("History")
                    .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
                }
                .tabItem { Label("History", systemImage: "clock.arrow.circlepath") }
                .tag(MainTab.history)
            }
            .tint(Color(red: 0.015, green: 0.50, blue: 0.48))
            .onChange(of: attention.pendingDestination) { _, destination in
                guard let destination else { return }
                switch destination {
                case .chat: selectedTab = .chat
                case .queue(let workflow, let repository, let number, let head):
                    selectedTab = .queue
                    pendingDecisionDestination = DecisionDestination(workflow: workflow, repository: repository,
                                                                     number: number, head: head)
                    attention.consumeDestination()
                }
            }
            .onAppear { updateNotificationPresentationContext() }
            .onChange(of: selectedTab) { _, _ in updateNotificationPresentationContext() }
            .sheet(item: $infoSheet) { sheet in
                switch sheet {
                case .settings: settings
                case .buildInfo: buildInfo
                }
            }
            .task {
                if let state = Self.uiFixtureState {
                    applyUIFixture(state)
                    if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION"] == "1" {
                        let binding = UUID(uuidString: ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_BINDING"]
                                           ?? "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
                        if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_FRESH_DECISION"] == "1",
                           let binding {
                            await attention.activate(binding: binding)
                            _ = await attention.reconcile(binding: binding, decisions: [])
                        }
                        await updateAttentionDecisions(binding: binding)
                    }
                    startedWork = true
                    return
                }
                if !(await importPairing()) { resumeLiveWork() }
                startedWork = true
                if let bridge = InstinctChatClient.paired() { Task { try? await bridge.ping() } }
                if let pairing = InstinctChatClient.paired()?.currentReplyPairing.flatMap(UUID.init(uuidString:)) {
                    await attention.activate(binding: pairing)
                }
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
                updateNotificationPresentationContext()
                guard phase == .active, startedWork else { return }
                refreshAll()
                if let binding = InstinctChatClient.paired()?.currentReplyPairing.flatMap(UUID.init(uuidString:)) {
                    Task { await attention.refreshAuthorization(binding: binding) }
                }
            }
            .onChange(of: attention.verificationToken) { _, _ in refreshAll() }
            #if MAIRON_UI_TEST_FIXTURES
            .onReceive(NotificationCenter.default.publisher(for: Notification.Name("Mairon.Attention.UIFixture.ThreadState"))) { notification in
                guard ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_DELAYED"] == "1" else { return }
                attentionFixtureThreadState = notification.object as? String ?? "unknown"
            }
            #endif
        }
    }

    private var catchUp: some View {
        let brief = MorningBrief.build(
            jobs: supervisorJobs,
            cards: cards,
            history: records,
            workState: morningBriefWorkState,
            reviewState: morningBriefReviewState,
            workSince: Int64(lastSeenWork),
            decisionsSince: Int64(lastSeenReviews)
        )
        return List {
            Section("Needs you") {
                Text(morningBriefNotice(brief.needsYou, source: "review", empty: "No explicit human decisions were waiting on the last successful refresh."))
                    .font(.footnote).foregroundStyle(.secondary)
                ForEach(brief.needsYou.rows) { row in
                    if let card = cards.first(where: { $0.id == row.id }) {
                        NavigationLink { reviewDetail(card) } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(row.title).font(.headline)
                                Text(row.detail).font(.caption).foregroundStyle(.secondary)
                                Text(row.evidenceNote ?? "").font(.caption2).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                if brief.needsYou.additionalCount > 0 {
                    Text("And \(brief.needsYou.additionalCount) more explicit decision requests in Cards.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Section("Work completed") {
                Text(morningBriefNotice(brief.completedWork, source: "supervisor", empty: "No completed supervisor work was reported since your last review."))
                    .font(.footnote).foregroundStyle(.secondary)
                ForEach(brief.completedWork.rows) { row in
                    if let job = supervisorJobs.first(where: { $0.id == row.id }) {
                        NavigationLink { workExchange(job) } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(row.title).font(.headline).lineLimit(3)
                                Text(row.detail).font(.caption).foregroundStyle(.secondary)
                                Text(row.evidenceNote ?? "").font(.caption2).foregroundStyle(.secondary)
                                Text(Date(timeIntervalSince1970: Double(row.timestamp)).formatted(date: .abbreviated, time: .shortened))
                                    .font(.caption2).foregroundStyle(.tertiary)
                            }
                        }
                    }
                }
                if brief.completedWork.additionalCount > 0 {
                    Text("And \(brief.completedWork.additionalCount) more completed supervisor records in History.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if queueState == .loaded, !brief.completedWork.rows.isEmpty {
                    Button("Mark completed work as read") {
                        let completed = supervisorJobs.filter { $0.status == "complete" }
                        if let newest = completed.map(\.updatedAt).max() { lastSeenWork = Int(newest) }
                    }
                }
            }
            Section("Decisions made") {
                Text(morningBriefNotice(brief.decisionsMade, source: "review", empty: "No locally recorded review decisions were made since your last review."))
                    .font(.footnote).foregroundStyle(.secondary)
                ForEach(brief.decisionsMade.rows) { row in
                    if let record = records.first(where: { "\($0.repository)#\($0.number)@\($0.head)#\($0.at)" == row.id }) {
                        NavigationLink { recordedReviewDetail(record) } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(row.title).font(.headline)
                                Text(row.detail).font(.caption).foregroundStyle(.secondary)
                                Text(row.evidenceNote ?? "").font(.caption2).foregroundStyle(.secondary)
                                Text(Date(timeIntervalSince1970: Double(row.timestamp)).formatted(date: .abbreviated, time: .shortened))
                                    .font(.caption2).foregroundStyle(.tertiary)
                            }
                        }
                    }
                }
                if brief.decisionsMade.additionalCount > 0 {
                    Text("And \(brief.decisionsMade.additionalCount) more locally recorded decisions in History.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if reviewSnapshotState == .loaded, !brief.decisionsMade.rows.isEmpty {
                    Button("Mark recorded decisions as read") {
                        if let newest = records.map(\.at).max() { lastSeenReviews = newest }
                    }
                }
            }
        }
        .navigationTitle("Catch up")
        .refreshable { if startedWork { await loadReviews(); refreshLiveWork() } }
    }

    private var morningBriefWorkState: MorningBriefSourceState {
        switch queueState {
        case .loading: .loading
        case .refreshing: .refreshing
        case .stale: .stale
        case .offline: .unavailable
        case .verifiedEmpty, .loaded: .current
        }
    }

    private var morningBriefReviewState: MorningBriefSourceState {
        switch reviewSnapshotState {
        case .loading: .loading
        case .refreshing: .refreshing
        case .stale: .stale
        case .offline: .unavailable
        case .loaded: .current
        }
    }

    private func morningBriefNotice(_ section: MorningBriefSection, source: String, empty: String) -> String {
        switch section.state {
        case .loading: "Loading \(source) information. No empty result is confirmed yet."
        case .refreshing: "Refreshing \(source) information. Showing the last confirmed records."
        case .stale: "\(source.capitalized) information is stale. Showing only the last confirmed records."
        case .unavailable: "\(source.capitalized) information is unavailable. No current result can be confirmed."
        case .empty: empty
        case .current: "\(section.rows.count + section.additionalCount) item(s) in the latest confirmed \(source) snapshot."
        }
    }

    @State private var cards: [LiveCard] = []
    @State private var records: [RecordedReview] = []
    @State private var reviewNotice: String? = "Checking for decisions…"
    @State private var reviewOrigin = ""
    @State private var reloadID = UUID()
    @State private var deciding = false
    @State private var decidingID = ""
    @State private var decisionNotice = ""
    @AppStorage("mairon.lastSeenCompletedByOrigin") private var seenData = Data()
    private var lastSeenWork: Int {
        get { (try? JSONDecoder().decode([String:Int].self, from: seenData))?[supervisorEndpoint] ?? 0 }
        nonmutating set {
            var seen = (try? JSONDecoder().decode([String:Int].self, from: seenData)) ?? [:]
            seen[supervisorEndpoint] = newValue
            if let bytes = try? JSONEncoder().encode(seen) { seenData = bytes }
        }
    }
    @AppStorage("mairon.lastSeenReviewsByOrigin") private var reviewSeenData = Data()
    private var lastSeenReviews: Int {
        get { (try? JSONDecoder().decode([String:Int].self, from: reviewSeenData))?[reviewOrigin] ?? 0 }
        nonmutating set {
            var seen = (try? JSONDecoder().decode([String:Int].self, from: reviewSeenData)) ?? [:]
            seen[reviewOrigin] = newValue
            if let bytes = try? JSONEncoder().encode(seen) { reviewSeenData = bytes }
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

    private var trackedWorkTileLabel: String {
        switch queueState {
        case .loading: return "Tracked work. Loading supervisor records."
        case .refreshing: return "Tracked work. Refreshing supervisor records; last confirmed count is \(ordered.count)."
        case .stale: return "Tracked work. Showing \(ordered.count) last confirmed supervisor records; refresh failed."
        case .offline: return "Tracked work. Supervisor record count unavailable offline."
        case .verifiedEmpty: return "Tracked work. No records returned by the last successful supervisor refresh."
        case .loaded: return "Tracked work. \(ordered.count) records returned by the supervisor."
        }
    }

    private var trackedWorkList: some View {
        List {
            Section {
                Text(trackedWorkListStatus)
                    .accessibilityIdentifier("tracked-work-status")
                Button("Refresh tracked work", systemImage: "arrow.clockwise") {
                    refreshLiveWork()
                }
                .accessibilityIdentifier("refresh-tracked-work")
                .disabled(!startedWork || queueState == .loading || queueState == .refreshing)
            } header: {
                Text("Supervisor-tracked records")
            } footer: {
                Text("These records were returned by the configured Supervisor. This list does not represent other work.")
            }
            Section("Supervisor-tracked work") {
                workRows(ordered)
            }
        }
        .accessibilityIdentifier("tracked-work-list")
        .navigationTitle("Tracked work")
        .refreshable { if startedWork { refreshLiveWork() } }
    }

    private var trackedWorkListStatus: String {
        switch queueState {
        case .loading: return "Loading supervisor-tracked records…"
        case .refreshing: return "Refreshing supervisor-tracked records. Showing the last confirmed list with \(ordered.count) records."
        case .stale: return "Refresh failed. Showing the last confirmed supervisor-tracked list with \(ordered.count) records."
        case .offline: return "Supervisor is offline. Tracked records are unavailable."
        case .verifiedEmpty: return "No supervisor-tracked records were returned by the last successful refresh."
        case .loaded:
            let noun = ordered.count == 1 ? "record" : "records"
            return "Showing \(ordered.count) supervisor-tracked \(noun) from the last successful refresh."
        }
    }

    private var pastWorkStateMessage: String? {
        let past = ordered.filter { !isActive($0) && $0.status != "queued" }
        switch queueState {
        case .loading: return "Loading supervisor-tracked history…"
        case .refreshing: return "Refreshing supervisor-tracked history. Showing the last confirmed records."
        case .stale: return "Refresh failed. Showing last confirmed supervisor-tracked history."
        case .offline: return "Supervisor is offline. Tracked work history is unavailable."
        case .verifiedEmpty: return "No supervisor-tracked records were returned by the last successful refresh."
        case .loaded:
            return past.isEmpty ? "No completed supervisor-tracked work in the last successful refresh." : "Showing completed supervisor-tracked work from the last successful refresh."
        }
    }

    private func reviewStateMessage(empty: Bool, surface: String) -> String? {
        switch reviewSnapshotState {
        case .loading: return "Loading \(surface)…"
        case .refreshing: return "Refreshing \(surface)…"
        case .stale: return "Refresh incomplete. Showing the last complete \(surface) snapshot. Decisions are unavailable until refresh succeeds."
        case .offline: return "Current \(surface) are unavailable. " + (reviewNotice ?? "Check the review service.")
        case .loaded:
            return empty
                ? "No \(surface) were returned by the last successful refresh."
                : "Showing \(surface) from the last successful refresh."
        }
    }

    private func recordedReviewDetail(_ record: RecordedReview) -> some View {
        List {
            Section("Recorded decision") {
                Text(record.action == "approve" ? "Approved" : "Changes requested")
                    .font(.headline)
                Text("\(record.repository) #\(record.number)")
                Text(record.head)
                    .font(.caption.monospaced())
                    .textSelection(.enabled)
                    .accessibilityIdentifier("review-history-revision")
                Text(Date(timeIntervalSince1970: Double(record.at)), style: .date)
                    .foregroundStyle(.secondary)
                if let url = recordedPullRequestURL(record) {
                    Link("Open pull request", destination: url)
                }
            }
            Section {
                Text("This record describes a decision for this exact revision. It does not imply that the pull request was merged.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Review history")
    }

    private func recordedPullRequestURL(_ record: RecordedReview) -> URL? {
        guard record.number > 0,
              record.repository.range(of: #"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$"#, options: .regularExpression) != nil
        else { return nil }
        return URL(string: "https://github.com/\(record.repository)/pull/\(record.number)")
    }

    private func confirmedWorkCount(_ count: Int) -> Int? {
        switch queueState {
        case .refreshing, .stale, .loaded, .verifiedEmpty: return count
        case .loading, .offline: return nil
        }
    }

    private func metric(_ count: Int?, _ title: String, _ icon: String, showsDisclosure: Bool = false) -> some View {
        VStack(spacing: 5) {
            HStack(spacing: 4) {
                Image(systemName: icon).foregroundStyle(.teal)
                if showsDisclosure { Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary) }
            }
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

    private func applyUIFixture(_ state: String) {
        let now = Int64(Date().timeIntervalSince1970)
        let first = "3f9c2a7e5b1d4c8a9e0f6b2d7a1c5e8f4b3a9d60"
        let second = "b81e47d0c2a95f3e6d1a7c40e9b5f2380d6c1a74"
        let populated = state == "populated" || state == "stale"
        if populated {
            let work = #"[{"id":"job-running","kind":"check","host":"linux","payload":"Run the review checks","status":"running","updated_at":\#(now)},{"id":"job-queued","kind":"agent","host":"mac","payload":"Analyze the failing build","status":"queued","updated_at":\#(now - 60)},{"id":"job-done","kind":"recovery","host":"linux","payload":"Recover the stalled worker","status":"complete","updated_at":\#(now - 600)}]"#
            supervisorJobs = (try? JSONDecoder().decode([WorkItem].self, from: Data(work.utf8))) ?? []
            let review = #"[{"repository":"example/review","title":"Add the review card","head":"\#(first)","url":"https://github.com/example/review/pull/42","workflow":"Review the exact revision","number":42,"decisions":true,"needsDecision":true,"evidence":["Unit tests passed at this revision"]},{"repository":"example/review","title":"Read only change","head":"\#(second)","url":"https://github.com/example/review/pull/43","workflow":"Informational","number":43,"decisions":false,"needsDecision":false,"evidence":[]}]"#
            cards = (try? JSONDecoder().decode([LiveCard].self, from: Data(review.utf8))) ?? []
            refreshVisibleDecisionTargets()
            let history = #"[{"repository":"example/review","head":"\#(second)","action":"approve","number":41,"at":\#(now - 3600)}]"#
            records = (try? JSONDecoder().decode([RecordedReview].self, from: Data(history.utf8))) ?? []
            hasReviewSnapshot = true
        }
        let isStale = state == "stale"
        let isOffline = state == "offline"
        queueState = isOffline ? .offline : isStale ? .stale : populated ? .loaded : .verifiedEmpty
        reviewSnapshotState = isOffline ? .offline : isStale ? .stale : .loaded
        reviewsFresh = !isOffline && !isStale
        reviewNotice = isOffline ? "Waiting for the paired Mac." : isStale ? "Couldn’t update reviews. Pull down to retry." : nil
        hasReviewSnapshot = populated || state == "empty"
        liveStatus = "Fixture data · local only"
    }

    private func refreshAll() {
        guard Self.uiFixtureState == nil else { return }
        refreshLiveWork()
        Task { await loadReviews() }
    }

    private func loadReviews() async {
        guard Self.uiFixtureState == nil else { return }
        let current = UUID()
        reloadID = current
        reviewSnapshotState = hasReviewSnapshot ? .refreshing : .loading
        reviewsFresh = false
        guard let bridge = InstinctChatClient.paired() else {
            reviewNotice = "Waiting for the paired Mac."
            reviewSnapshotState = hasReviewSnapshot ? .stale : .offline
            if !hasReviewSnapshot {
                cards = []
                records = []
                reviewOrigin = ""
            }
            return
        }
        if bridge.origin != reviewOrigin {
            cards = []
            records = []
            hasReviewSnapshot = false
            reviewSnapshotState = .loading
            reviewOrigin = bridge.origin
        }
        do {
            let snapshot = try await bridge.reviews()
            guard current == reloadID else { return }
            guard snapshot.errors.isEmpty else {
                reviewNotice = snapshot.errors.joined(separator: "\n")
                reviewSnapshotState = hasReviewSnapshot ? .stale : .offline
                await attention.failDecisionTargets(binding: bridge.currentReplyPairing.flatMap(UUID.init(uuidString:)))
                return
            }
            cards = snapshot.cards
            refreshVisibleDecisionTargets()
            records = snapshot.history
            reviewNotice = nil
            hasReviewSnapshot = true
            reviewSnapshotState = .loaded
            reviewsFresh = true
            await updateAttentionDecisions(binding: bridge.currentReplyPairing.flatMap(UUID.init(uuidString:)))
        } catch {
            guard current == reloadID else { return }
            reviewNotice = "Couldn’t update reviews. Pull down to retry."
            reviewSnapshotState = hasReviewSnapshot ? .stale : .offline
            await attention.failDecisionTargets(binding: bridge.currentReplyPairing.flatMap(UUID.init(uuidString:)))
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
            .accessibilityIdentifier("review-card-row-\(card.id)")
            .onAppear {
                if card.needsDecision && card.decisions && card.decision == nil {
                    visibleDecisionRowIDs.insert(card.id)
                    refreshVisibleDecisionTargets()
                }
            }
            .onDisappear {
                visibleDecisionRowIDs.remove(card.id)
                refreshVisibleDecisionTargets()
            }
        }
    }

    private func updateNotificationPresentationContext() {
        let active = scenePhase == .active
        attention.updatePresentationForeground(active)
        attention.updateQueueForeground(active && (selectedTab == .queue || selectedTab == .cards))
        if selectedTab != .queue && selectedTab != .cards {
            visibleDecisionRowIDs.removeAll()
            visibleDecisionTargets.removeAll()
            attention.updateVisibleDecisions([])
        }
    }

    private func refreshVisibleDecisionTargets() {
        visibleDecisionTargets = Set(cards.compactMap { card in
            guard visibleDecisionRowIDs.contains(card.id), card.needsDecision,
                  card.decisions, card.decision == nil else { return nil }
            return AttentionDecisionIdentity(workflow: card.workflow, repository: card.repository,
                                             number: card.number, head: card.head)
        })
        attention.updateVisibleDecisions(visibleDecisionTargets)
    }

    private func updateAttentionDecisions(binding: UUID?) async {
        guard let binding else { return }
        await attention.activate(binding: binding)
        guard reviewSnapshotState == .loaded, reviewsFresh else {
            await attention.failDecisionTargets(binding: binding)
            return
        }
        let current = cards.filter { $0.needsDecision && $0.decisions && $0.decision == nil }
        let decisions = current.map {
            Attention.Decision(workflow: $0.workflow, repository: $0.repository,
                               number: $0.number, head: $0.head, actionable: true)
        }
        let targets = Set(current.map {
            AttentionTapDestination.queue(workflow: $0.workflow, repository: $0.repository,
                                          number: $0.number, head: $0.head)
        })
        let snapshotIdentities = Set(current.map {
            AttentionDecisionIdentity(workflow: $0.workflow, repository: $0.repository,
                                      number: $0.number, head: $0.head)
        })
        let candidates = current.map { card in
            let item = AttentionAlertItem.decision(.init(workflow: card.workflow, repository: card.repository,
                                                         number: card.number, head: card.head))
            return AttentionAlertCandidate(id: AttentionApplicationState.stableAlertID(binding: binding, item: item),
                                           route: "queue", item: item)
        }
        await attention.updateDecisionTargets(targets, binding: binding)
        guard await attention.isActive(binding: binding), reviewSnapshotState == .loaded,
              reviewsFresh, currentDecisionIdentities == snapshotIdentities else { return }
        let persisted = await attention.reconcile(binding: binding, decisions: decisions, candidates: candidates)
        guard persisted else {
            if await attention.isActive(binding: binding), reviewSnapshotState == .loaded,
               reviewsFresh, currentDecisionIdentities == snapshotIdentities {
                await attention.failDecisionTargets(binding: binding)
            }
            return
        }
    }

    private var currentDecisionIdentities: Set<AttentionDecisionIdentity> {
        Set(cards.filter { $0.needsDecision && $0.decisions && $0.decision == nil }.map {
            AttentionDecisionIdentity(workflow: $0.workflow, repository: $0.repository,
                                      number: $0.number, head: $0.head)
        })
    }

    private func reviewDetail(_ card: LiveCard) -> some View {
        List {
            Section {
                Text(card.title).font(.title3.bold())
                if let url = card.pullRequest { Link("\(card.repository) #\(card.number)", destination: url) }
                Text(card.head).font(.caption.monospaced()).textSelection(.enabled)
                    .accessibilityIdentifier("review-card-revision")
                Label(card.workflow, systemImage: "list.bullet.clipboard")
            }
            Section("Evidence") {
                if card.evidence.isEmpty && (card.media ?? []).isEmpty {
                    Text("No evidence was supplied for this revision.").foregroundStyle(.secondary)
                }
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
                if let previous = try await bridge.decide(action, card: card) {
                    let result = previous == .approve ? "Approved" : "Changes requested"
                    decisionNotice = "\(result) previously for \(card.head.prefix(12)). No new decision was recorded."
                } else {
                    decisionNotice = "Recorded for \(card.head.prefix(12))."
                }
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
            .accessibilityIdentifier("tracked-work-row-\(job.id)")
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
                .accessibilityIdentifier("tracked-work-detail-id-\(job.id)")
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
                Section("Notifications") {
                    Toggle("Show badge", isOn: Binding(
                        get: { attention.consent.badgeOptedIn },
                        set: { enabled in Task { await attention.setBadgeOptedIn(enabled) } }
                    ))
                    .accessibilityIdentifier("attention-badge-opt-in")
                    .disabled(!attention.isBound)
                    Toggle("Local alerts", isOn: Binding(
                        get: { attention.consent.alertsOptedIn },
                        set: { enabled in Task { await attention.setAlertsOptedIn(enabled) } }
                    ))
                    .accessibilityIdentifier("attention-alerts-opt-in")
                    .disabled(!attention.isBound)
                    Toggle("Reply alerts", isOn: Binding(
                        get: { attention.consent.replyAlertsOptedIn },
                        set: { enabled in Task { await attention.setReplyAlertsOptedIn(enabled) } }
                    ))
                    .accessibilityIdentifier("attention-reply-alerts-opt-in")
                    .disabled(!attention.isBound || !attention.consent.alertsOptedIn)
                    Toggle("Decision alerts", isOn: Binding(
                        get: { attention.consent.decisionAlertsOptedIn },
                        set: { enabled in Task { await attention.setDecisionAlertsOptedIn(enabled) } }
                    ))
                    .accessibilityIdentifier("attention-decision-alerts-opt-in")
                    .disabled(!attention.isBound || !attention.consent.alertsOptedIn)
                    Text("Mairon asks for system alert permission once after you enable local alerts. Replies and decisions stay on this device.")
                        .font(.caption).foregroundStyle(.secondary)
                    #if os(iOS)
                    if let settingsURL = URL(string: UIApplication.openSettingsURLString) {
                        Link("Open iOS notification settings", destination: settingsURL)
                            .accessibilityIdentifier("attention-system-settings")
                    }
                    #endif
                    if !attention.permissionStatus.isEmpty {
                        Text(attention.permissionStatus).font(.caption)
                            .accessibilityIdentifier("attention-permission-status")
                    }
                    if !attention.status.isEmpty {
                        Text(attention.status).font(.caption).accessibilityIdentifier("attention-status")
                    }
                }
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
            .toolbar { Button("Done") { infoSheet = nil } }
        }
        .onDisappear { bearerDraft = "" }
    }

    private func bundleValue(_ key: String) -> String {
        guard let value = Bundle.main.object(forInfoDictionaryKey: key) as? String, !value.isEmpty else {
            return "Not recorded"
        }
        return value
    }

    private func buildInfoRow(_ label: String, value: String, id: String) -> some View {
        LabeledContent(label, value: value)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(label)
            .accessibilityValue(value)
            .accessibilityIdentifier(id)
    }

    private var buildInfo: some View {
        NavigationStack {
            Form {
                Section("This app") {
                    buildInfoRow("Version", value: bundleValue("CFBundleShortVersionString"), id: "build-info-version")
                    buildInfoRow("Build", value: bundleValue("CFBundleVersion"), id: "build-info-number")
                    buildInfoRow("Build date", value: "Not recorded", id: "build-info-build-date")
                }
                Section {
                    buildInfoRow("Last installed", value: "Unavailable", id: "build-info-last-installed")
                } footer: {
                    Text("The install date isn't available inside Mairon. It isn't the build date or the first time you opened the app.")
                }
            }
            .navigationTitle("Build Info")
            .toolbar { Button("Done") { infoSheet = nil } }
        }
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
        guard Self.uiFixtureState == nil else { return }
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

#if MAIRON_UI_TEST_FIXTURES
private struct DecisionQueueFixtureSection: View {
    var body: some View {
        Section("Needs decision") {
            VStack(alignment: .leading, spacing: 8) {
                Text("Confirm fallback checkout").font(.headline)
                Text("Use the spare checkout or wait?")
                Text("Example assistant").foregroundStyle(.secondary)
                Text("Wait (recommended): No files change")
                Text("Use the spare checkout: Check the isolated checkout")
                Text("If unanswered: Wait without changing files.").foregroundStyle(.secondary)
            }
            .accessibilityIdentifier("decision-queue-fixture-card")
        }
    }
}
#endif
