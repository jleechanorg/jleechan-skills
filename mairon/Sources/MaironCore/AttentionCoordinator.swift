import Foundation

public struct AttentionConsent: Codable, Equatable, Sendable {
    public var alertsOptedIn: Bool
    public var replyAlertsOptedIn: Bool
    public var decisionAlertsOptedIn: Bool
    public var badgeOptedIn: Bool
    public var permissionRequested: Bool

    private enum CodingKeys: String, CodingKey {
        case alertsOptedIn, replyAlertsOptedIn, decisionAlertsOptedIn, badgeOptedIn, permissionRequested
    }

    public init(alertsOptedIn: Bool = false, replyAlertsOptedIn: Bool = true,
                decisionAlertsOptedIn: Bool = true, badgeOptedIn: Bool = false,
                permissionRequested: Bool = false) {
        self.alertsOptedIn = alertsOptedIn
        self.replyAlertsOptedIn = replyAlertsOptedIn
        self.decisionAlertsOptedIn = decisionAlertsOptedIn
        self.badgeOptedIn = badgeOptedIn
        self.permissionRequested = permissionRequested
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        alertsOptedIn = try values.decodeIfPresent(Bool.self, forKey: .alertsOptedIn) ?? false
        replyAlertsOptedIn = try values.decodeIfPresent(Bool.self, forKey: .replyAlertsOptedIn) ?? true
        decisionAlertsOptedIn = try values.decodeIfPresent(Bool.self, forKey: .decisionAlertsOptedIn) ?? true
        badgeOptedIn = try values.decodeIfPresent(Bool.self, forKey: .badgeOptedIn) ?? false
        permissionRequested = try values.decodeIfPresent(Bool.self, forKey: .permissionRequested) ?? false
    }
}

public protocol AttentionConsentStoring: Sendable {
    func load(binding: UUID) -> AttentionConsent
    func save(_ consent: AttentionConsent, binding: UUID)
}

/// Consent is keyed by the verified local binding and never triggers an OS prompt.
public final class UserDefaultsAttentionConsentStore: AttentionConsentStoring, @unchecked Sendable {
    private let defaults: UserDefaults
    private let lock = NSLock()

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load(binding: UUID) -> AttentionConsent {
        lock.lock()
        defer { lock.unlock() }
        guard let data = defaults.data(forKey: Self.key(binding)),
              let consent = try? JSONDecoder().decode(AttentionConsent.self, from: data) else {
            return defaults.object(forKey: Self.key(binding)) == nil
                ? AttentionConsent()
                : AttentionConsent(permissionRequested: true)
        }
        return consent
    }

    public func save(_ consent: AttentionConsent, binding: UUID) {
        lock.lock()
        defer { lock.unlock() }
        guard let data = try? JSONEncoder().encode(consent) else { return }
        defaults.set(data, forKey: Self.key(binding))
    }

    private static func key(_ binding: UUID) -> String {
        "mairon.attention.consent.\(binding.uuidString)"
    }
}

public struct AttentionReplyIdentity: Hashable, Sendable {
    public let route: String
    public let guid: String?
    public let turn: String?
    public let revision: String?

    public init(route: String, guid: String? = nil, turn: String? = nil, revision: String? = nil) {
        self.route = route
        self.guid = guid
        self.turn = turn
        self.revision = revision
    }

    /// Converts the relay's explicit `<turn UUID>:reply` receipt into a turn-only identity.
    /// A physical thread GUID can then become canonical through the same turn alias.
    public static func fromTurnReceipt(route: String, turn: UUID, replyID: String?, revision: String? = nil) -> Self {
        let turnID = turn.uuidString.lowercased()
        let syntheticReplyID = "\(turnID):reply"
        let guid = replyID?.caseInsensitiveCompare(syntheticReplyID) == .orderedSame ? nil : replyID
        return Self(route: route, guid: guid, turn: turnID, revision: revision)
    }

