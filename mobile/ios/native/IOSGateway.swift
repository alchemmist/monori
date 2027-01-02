import Foundation
#if os(iOS)
import UIKit
#endif

private struct Command: Decodable {
    enum Action: String, Decodable {
        case server, connect, biometrics, login, unlock, enroll, forget, logout, demo, request
        case enablePush, disablePush, sso, cancel
    }
    let action: Action
    let address, email, password: String?
    let register: Bool?
}

private struct Policy: Codable {
    var server: String?
    var enabled: Bool
    var ssoOnly: Bool?
}

public actor IOSGateway {
    private var session: MobileSession?
    private var handle: String?
    private var generation = UUID()
    private var busy = false
    private var writes = Set<UUID>()
    private var signingOut = false
    private var browserEnabled = false
    private var demo = false
    private let push = PushService()
    private let addressKey = "monori.approvedServer"
    private var server: String { UserDefaults.standard.string(forKey: addressKey) ?? "" }

    public init() {}

    public func call(_ payload: String) async -> String {
        do {
            let data = Data(payload.utf8)
            guard !demo, !signingOut, data.count <= 32 * 1024 * 1024 else { throw TransportError.tooLarge }
            let command = try JSONDecoder().decode(Command.self, from: data)
            switch command.action {
            case .server: return try encode(["server": server])
            case .biometrics:
                let state = MobileSession.biometrics()
                return try encode(["available": state.available, "saved": state.saved])
            case .cancel:
                guard handle == nil, browserEnabled else { throw TransportError.invalidSession }
                let replacement = try MobileSession(server: server)
                generation = UUID()
                session = replacement
                #if os(iOS)
                if #available(iOS 17.4, *) { await SignInBrowser.shared.cancel() }
                #endif
                return "{}"
            case .logout, .demo:
                demo = command.action == .demo
                try await reset(remove: command.action == .logout)
                return "{}"
            case .request:
                let input = try JSONDecoder().decode(APIRequest.self, from: data)
                guard let session, let handle, Self.allowed(input) else { throw TransportError.invalidRequest }
                if input.path != "/api/currencies" || input.headers["authorization"] != nil {
                    guard input.headers["authorization"] == "Bearer " + handle else { throw TransportError.invalidSession }
                }
                if input.method != "GET" {
                    guard writes.count < 65536 else {
                        return #"{"error":"Write limit reached. Sign in again."}"#
                    }
                    guard let key = UUID(uuidString: input.headers["idempotency-key"] ?? ""),
                          writes.insert(key).inserted else { throw TransportError.invalidRequest }
                }
                let response = try await session.request(input)
                guard self.session === session else { throw TransportError.invalidSession }
                if response.status == 401 { try await reset(remove: true) }
                return try encode(response)
            default:
                guard !busy else { throw TransportError.busy }
                busy = true
                defer { busy = false }
                let epoch = generation
                let result = try await account(command, epoch: epoch)
                guard epoch == generation else { throw TransportError.invalidSession }
                return result
            }
        } catch TransportError.network {
            return #"{"error":"Cannot reach the server. Check your connection."}"#
        } catch TransportError.loginRejected {
            return #"{"error":"Sign-in failed. Check your email and password."}"#
        } catch {
            return #"{"error":"Could not complete the request."}"#
        }
    }

    static func allowed(_ input: APIRequest) -> Bool {
        let path = input.path.prefix { $0 != "?" }
        if path == "/api/auth/me" { return ["GET", "PATCH"].contains(input.method) }
        let parts = path.split(separator: "/")
        guard parts.count >= 2, parts[0] == "api" else { return false }
        switch parts[1] {
        case "dashboard": return path == "/api/dashboard/layout" && ["GET", "PUT"].contains(input.method)
        case "announcements": return ["GET", "PATCH", "DELETE"].contains(input.method)
        case "snapshot", "changes", "currencies", "export":
            return input.method == "GET"
        case "accounts", "transactions", "transaction-links", "transfers", "categories", "budgets",
             "groups", "rules", "recurring": return true
        default: return false
        }
    }

    private func reset(remove: Bool) async throws {
        generation = UUID()
        let old = session, previous = handle
        session = nil
        handle = nil
        writes.removeAll()
        signingOut = true
        defer { signingOut = false }
        if remove { try MobileSession.forget() }
        if let old {
            if remove, let previous { try? await push.disable(session: old, handle: previous) }
            await old.logout()
        }
        if remove, old == nil || previous == nil { await push.forget() }
    }

    private func account(_ command: Command, epoch: UUID) async throws -> String {
        switch command.action {
        case .connect:
            guard let address = command.address, handle == nil else { throw TransportError.invalidRequest }
            let endpoint = try Endpoint(address)
            let origin = endpoint.server
            guard await Self.approve(origin), generation == epoch else { throw TransportError.invalidSession }
            let response = try await publicRequest(endpoint.status())
            var policy = try JSONDecoder().decode(Policy.self, from: response.body)
            let enabled = policy.enabled && BrowserFlow.supported && origin == "https://" + BrowserFlow.host
            guard generation == epoch, enabled || policy.ssoOnly != true else { throw TransportError.invalidSession }
            try MobileSession.forget()
            UserDefaults.standard.set(origin, forKey: addressKey)
            session = try MobileSession(server: origin)
            policy.server = origin
            browserEnabled = enabled
            policy.enabled = enabled
            policy.ssoOnly = policy.ssoOnly ?? false
            return try encode(policy)
        case .sso:
            #if os(iOS)
            if #available(iOS 17.4, *), browserEnabled, let session, handle == nil {
                let flow = try BrowserFlow(data: await publicRequest(BrowserFlow.start()).body)
                try Task.checkCancellation()
                guard generation == epoch else { throw TransportError.invalidSession }
                let result = try await SignInBrowser.shared.open(flow.url)
                try Task.checkCancellation()
                guard generation == epoch else { throw TransportError.invalidSession }
                let token = try await session.finish(flow, callback: result)
                guard generation == epoch else { throw TransportError.invalidSession }
                return try await complete(session, token, epoch)
            }
            #endif
            throw TransportError.invalidSession
        case .login:
            guard let session, handle == nil, let email = command.email, let password = command.password,
                  !email.isEmpty, !password.isEmpty else { throw TransportError.invalidRequest }
            if command.register == true {
                _ = try await publicRequest(Endpoint(server).register(email: email, password: password))
                guard generation == epoch else { throw TransportError.invalidSession }
            }
            let token = try await session.login(email: email, password: password)
            guard generation == epoch else { throw TransportError.invalidSession }
            return try await complete(session, token, epoch)
        case .unlock:
            guard session == nil else { throw TransportError.busy }
            let candidate = try MobileSession(server: server)
            let token = try await candidate.restore()
            guard generation == epoch else { throw TransportError.invalidSession }
            session = candidate
            return try await complete(candidate, token, epoch)
        case .enroll, .forget, .enablePush, .disablePush:
            guard let session, let handle else { throw TransportError.invalidSession }
            switch command.action {
            case .enroll: try await session.enroll()
            case .forget: try MobileSession.forget()
            case .enablePush:
                #if os(iOS)
                guard await NotificationDelegate.shared.install() else { throw TransportError.invalidSession }
                #endif
                try await push.enable(session: session, handle: handle)
            default: try await push.disable(session: session, handle: handle)
            }
            return "{}"
        default: throw TransportError.invalidRequest
        }
    }

    private func complete(_ candidate: MobileSession, _ token: String, _ epoch: UUID) async throws -> String {
        #if os(iOS)
        if await NotificationDelegate.shared.install() {
            do { try await push.resume(session: candidate, handle: token) }
            catch PushError.rejected(401) {
                if epoch == generation { session = nil }
                throw TransportError.invalidSession
            } catch { /* Notification availability must not block password sign-in. */ }
        }
        #endif
        guard generation == epoch, session === candidate else { throw TransportError.invalidSession }
        handle = token
        return try encode(["token": token])
    }

    private func publicRequest(_ request: URLRequest) async throws -> APIResponse {
        let client = HTTPS(limit: 64 * 1024)
        defer { client.close() }
        let result = try await client.send(request)
        guard (200...299).contains(result.status) else { throw TransportError.loginRejected(result.status) }
        return result
    }

    private func encode<T: Encodable>(_ value: T) throws -> String {
        String(decoding: try JSONEncoder().encode(value), as: UTF8.self)
    }

    @MainActor private static func approve(_ origin: String) async -> Bool {
        #if os(iOS)
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive }),
              let root = scene.windows.first(where: { $0.isKeyWindow })?.rootViewController,
              root.presentedViewController == nil else { return false }
        let ru = Locale.preferredLanguages.first?.hasPrefix("ru") == true
        return await withCheckedContinuation { continuation in
            let alert = UIAlertController(title: ru ? "Доверять серверу?" : "Trust this server?",
                                          message: origin, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: ru ? "Отмена" : "Cancel", style: .cancel) { _ in
                continuation.resume(returning: false)
            })
            alert.addAction(UIAlertAction(title: ru ? "Подключиться" : "Connect", style: .default) { _ in
                continuation.resume(returning: true)
            })
            root.present(alert, animated: true)
        }
        #else
        return false
        #endif
    }
}
