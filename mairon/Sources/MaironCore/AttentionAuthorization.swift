#if canImport(UserNotifications)
import UserNotifications
#endif

/// The OS permission snapshot is independent from the app's opt-in controls.
public struct AttentionAuthorization: Equatable, Sendable {
    public enum Status: Equatable, Sendable {
        case notDetermined, denied, authorized, provisional, ephemeral, unknown
    }

    public let status: Status
    public let alertsEnabled: Bool
    public let badgesEnabled: Bool

    public init(status: Status, alertsEnabled: Bool, badgesEnabled: Bool) {
        self.status = status
        self.alertsEnabled = alertsEnabled
        self.badgesEnabled = badgesEnabled
    }

    public func allowsAlert(optedIn: Bool) -> Bool {
        optedIn && status == .authorized && alertsEnabled
    }

    public func allowsBadge(optedIn: Bool) -> Bool {
        optedIn && status == .authorized && badgesEnabled
    }
}

public protocol AttentionAuthorizationReading {
    func read() async -> AttentionAuthorization
}

#if canImport(UserNotifications)
/// Read-only seam for a future app-scoped coordinator. It cannot prompt, change
/// the badge, or schedule or remove an alert. Mac Dock state is a separate seam.
public struct AttentionSystemAuthorizationReader: AttentionAuthorizationReading {
    public init() {}

    public func read() async -> AttentionAuthorization {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        return Self.map(settings.authorizationStatus, alert: settings.alertSetting, badge: settings.badgeSetting)
    }

    static func map(_ status: UNAuthorizationStatus,
                    alert: UNNotificationSetting,
                    badge: UNNotificationSetting) -> AttentionAuthorization {
        let mapped: AttentionAuthorization.Status
        switch status {
        case .notDetermined: mapped = .notDetermined
        case .denied: mapped = .denied
        case .authorized: mapped = .authorized
        case .provisional: mapped = .provisional
        #if os(iOS)
        case .ephemeral: mapped = .ephemeral
        #endif
        default: mapped = .unknown
        }
        return AttentionAuthorization(status: mapped, alertsEnabled: alert == .enabled, badgesEnabled: badge == .enabled)
    }
}
#endif
