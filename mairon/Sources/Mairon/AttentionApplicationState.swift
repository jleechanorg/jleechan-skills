import Foundation
import MaironCore
import SwiftUI
import CryptoKit

@MainActor
final class AttentionApplicationState: ObservableObject {
    @Published private(set) var summary: AttentionSummary?
    @Published private(set) var consent = AttentionConsent()
    @Published private(set) var pendingDestination: AttentionTapDestination?
    @Published private(set) var status = ""
    @Published private(set) var tapStatus = ""
    @Published private(set) var permissionStatus = ""
    @Published private(set) var fixturePresentationResult = "not scheduled"
    @Published private(set) var verificationToken = 0
    var isBound: Bool { binding != nil && coordinator != nil }

    private let platform: any AttentionPlatformDriving
    private var fixturePlatform: AttentionFixturePlatform?
    private let consentStore: UserDefaultsAttentionConsentStore
    private let tapRouter: IOSAttentionTapRouter
    private let fixtureDirectory: URL?
    private var coordinator: AttentionCoordinator?
    private var binding: UUID?
    private var pendingOpaqueID: UUID?
    private var chatTargetsReady = false
    private var decisionTargetsReady = false
    private var visibleAttentionReplies = Set<AttentionReplyIdentity>()
    private var visibleAttentionDecisions = Set<AttentionDecisionIdentity>()
    private var isForeground = false
    private var queueIsForeground = false
    private var activationInProgress = false
    private var activationComplete = false
    private var activationGeneration: UInt64 = 0
    private var activationTask: Task<AttentionSummary, Swift.Error>?
    private var activationTaskBinding: UUID?

    init() {
        if Self.isFixtureEnvironment {
            let defaults = UserDefaults(suiteName: "Mairon.Attention.UIFixture.\(UUID().uuidString)")!
            consentStore = UserDefaultsAttentionConsentStore(defaults: defaults)
            tapRouter = IOSAttentionTapRouter(defaults: defaults, persistent: false)
            fixtureDirectory = FileManager.default.temporaryDirectory
                .appending(path: "MaironAttentionFixture/\(UUID().uuidString)", directoryHint: .isDirectory)
            if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_ALERTS"] == "1",
               let binding = UUID(uuidString: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa") {
                consentStore.save(AttentionConsent(alertsOptedIn: true, replyAlertsOptedIn: true,
                                                   decisionAlertsOptedIn: true, badgeOptedIn: true,
                                                   permissionRequested: true), binding: binding)
            }
            let fixturePlatform = AttentionFixturePlatform()
            self.fixturePlatform = fixturePlatform
            platform = fixturePlatform
        } else {
            consentStore = UserDefaultsAttentionConsentStore()
            tapRouter = IOSAttentionTapRouter(defaults: .standard, persistent: true)
            fixtureDirectory = nil
            #if os(iOS)
            platform = AttentionSystemNotificationAdapter()
            #else
            platform = AttentionNoopPlatform()
            #endif
        }
    }

    static var isFixtureEnvironment: Bool {
        let environment = ProcessInfo.processInfo.environment
        return environment["MAIRON_UI_FIXTURE_ATTENTION"] == "1"
            || environment["MAIRON_UI_FIXTURE_LANES"] != nil
            || environment["MAIRON_UI_FIXTURE_STATE"] != nil
            || environment["MAIRON_FIXTURE_SCENARIO"] != nil
    }

