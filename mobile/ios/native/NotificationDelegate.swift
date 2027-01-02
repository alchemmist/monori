#if os(iOS)
import UIKit
import UserNotifications

/// Tao owns UIApplicationDelegate. Add only missing optional callbacks, never replace a handler.
@MainActor final class NotificationDelegate: NSObject, UNUserNotificationCenterDelegate {
    static let shared = NotificationDelegate()
    private var installed = false

    func install() -> Bool {
        if installed { return true }
        guard let delegate = UIApplication.shared.delegate, let target = object_getClass(delegate),
              UNUserNotificationCenter.current().delegate == nil else { return false }
        let callbacks = [#selector(registered(_:token:)), #selector(failed(_:error:))]
        guard callbacks.allSatisfy({ class_getInstanceMethod(target, $0) == nil }) else { return false }
        for selector in callbacks {
            guard let method = class_getInstanceMethod(NotificationDelegate.self, selector),
                  class_addMethod(target, selector, method_getImplementation(method), method_getTypeEncoding(method))
            else { return false }
        }
        UNUserNotificationCenter.current().delegate = self
        installed = true
        return true
    }

    @objc(application:didRegisterForRemoteNotificationsWithDeviceToken:)
    dynamic func registered(_ application: UIApplication, token: Data) { PushService.didRegister(token) }

    @objc(application:didFailToRegisterForRemoteNotificationsWithError:)
    dynamic func failed(_ application: UIApplication, error: NSError) { PushService.didFail() }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completion: @escaping (UNNotificationPresentationOptions) -> Void) {
        let event = notification.request.content.userInfo["event"] as? String
        completion(event == "announcement" || event == "recurring_reminder" ? [.banner, .list] : [])
    }

    // Notification taps only activate the normal locked entry point. Never follow payload URLs.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse, withCompletionHandler completion: @escaping () -> Void) {
        completion()
    }
}
#endif
