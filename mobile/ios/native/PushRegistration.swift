import Foundation
#if os(iOS)
import UIKit
import UserNotifications
#endif

// Notifications convey an event only. Neither event selects a route or unlocks a session.
public enum PushEvent: String, Sendable {
    case announcement, recurringReminder = "recurring_reminder"
}

public enum PushError: Error, Equatable {
    case denied, registrationFailed, disabled, otherOwner, rejected(Int), busy
}

struct PushRegistration: Sendable {
    let authorize: @MainActor @Sendable (Bool) async throws -> Bool
    let register: @MainActor @Sendable () -> Void
    let unregister: @MainActor @Sendable () -> Void

    #if os(iOS)
    static let live = Self(authorize: { prompt in
        let center = UNUserNotificationCenter.current()
        switch await center.notificationSettings().authorizationStatus {
        case .authorized, .ephemeral, .provisional: return true
        case .notDetermined where prompt:
            return try await center.requestAuthorization(options: [.alert, .sound])
        default: return false
        }
    }, register: { UIApplication.shared.registerForRemoteNotifications() },
       unregister: { UIApplication.shared.unregisterForRemoteNotifications() })
    #else
    static let live = Self(authorize: { _ in throw PushError.disabled }, register: {}, unregister: {})
    #endif
}

extension PushService {
    // UIApplication has one process-wide registration. Install the listener before calling it.
    @MainActor private static var listener: AsyncStream<Data>.Continuation?

    @MainActor public static func didRegister(_ token: Data) {
        guard !token.isEmpty else { return didFail() }
        listener?.yield(token)
    }

    @MainActor public static func didFail() {
        listener?.finish()
        listener = nil
    }

    @MainActor static func listen(_ apns: PushRegistration) async throws -> (Data, AsyncStream<Data>) {
        didFail()
        let (tokens, sink) = AsyncStream<Data>.makeStream(bufferingPolicy: .bufferingNewest(1))
        listener = sink
        apns.register()
        // A device without a network path to APNs may get neither delegate callback.
        let timeout = Task {
            try await Task.sleep(nanoseconds: 20_000_000_000)
            sink.finish()
        }
        defer { timeout.cancel() }
        var iterator = tokens.makeAsyncIterator()
        let first = await iterator.next()
        try Task.checkCancellation()
        guard let first else { throw PushError.registrationFailed }
        return (first, tokens)
    }
}