    static func stableAlertID(binding: UUID, item: AttentionAlertItem) -> UUID {
        let identity: String
        switch item {
        case .reply(let value):
            identity = "reply|\(value.route)|\(value.guid ?? "")|\(value.turn ?? "")"
        case .decision(let value):
            identity = "decision|\(value.workflow)|\(value.repository)|\(value.number)|\(value.head)"
        }
        var bytes = Array(SHA256.hash(data: Data("\(binding.uuidString)|\(identity)".utf8)).prefix(16))
        bytes[6] = (bytes[6] & 0x0f) | 0x50
        bytes[8] = (bytes[8] & 0x3f) | 0x80
        return UUID(uuid: (bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
                           bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]))
    }

    func activate(binding newBinding: UUID) async {
        if let fixturePlatform {
            await fixturePlatform.setPresentationProbe { [weak self] opaqueID in
                await self?.shouldPresentLocalNotification(opaqueID) ?? false
            }
        }
        if binding != newBinding || coordinator == nil {
            activationGeneration &+= 1
            activationTask?.cancel()
            activationTask = nil
            activationTaskBinding = nil
            activationInProgress = false
            let oldBinding = binding
            let oldCoordinator = coordinator
            binding = newBinding
            summary = nil
            consent = consentStore.load(binding: newBinding)
            chatTargetsReady = false
            decisionTargetsReady = false
            visibleAttentionReplies.removeAll()
            visibleAttentionDecisions.removeAll()
            activationComplete = false
            let directory = fixtureDirectory?.appending(path: newBinding.uuidString, directoryHint: .isDirectory)
                ?? URL.applicationSupportDirectory.appending(path: "Mairon/Attention/\(newBinding.uuidString)",
                                                              directoryHint: .isDirectory)
            coordinator = AttentionCoordinator(binding: newBinding, indexStore: AttentionDeviceStore(directory: directory),
                                               platform: platform, consent: consentStore, tapResolver: tapRouter)
            pendingDestination = nil
            if let oldBinding, oldBinding != newBinding {
                await oldCoordinator?.deactivate(binding: oldBinding)
                await tapRouter.deactivate(binding: oldBinding)
            }
            await tapRouter.activate(binding: newBinding)
        }
        guard !activationComplete, let next = coordinator else { return }
        let attempt = activationGeneration
        let task: Task<AttentionSummary, Swift.Error>
        if let inFlight = activationTask, activationTaskBinding == newBinding {
            task = inFlight
        } else {
            activationInProgress = true
            task = Task { try await next.activate() }
            activationTask = task
            activationTaskBinding = newBinding
        }
        do {
            let loaded = try await task.value
            guard binding == newBinding, activationGeneration == attempt else { return }
            summary = loaded
            activationComplete = true
            status = ""
            activationInProgress = false
            activationTask = nil
            activationTaskBinding = nil
            await resolvePendingNotificationIfReady()
        } catch {
            guard binding == newBinding, activationGeneration == attempt else { return }
            activationComplete = false
            activationInProgress = false
            activationTask = nil
            activationTaskBinding = nil
            status = "Unread status is unavailable on this device."
        }
    }

    func refreshAuthorization(binding expectedBinding: UUID) async {
        guard binding == expectedBinding, let coordinator else { return }
        let refreshed = await coordinator.refreshAuthorization(binding: expectedBinding)
        guard binding == expectedBinding else { return }
        if !refreshed {
            status = "Unread status is unavailable on this device."
            return
        }
        await updatePermissionStatus(binding: expectedBinding)
    }

    func deactivate() async {
        activationGeneration &+= 1
        let oldBinding = binding
        let oldCoordinator = coordinator
        binding = nil
        coordinator = nil
        activationTask?.cancel()
        activationTask = nil
        activationTaskBinding = nil
        summary = nil
        if pendingOpaqueID != nil { showUnavailableTap() }
        pendingDestination = nil
        pendingOpaqueID = nil
        chatTargetsReady = false
        decisionTargetsReady = false
        visibleAttentionReplies.removeAll()
        visibleAttentionDecisions.removeAll()
        queueIsForeground = false
        activationComplete = false
        activationInProgress = false
        consent = AttentionConsent()
        guard let oldBinding else { return }
        await oldCoordinator?.deactivate(binding: oldBinding)
        await tapRouter.deactivate(binding: oldBinding)
    }

    func reconcile(binding expectedBinding: UUID, replies: [Attention.Reply]? = nil,
                   decisions: [Attention.Decision]? = nil,
                   rendered: Set<AttentionReplyIdentity> = [],
                   candidates: [AttentionAlertCandidate] = []) async -> Bool {
        guard binding == expectedBinding, let coordinator else { return false }
        do {
            let updated = try await coordinator.reconcile(binding: expectedBinding, replies: replies,
                                                          decisions: decisions, rendered: rendered,
                                                          candidates: candidates)
            guard binding == expectedBinding else { return false }
            summary = updated
            status = ""
            if let result = await fixturePlatform?.lastPresentationAllowed() {
                fixturePresentationResult = result ? "presented" : "suppressed"
            }
            await resolvePendingNotificationIfReady()
            return true
        } catch {
            if binding == expectedBinding { status = "Unread status is unavailable on this device." }
            return false
        }
    }

    func isActive(binding expectedBinding: UUID) -> Bool {
        binding == expectedBinding && coordinator != nil && activationComplete
    }

    func updateVisibleReplies(_ replies: Set<AttentionReplyIdentity>, binding expectedBinding: UUID) {
        guard binding == expectedBinding else { return }
        visibleAttentionReplies = replies
    }

    func currentVisibleReplies(binding expectedBinding: UUID) -> Set<AttentionReplyIdentity> {
        guard binding == expectedBinding else { return [] }
        return visibleAttentionReplies
    }

    func updatePresentationForeground(_ active: Bool) {
        isForeground = active
        if !active { queueIsForeground = false }
    }

    func updateVisibleDecisions(_ targets: Set<AttentionDecisionIdentity>) {
        visibleAttentionDecisions = targets
    }

    func updateQueueForeground(_ active: Bool) {
        queueIsForeground = active && isForeground
    }

    func shouldPresentLocalNotification(_ opaqueID: UUID) async -> Bool {
        guard isForeground, let expectedBinding = binding, coordinator != nil,
              activationComplete else { return false }
        let destination = await tapRouter.currentPresentationDestination(opaqueID, binding: expectedBinding)
        guard binding == expectedBinding, let destination else { return false }
        let optedIn: Bool
        let targetIsVisible: Bool
        switch destination {
        case .chat(let route, let item, let revision):
            optedIn = consent.alertsOptedIn && consent.replyAlertsOptedIn
            targetIsVisible = visibleAttentionReplies.contains {
                $0.route == route && $0.revision == revision && ($0.guid == item || $0.turn == item)
            }
        case .queue(let workflow, let repository, let number, let head):
            optedIn = consent.alertsOptedIn && consent.decisionAlertsOptedIn
            let identity = AttentionDecisionIdentity(workflow: workflow, repository: repository,
                                                     number: number, head: head)
            targetIsVisible = queueIsForeground && visibleAttentionDecisions.contains(identity)
        }
        guard binding == expectedBinding else { return false }
        let authorization = await platform.authorization()
        guard binding == expectedBinding else { return false }
        return AttentionNotificationPresentationPolicy.shouldPresent(
            isForeground: true, bindingMatches: true, optedIn: optedIn,
            authorized: authorization.allowsAlert(optedIn: true), targetIsCurrent: true,
            targetIsVisible: targetIsVisible
        )
    }

    func markRead(_ identity: AttentionReplyIdentity, binding expectedBinding: UUID) async {
        guard binding == expectedBinding, let coordinator else { return }
        do {
            let updated = try await coordinator.markRead(identity, binding: expectedBinding)
            guard binding == expectedBinding else { return }
            summary = updated
        } catch {
            if binding == expectedBinding { status = "Unread status is unavailable on this device." }
        }
    }

    func updateChatTargets(_ targets: Set<AttentionTapDestination>, binding expectedBinding: UUID,
                           complete: Bool = true, coveredRoutes: Set<String>? = nil) async {
        guard binding == expectedBinding else { return }
        await tapRouter.updateChatTargets(targets, binding: expectedBinding,
                                          replace: complete, coveredRoutes: coveredRoutes)
        guard binding == expectedBinding else { return }
        if complete {
            chatTargetsReady = true
        } else if coveredRoutes != nil {
            chatTargetsReady = false
        }
        await resolvePendingNotificationIfReady()
    }

    func completeChatTargets(binding expectedBinding: UUID) async {
        guard binding == expectedBinding else { return }
        chatTargetsReady = true
        await resolvePendingNotificationIfReady()
    }

    func invalidateChatTargets(binding expectedBinding: UUID) async {
        guard binding == expectedBinding else { return }
        chatTargetsReady = false
        await tapRouter.updateChatTargets([], binding: expectedBinding, replace: true)
    }

    func failChatTargets(binding expectedBinding: UUID) async {
        await updateChatTargets([], binding: expectedBinding, complete: true)
    }

    func updateDecisionTargets(_ targets: Set<AttentionTapDestination>, binding expectedBinding: UUID) async {
        guard binding == expectedBinding else { return }
        await tapRouter.updateDecisionTargets(targets, binding: expectedBinding)
        guard binding == expectedBinding else { return }
        decisionTargetsReady = true
        await resolvePendingNotificationIfReady()
    }

    func failDecisionTargets(binding expectedBinding: UUID?) async {
        guard let expectedBinding else { return }
        await updateDecisionTargets([], binding: expectedBinding)
    }

    func setAlertsOptedIn(_ enabled: Bool) async {
        guard let binding, let coordinator else { return }
        var requested = consent
        requested.alertsOptedIn = enabled
        consent = requested
        await coordinator.setAlertsOptedIn(enabled)
        guard self.binding == binding else { return }
        consent = consentStore.load(binding: binding)
        await updatePermissionStatus(binding: binding)
    }

    func setBadgeOptedIn(_ enabled: Bool) async {
        guard let binding, let coordinator else { return }
        var requested = consent
        requested.badgeOptedIn = enabled
        consent = requested
        await coordinator.setBadgeOptedIn(enabled)
        guard self.binding == binding else { return }
        consent = consentStore.load(binding: binding)
    }

    func setReplyAlertsOptedIn(_ enabled: Bool) async {
        guard let binding, let coordinator else { return }
        var requested = consent
        requested.replyAlertsOptedIn = enabled
        consent = requested
        await coordinator.setReplyAlertsOptedIn(enabled)
        guard self.binding == binding else { return }
        consent = consentStore.load(binding: binding)
    }

    func setDecisionAlertsOptedIn(_ enabled: Bool) async {
        guard let binding, let coordinator else { return }
        var requested = consent
        requested.decisionAlertsOptedIn = enabled
        consent = requested
        await coordinator.setDecisionAlertsOptedIn(enabled)
        guard self.binding == binding else { return }
        consent = consentStore.load(binding: binding)
    }

    func openNotification(_ opaqueID: UUID) async {
        pendingOpaqueID = opaqueID
        tapStatus = ""
        verificationToken &+= 1
        await resolvePendingNotificationIfReady()
    }

    func consumeDestination() { pendingDestination = nil }

    func showUnavailableTap() {
        let message = "That notification is no longer available. Open Mairon to refresh."
        status = message
        tapStatus = message
        pendingDestination = nil
    }

    private func resolvePendingNotificationIfReady() async {
        guard let opaqueID = pendingOpaqueID, let expectedBinding = binding,
              let coordinator else { return }
        let isChat = await tapRouter.destinationIsChat(opaqueID, binding: expectedBinding)
        guard binding == expectedBinding, pendingOpaqueID == opaqueID else { return }
        guard let isChat else {
            guard chatTargetsReady, decisionTargetsReady else { return }
            pendingOpaqueID = nil
            showUnavailableTap()
            return
        }
        let currentTarget = await tapRouter.hasCurrentTarget(opaqueID, binding: expectedBinding)
        guard binding == expectedBinding, pendingOpaqueID == opaqueID else { return }
        guard currentTarget || (isChat ? chatTargetsReady : decisionTargetsReady) else { return }
        pendingOpaqueID = nil
        let destination = await coordinator.resolveTap(opaqueID)
        guard binding == expectedBinding else { return }
        if let destination {
            tapStatus = ""
            pendingDestination = destination
        } else {
            showUnavailableTap()
        }
    }

    private func updatePermissionStatus(binding expectedBinding: UUID) async {
        guard binding == expectedBinding else { return }
        let authorization = await platform.authorization()
        guard binding == expectedBinding else { return }
        permissionStatus = consent.alertsOptedIn && !authorization.allowsAlert(optedIn: true)
            ? "System alerts are disabled. Mairon keeps local unread counts."
            : ""
    }
}