    fileprivate func matches(_ reply: Attention.Reply) -> Bool {
        guard reply.route == route, reply.revision == revision else { return false }
        if let guid, reply.guid == guid { return true }
        if let turn, reply.turn == turn { return true }
        return false
    }

    fileprivate var reducerValue: Attention.Reply {
        Attention.Reply(route: route, guid: guid, turn: turn, revision: revision,
                        historical: nil, read: true, retracted: false)
    }
}

public struct AttentionDecisionIdentity: Hashable, Sendable {
    public let workflow: String
    public let repository: String
    public let number: Int
    public let head: String

    public init(workflow: String, repository: String, number: Int, head: String) {
        self.workflow = workflow
        self.repository = repository
        self.number = number
        self.head = head
    }

}

public enum AttentionAlertItem: Hashable, Sendable {
    case reply(AttentionReplyIdentity)
    case decision(AttentionDecisionIdentity)
}

/// The opaque ID identifies one local notification and is the only value put in it.
public struct AttentionAlertCandidate: Sendable {
    public let id: UUID
    public let route: String
    public let item: AttentionAlertItem

    public init(id: UUID, route: String, item: AttentionAlertItem) {
        self.id = id
        self.route = route
        self.item = item
    }
}

public struct AttentionLocalAlert: Equatable, Sendable {
    public let opaqueID: UUID
    public let title: String
    public let body: String

    fileprivate init(opaqueID: UUID) {
        self.opaqueID = opaqueID
        title = "Mairon"
        body = "New activity in Mairon"
    }
}

/// The foreground notification decision is pure so it can be tested without
/// touching UserNotifications or requesting platform permissions.
public enum AttentionNotificationPresentationPolicy {
    public static func shouldPresent(isForeground: Bool, bindingMatches: Bool,
                                     optedIn: Bool, authorized: Bool,
                                     targetIsCurrent: Bool, targetIsVisible: Bool) -> Bool {
        isForeground && bindingMatches && optedIn && authorized && targetIsCurrent && !targetIsVisible
    }
}

public protocol AttentionPlatformDriving: Sendable {
    func authorization() async -> AttentionAuthorization
    func requestAuthorization() async -> AttentionAuthorization
    func setBadge(_ count: Int) async
    func schedule(_ alert: AttentionLocalAlert) async
    func clearPendingAlerts() async
}

public extension AttentionPlatformDriving {
    func clearPendingAlerts() async {}
}

public enum AttentionTapDestination: Hashable, Sendable {
    case chat(route: String, item: String, revision: String? = nil)
    case queue(workflow: String, repository: String, number: Int, head: String)
}

/// Implementations recheck the active binding, route authorization and item state.
public protocol AttentionTapResolving: Sendable {
    func register(_ opaqueID: UUID, destination: AttentionTapDestination, binding: UUID) async
    func resolve(_ opaqueID: UUID, binding: UUID) async -> AttentionTapDestination?
}

public struct AttentionSummary: Equatable, Sendable {
    public let unread: Int
    public let decisions: Int
    public let badge: Int
    public let alerts: Int
    public let stale: Bool

    fileprivate init(_ value: (unread: Int, decisions: Int, alerts: Int), stale: Bool) {
        unread = value.unread
        decisions = value.decisions
        badge = min(99, value.unread + value.decisions)
        alerts = value.alerts
        self.stale = stale
    }
}

