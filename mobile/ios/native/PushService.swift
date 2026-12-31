import CryptoKit
import Foundation

/// One instance for the native gateway. Persist consent, never the APNs token or session.
public actor PushService {
    private let defaults: UserDefaults
    private let apns: PushRegistration
    private let installation = "push.installation"
    private let owner = "push.owner"
    private var registration: Task<Void, Error>?
    private var updates: Task<Void, Never>?
    private var stopping = false

    public init() {
        defaults = .standard
        apns = .live
    }

    init(suite: String, apns: PushRegistration) {
        defaults = UserDefaults(suiteName: suite)!
        self.apns = apns
    }

    private var devicePath: String {
        let id = defaults.string(forKey: installation).flatMap(UUID.init(uuidString:)) ?? UUID()
        let value = id.uuidString.lowercased()
        defaults.set(value, forKey: installation)
        return "/api/push/devices/" + value
    }

    public func enable(session: MobileSession, handle: String) async throws {
        try await connect(session, handle, prompt: true)
    }

    /// Only for biometric restoration. Never inherit consent from another server or user.
    public func resume(session: MobileSession, handle: String) async throws {
        guard defaults.data(forKey: owner) != nil else { return }
        try await connect(session, handle, prompt: false)
    }

    private func connect(_ session: MobileSession, _ handle: String, prompt: Bool) async throws {
        guard registration == nil, !stopping else { throw PushError.busy }
        let task = Task { try await register(session, handle, prompt: prompt) }
        registration = task
        defer { registration = nil }
        try await withTaskCancellationHandler { try await task.value } onCancel: { task.cancel() }
    }

    private func register(_ session: MobileSession, _ handle: String, prompt: Bool) async throws {
        struct User: Decodable { let id: Int64 }
        let me = try await Self.send(session, handle, "GET", "/api/auth/me")
        let id = try JSONDecoder().decode(User.self, from: me).id
        let account = Data(SHA256.hash(data: Data("\(session.server)\n\(id)".utf8)))
        guard prompt || defaults.data(forKey: owner) == account else { return }
        guard try await apns.authorize(prompt) else { throw PushError.denied }
        await stopUpdates()
        try Task.checkCancellation()
        do {
            let (first, tokens) = try await Self.listen(apns)
            let path = devicePath
            try await Self.upload(first, session, handle, path)
            defaults.set(account, forKey: owner)
            // APNs can rotate the token without another explicit registration request.
            updates = Task { [weak session] in
                for await token in tokens {
                    guard let session, !Task.isCancelled else { break }
                    do { try await Self.upload(token, session, handle, path) }
                    catch { break }
                }
            }
        } catch {
            await Self.didFail()
            await apns.unregister()
            throw error
        }
    }

    private func stopUpdates() async {
        updates?.cancel()
        await updates?.value
        updates = nil
    }

    private func reset() async {
        registration?.cancel()
        _ = await registration?.result
        await stopUpdates()
        defaults.removeObject(forKey: owner)
        await Self.didFail()
        await apns.unregister()
    }

    /// Local logout cleanup when no authenticated request is possible.
    public func forget() async {
        guard !stopping else { return }
        stopping = true
        await reset()
        stopping = false
    }

    public func disable(session: MobileSession, handle: String) async throws {
        guard !stopping else { throw PushError.busy }
        stopping = true
        defer { stopping = false }
        await reset()
        _ = try await Self.send(session, handle, "DELETE", devicePath)
    }

    private static func upload(_ token: Data, _ session: MobileSession, _ handle: String, _ path: String) async throws {
        #if DEBUG
        let environment = "sandbox"
        #else
        let environment = "production"
        #endif
        let hex = token.map { String(format: "%02x", $0) }.joined()
        let body = try JSONEncoder().encode(["token": hex, "environment": environment])
        _ = try await send(session, handle, "PUT", path, body)
    }

    private static func send(_ session: MobileSession, _ handle: String, _ method: String,
                             _ path: String, _ body: Data? = nil) async throws -> Data {
        try Task.checkCancellation()
        var headers = ["authorization": "Bearer " + handle]
        if body != nil { headers["content-type"] = "application/json" }
        let response = try await session.request(APIRequest(method: method, path: path, headers: headers, body: body))
        switch response.status {
        case 200: return response.body
        case 409: throw PushError.otherOwner
        case 503: throw PushError.disabled
        default: throw PushError.rejected(response.status)
        }
    }
}