private actor IOSAttentionTapRouter: AttentionTapResolving {
    private struct StoredDestination: Codable {
        enum Kind: String, Codable { case chat, queue }
        let kind: Kind
        let route: String?
        let item: String?
        let revision: String?
        let workflow: String?
        let repository: String?
        let number: Int?
        let head: String?

        init(_ destination: AttentionTapDestination) {
            switch destination {
            case .chat(let route, let item, let revision):
                kind = .chat
                self.route = route
                self.item = item
                self.revision = revision
                workflow = nil
                repository = nil
                number = nil
                head = nil
            case .queue(let workflow, let repository, let number, let head):
                kind = .queue
                route = nil
                item = nil
                revision = nil
                self.workflow = workflow
                self.repository = repository
                self.number = number
                self.head = head
            }
        }

        var value: AttentionTapDestination? {
            switch kind {
            case .chat:
                guard let route, let item else { return nil }
                return .chat(route: route, item: item, revision: revision)
            case .queue:
                guard let workflow, let repository, let number, let head else { return nil }
                return .queue(workflow: workflow, repository: repository, number: number, head: head)
            }
        }
    }

    private var binding: UUID?
    private var chatTargets = Set<AttentionTapDestination>()
    private var decisionTargets = Set<AttentionTapDestination>()
    private let defaults: UserDefaults
    private let persistent: Bool
    private var ephemeralRoutes: [UUID: [String: StoredDestination]] = [:]

    init(defaults: UserDefaults, persistent: Bool) {
        self.defaults = defaults
        self.persistent = persistent
    }

    func activate(binding: UUID) {
        self.binding = binding
        chatTargets.removeAll()
        decisionTargets.removeAll()
    }

    func deactivate(binding: UUID) {
        guard self.binding == binding else { return }
        self.binding = nil
        chatTargets.removeAll()
        decisionTargets.removeAll()
        ephemeralRoutes.removeValue(forKey: binding)
        if persistent { defaults.removeObject(forKey: Self.key(binding)) }
    }

    func updateChatTargets(_ targets: Set<AttentionTapDestination>, binding: UUID, replace: Bool = true,
                           coveredRoutes: Set<String>? = nil) {
        guard self.binding == binding else { return }
        if replace {
            chatTargets = targets
            prune(binding: binding, matching: targets, chatOnly: true)
        } else if let coveredRoutes {
            chatTargets = chatTargets.filter { destination in
                guard case .chat(let route, _, _) = destination else { return true }
                return !coveredRoutes.contains(route)
            }.union(targets)
            prune(binding: binding, matching: targets, chatOnly: true, coveredRoutes: coveredRoutes)
        } else {
            chatTargets.formUnion(targets)
        }
    }

    func updateDecisionTargets(_ targets: Set<AttentionTapDestination>, binding: UUID) {
        guard self.binding == binding else { return }
        decisionTargets = targets
        prune(binding: binding, matching: targets, chatOnly: false)
    }

    func register(_ opaqueID: UUID, destination: AttentionTapDestination, binding: UUID) async {
        guard self.binding == binding else { return }
        var routes = load(binding)
        routes[opaqueID.uuidString] = StoredDestination(destination)
        save(routes, binding: binding)
    }

    func resolve(_ opaqueID: UUID, binding: UUID) async -> AttentionTapDestination? {
        guard self.binding == binding,
              let destination = load(binding)[opaqueID.uuidString]?.value else { return nil }
        let allowed = destination.isChat ? chatTargets : decisionTargets
        guard allowed.contains(destination) else { return nil }
        var routes = load(binding)
        routes.removeValue(forKey: opaqueID.uuidString)
        save(routes, binding: binding)
        return destination
    }

    func destinationIsChat(_ opaqueID: UUID, binding: UUID) -> Bool? {
        guard self.binding == binding, let destination = load(binding)[opaqueID.uuidString]?.value else { return nil }
        return destination.isChat
    }

    func hasCurrentTarget(_ opaqueID: UUID, binding: UUID) -> Bool {
        guard self.binding == binding, let destination = load(binding)[opaqueID.uuidString]?.value else { return false }
        let allowed = destination.isChat ? chatTargets : decisionTargets
        return allowed.contains(destination)
    }

    func currentPresentationDestination(_ opaqueID: UUID, binding: UUID) -> AttentionTapDestination? {
        guard self.binding == binding, let destination = load(binding)[opaqueID.uuidString]?.value else { return nil }
        let allowed = destination.isChat ? chatTargets : decisionTargets
        return allowed.contains(destination) ? destination : nil
    }

    private func prune(binding: UUID, matching targets: Set<AttentionTapDestination>, chatOnly: Bool,
                       coveredRoutes: Set<String>? = nil) {
        var routes = load(binding)
        routes = routes.filter { _, stored in
            guard let value = stored.value, value.isChat == chatOnly else { return true }
            if let coveredRoutes, case .chat(let route, _, _) = value, !coveredRoutes.contains(route) {
                return true
            }
            return targets.contains(value)
        }
        save(routes, binding: binding)
    }

    private func load(_ binding: UUID) -> [String: StoredDestination] {
        guard persistent else { return ephemeralRoutes[binding] ?? [:] }
        guard let data = defaults.data(forKey: Self.key(binding)),
              let routes = try? JSONDecoder().decode([String: StoredDestination].self, from: data) else { return [:] }
        return routes
    }

    private func save(_ routes: [String: StoredDestination], binding: UUID) {
        guard persistent else {
            ephemeralRoutes[binding] = routes
            return
        }
        guard let data = try? JSONEncoder().encode(routes) else { return }
        defaults.set(data, forKey: Self.key(binding))
    }

    private static func key(_ binding: UUID) -> String {
        "mairon.attention.routes.\(binding.uuidString)"
    }
}

