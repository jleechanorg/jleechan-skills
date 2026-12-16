#if canImport(UserNotifications)
import Foundation
import UserNotifications

/// iOS delivery adapter. The app calls requestAuthorization only after explicit
/// opt-in; startup and snapshot reconciliation use the read-only settings method.
public final class AttentionSystemNotificationAdapter: AttentionPlatformDriving, @unchecked Sendable {
    private let center: UNUserNotificationCenter

    public init(center: UNUserNotificationCenter = .current()) {
        self.center = center
    }

    public func authorization() async -> AttentionAuthorization {
        let settings = await center.notificationSettings()
        return AttentionSystemAuthorizationReader.map(
            settings.authorizationStatus, alert: settings.alertSetting, badge: settings.badgeSetting
        )
    }

    public func requestAuthorization() async -> AttentionAuthorization {
        _ = try? await center.requestAuthorization(options: [.alert, .badge])
        return await authorization()
    }

    public func setBadge(_ count: Int) async {
        #if os(iOS)
        if #available(iOS 16.0, *) {
            try? await center.setBadgeCount(count)
        }
        #endif
    }

    public func schedule(_ alert: AttentionLocalAlert) async {
        let content = UNMutableNotificationContent()
        content.title = alert.title
        content.body = alert.body
        content.userInfo = ["mairon_id": alert.opaqueID.uuidString]
        let request = UNNotificationRequest(
            identifier: alert.opaqueID.uuidString, content: content, trigger: nil
        )
        try? await center.add(request)
    }

    public func clearPendingAlerts() async {
        center.removeAllPendingNotificationRequests()
        center.removeAllDeliveredNotifications()
    }
}
#endif
