import Foundation
import UserNotifications

enum ReminderPermission: Sendable { case notAsked, allowed, denied }

protocol ReminderCenter: Sendable {
    func permission() async -> ReminderPermission
    func requestPermission() async -> Bool
    func replacePending(with reminders: [ReleaseReminder]) async
    func removeAll() async
}

struct SystemReminderCenter: ReminderCenter {
    static let gameKey = "igdbId"

    private var center: UNUserNotificationCenter { .current() }

    func permission() async -> ReminderPermission {
        switch await center.notificationSettings().authorizationStatus {
        case .notDetermined: .notAsked
        case .denied: .denied
        default: .allowed
        }
    }

    func requestPermission() async -> Bool {
        (try? await center.requestAuthorization(options: [.alert, .sound])) ?? false
    }

    func replacePending(with reminders: [ReleaseReminder]) async {
        center.removeAllPendingNotificationRequests()
        for reminder in reminders {
            let content = UNMutableNotificationContent()
            content.title = reminder.title
            content.body = reminder.body
            content.sound = .default
            if let igdbId = reminder.igdbId { content.userInfo = [Self.gameKey: igdbId] }
            let trigger = UNCalendarNotificationTrigger(dateMatching: reminder.fireAt, repeats: false)
            try? await center.add(UNNotificationRequest(identifier: reminder.id, content: content, trigger: trigger))
        }
    }

    func removeAll() async {
        center.removeAllPendingNotificationRequests()
        center.removeAllDeliveredNotifications()
    }
}

final class ReminderTapHandler: NSObject, UNUserNotificationCenterDelegate {
    private let open: @MainActor @Sendable (Int) -> Void

    init(open: @escaping @MainActor @Sendable (Int) -> Void) {
        self.open = open
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let igdbId = response.notification.request.content.userInfo[SystemReminderCenter.gameKey] as? Int
        nonisolated(unsafe) let done = completionHandler
        Task { @MainActor [open] in
            if let igdbId { open(igdbId) }
            done()
        }
    }
}