/// One app-scoped coordinator serializes snapshots for its current verified binding.
public actor AttentionCoordinator {
    public enum Error: Swift.Error, Equatable { case inactiveBinding, bindingChanged }

    private let indexStore: AttentionDeviceStore
    private let platform: any AttentionPlatformDriving
    private let consentStore: any AttentionConsentStoring
    private let tapResolver: any AttentionTapResolving
    private var binding: UUID
    private var generation: UInt64 = 0
    private var index: AttentionDeviceIndex?
    private var consent: AttentionConsent
    private var authorization = AttentionAuthorization(status: .notDetermined,
                                                        alertsEnabled: false, badgesEnabled: false)
    private var operationBusy = false
    private var operationWaiters: [CheckedContinuation<Void, Never>] = []

    public init(binding: UUID, indexStore: AttentionDeviceStore,
                platform: any AttentionPlatformDriving,
                consent: any AttentionConsentStoring,
                tapResolver: any AttentionTapResolving) {
        self.binding = binding
        self.indexStore = indexStore
        self.platform = platform
        consentStore = consent
        self.consent = consent.load(binding: binding)
        self.tapResolver = tapResolver
    }

    @discardableResult
    public func activate() async throws -> AttentionSummary {
        try await activate(binding: binding)
    }

    @discardableResult
    public func activate(binding newBinding: UUID) async throws -> AttentionSummary {
        generation &+= 1
        let activation = generation
        binding = newBinding
        index = nil
        consent = consentStore.load(binding: newBinding)
        await enterOperation()
        defer { leaveOperation() }
        guard isCurrent(newBinding, activation) else { throw Error.bindingChanged }
        return try await activateLocked(binding: newBinding, generation: activation)
    }

    public func deactivate(binding expectedBinding: UUID) async {
        guard binding == expectedBinding else { return }
        generation &+= 1
        index = nil
        await enterOperation()
        defer { leaveOperation() }
        guard binding == expectedBinding else { return }
        try? await indexStore.revoke(binding: expectedBinding)
        await platform.setBadge(0)
        await platform.clearPendingAlerts()
    }

    private func activateLocked(binding newBinding: UUID, generation activation: UInt64) async throws -> AttentionSummary {
        var loaded = try await indexStore.activate(binding: newBinding)
        guard activation == generation, binding == newBinding else { throw Error.bindingChanged }
        index = loaded
        guard await refreshAuthorization(for: newBinding, generation: activation) else {
            throw Error.bindingChanged
        }
        let value = loaded.apply()
        await updateBadge(value)
        guard activation == generation, binding == newBinding else { throw Error.bindingChanged }
        return AttentionSummary(value, stale: false)
    }

    @discardableResult
    public func refreshAuthorization(binding expectedBinding: UUID) async -> Bool {
        guard binding == expectedBinding, var activeIndex = index else { return false }
        let expectedGeneration = generation
        guard await refreshAuthorization(for: expectedBinding, generation: expectedGeneration),
              binding == expectedBinding, generation == expectedGeneration else { return false }
        let value = activeIndex.apply()
        await updateBadge(value)
        guard binding == expectedBinding, generation == expectedGeneration else { return false }
        return true
    }

    /// Called only from an explicit Settings action. Persist the one-shot choice before awaiting the OS.
    public func setAlertsOptedIn(_ enabled: Bool) async {
        let expectedBinding = binding
        let expectedGeneration = generation
        consent.alertsOptedIn = enabled
        if enabled && !consent.permissionRequested {
            consent.permissionRequested = true
            consentStore.save(consent, binding: binding)
            guard await refreshAuthorization(for: expectedBinding, generation: expectedGeneration) else { return }
            if authorization.status == .notDetermined {
                guard consent.alertsOptedIn, isCurrent(expectedBinding, expectedGeneration) else { return }
                let result = await platform.requestAuthorization()
                guard isCurrent(expectedBinding, expectedGeneration), consent.alertsOptedIn else { return }
                authorization = result
            }
        } else {
            consentStore.save(consent, binding: binding)
        }
        _ = await refreshAuthorization(for: expectedBinding, generation: expectedGeneration)
    }

    public func setBadgeOptedIn(_ enabled: Bool) async {
        consent.badgeOptedIn = enabled
        consentStore.save(consent, binding: binding)
        let expectedBinding = binding
        let expectedGeneration = generation
        guard await refreshAuthorization(for: expectedBinding, generation: expectedGeneration),
              var activeIndex = index else { return }
        await updateBadge(activeIndex.apply())
    }

    public func setReplyAlertsOptedIn(_ enabled: Bool) {
        consent.replyAlertsOptedIn = enabled
        consentStore.save(consent, binding: binding)
    }

    public func setDecisionAlertsOptedIn(_ enabled: Bool) {
        consent.decisionAlertsOptedIn = enabled
        consentStore.save(consent, binding: binding)
    }

    public func reconcile(binding expectedBinding: UUID,
                          replies: [Attention.Reply]? = nil,
                          decisions: [Attention.Decision]? = nil,
                          stale incomingIsStale: Bool = false,
                          rendered: Set<AttentionReplyIdentity> = [],
                          candidates: [AttentionAlertCandidate] = []) async throws -> AttentionSummary {
        guard binding == expectedBinding else { throw Error.bindingChanged }
        let expectedGeneration = generation
        await enterOperation()
        defer { leaveOperation() }
        guard isCurrent(expectedBinding, expectedGeneration) else { throw Error.bindingChanged }
        guard var current = index else { throw Error.inactiveBinding }
        if incomingIsStale { return AttentionSummary(current.apply(), stale: true) }

        guard await refreshAuthorization(for: expectedBinding, generation: expectedGeneration) else {
            throw Error.bindingChanged
        }
        let prior = current
        let observed = (replies ?? []).map { reply in
            rendered.contains(where: { $0.matches(reply) })
                ? Attention.Reply(route: reply.route, guid: reply.guid, turn: reply.turn,
                                  revision: reply.revision,
                                  historical: reply.historical, read: true, retracted: reply.retracted)
                : reply
        }
        let result = current.apply(replies: replies == nil ? nil : observed, decisions: decisions)
        let pending = alertCandidates(candidates, prior: prior, replies: observed, decisions: decisions,
                                      eligible: result.alerts > 0, rendered: rendered)
        let unattempted = try pending.filter { try current.recordAlertAttempt($0.id) }
        let saved = try await indexStore.save(current)
        guard binding == expectedBinding, generation == expectedGeneration else { throw Error.bindingChanged }
        index = saved
        await updateBadge(result)
        guard binding == expectedBinding, generation == expectedGeneration else { throw Error.bindingChanged }
        if consent.alertsOptedIn && authorization.allowsAlert(optedIn: true) {
            for (_, group) in Dictionary(grouping: unattempted, by: \.route).sorted(by: { $0.key < $1.key }) {
                guard let candidate = group.last else { continue }
                await tapResolver.register(candidate.id, destination: destination(for: candidate.item),
                                           binding: expectedBinding)
                guard binding == expectedBinding, generation == expectedGeneration else {
                    throw Error.bindingChanged
                }
                guard await refreshAuthorization(for: expectedBinding, generation: expectedGeneration),
                      binding == expectedBinding, generation == expectedGeneration else {
                    throw Error.bindingChanged
                }
                guard canSchedule(candidate.item) else { continue }
                await platform.schedule(AttentionLocalAlert(opaqueID: candidate.id))
                guard binding == expectedBinding, generation == expectedGeneration else { throw Error.bindingChanged }
            }
        }
        return AttentionSummary(result, stale: false)
    }

    public func markRead(_ identity: AttentionReplyIdentity,
                         binding expectedBinding: UUID) async throws -> AttentionSummary {
        guard binding == expectedBinding else { throw Error.bindingChanged }
        let expectedGeneration = generation
        await enterOperation()
        defer { leaveOperation() }
        guard isCurrent(expectedBinding, expectedGeneration) else { throw Error.bindingChanged }
        guard var current = index else { throw Error.inactiveBinding }
        guard await refreshAuthorization(for: expectedBinding, generation: expectedGeneration) else {
            throw Error.bindingChanged
        }
        let result = current.apply(replies: [identity.reducerValue])
        let saved = try await indexStore.save(current)
        guard binding == expectedBinding, generation == expectedGeneration else { throw Error.bindingChanged }
        index = saved
        await updateBadge(result)
        guard binding == expectedBinding, generation == expectedGeneration else { throw Error.bindingChanged }
        return AttentionSummary(result, stale: false)
    }

    public func resolveTap(_ opaqueID: UUID) async -> AttentionTapDestination? {
        let expectedBinding = binding
        let expectedGeneration = generation
        let destination = await tapResolver.resolve(opaqueID, binding: expectedBinding)
        guard binding == expectedBinding, generation == expectedGeneration else { return nil }
        return destination
    }

    private func alertCandidates(_ candidates: [AttentionAlertCandidate],
                                 prior: AttentionDeviceIndex,
                                 replies: [Attention.Reply],
                                 decisions: [Attention.Decision]?,
                                 eligible: Bool,
                                 rendered: Set<AttentionReplyIdentity>) -> [AttentionAlertCandidate] {
        guard eligible else { return [] }
        struct Key: Hashable {
            let route: String
            let item: AttentionAlertItem
        }
        var seen = Set<Key>()
        var fresh: [AttentionAlertCandidate] = []
        for candidate in candidates {
            guard canSchedule(candidate.item) else { continue }
            var probe = prior
            var dedupeItem = candidate.item
            switch candidate.item {
            case .reply(let key):
                guard candidate.route == key.route,
                      let reply = replies.first(where: key.matches),
                      !rendered.contains(where: { $0.matches(reply) }) else { continue }
                guard probe.apply(replies: [reply]).alerts > 0 else { continue }
                let turn = reply.turn ?? key.turn
                let canonicalGUID = reply.guid ?? key.guid ?? turn.flatMap { turnID in
                    replies.first(where: { $0.route == key.route && $0.turn == turnID })?.guid
                }
                dedupeItem = .reply(.init(route: key.route, guid: canonicalGUID, turn: turn))
            case .decision(let key):
                guard let current = decisions?.first(where: {
                    $0.workflow == key.workflow && $0.repository == key.repository
                        && $0.number == key.number && $0.head == key.head && $0.actionable
                }) else { continue }
                guard probe.apply(decisions: [current]).alerts > 0 else { continue }
            }
            if seen.insert(Key(route: candidate.route, item: dedupeItem)).inserted {
                fresh.append(candidate)
            }
        }
        return fresh
    }

    private func canSchedule(_ item: AttentionAlertItem) -> Bool {
        guard consent.alertsOptedIn, authorization.allowsAlert(optedIn: true) else { return false }
        return switch item {
        case .reply: consent.replyAlertsOptedIn
        case .decision: consent.decisionAlertsOptedIn
        }
    }

    private func destination(for item: AttentionAlertItem) -> AttentionTapDestination {
        switch item {
        case .reply(let identity):
            .chat(route: identity.route, item: identity.guid ?? identity.turn ?? "", revision: identity.revision)
        case .decision(let identity):
            .queue(workflow: identity.workflow, repository: identity.repository,
                   number: identity.number, head: identity.head)
        }
    }

    private func updateBadge(_ value: (unread: Int, decisions: Int, alerts: Int)) async {
        let count = consent.badgeOptedIn && authorization.allowsBadge(optedIn: true)
            ? min(99, value.unread + value.decisions) : 0
        await platform.setBadge(count)
    }

    private func isCurrent(_ expectedBinding: UUID, _ expectedGeneration: UInt64) -> Bool {
        binding == expectedBinding && generation == expectedGeneration
    }

    private func refreshAuthorization(for expectedBinding: UUID, generation expectedGeneration: UInt64) async -> Bool {
        let value = await platform.authorization()
        guard isCurrent(expectedBinding, expectedGeneration) else { return false }
        authorization = value
        return true
    }

    private func enterOperation() async {
        if operationBusy {
            await withCheckedContinuation { operationWaiters.append($0) }
        } else {
            operationBusy = true
        }
    }

    private func leaveOperation() {
        if operationWaiters.isEmpty {
            operationBusy = false
        } else {
            operationWaiters.removeFirst().resume()
        }
    }
}