private extension AttentionTapDestination {
    var isChat: Bool {
        if case .chat = self { return true }
        return false
    }
}

#if !os(iOS)
private struct AttentionNoopPlatform: AttentionPlatformDriving {
    func authorization() async -> AttentionAuthorization {
        AttentionAuthorization(status: .denied, alertsEnabled: false, badgesEnabled: false)
    }
    func requestAuthorization() async -> AttentionAuthorization { await authorization() }
    func setBadge(_ count: Int) async {}
    func schedule(_ alert: AttentionLocalAlert) async {}
}
#endif

private actor AttentionFixturePlatform: AttentionPlatformDriving {
    private var presentationProbe: (@Sendable (UUID) async -> Bool)?
    private var presentationAllowed: Bool?

    func setPresentationProbe(_ probe: @escaping @Sendable (UUID) async -> Bool) {
        presentationProbe = probe
    }

    func lastPresentationAllowed() -> Bool? { presentationAllowed }

    func authorization() async -> AttentionAuthorization {
        let environment = ProcessInfo.processInfo.environment
        if environment["MAIRON_UI_FIXTURE_ATTENTION_DENIED"] == "1" {
            return AttentionAuthorization(status: .denied, alertsEnabled: false, badgesEnabled: false)
        }
        let enabled = environment["MAIRON_UI_FIXTURE_ATTENTION_ALERTS"] == "1"
        return AttentionAuthorization(status: enabled ? .authorized : .notDetermined,
                                      alertsEnabled: enabled, badgesEnabled: enabled)
    }
    func requestAuthorization() async -> AttentionAuthorization {
        if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_ATTENTION_DENIED"] == "1" {
            return AttentionAuthorization(status: .denied, alertsEnabled: false, badgesEnabled: false)
        }
        return AttentionAuthorization(status: .authorized, alertsEnabled: true, badgesEnabled: true)
    }
    func setBadge(_ count: Int) async {}
    func schedule(_ alert: AttentionLocalAlert) async {
        presentationAllowed = await presentationProbe?(alert.opaqueID)
    }
}
