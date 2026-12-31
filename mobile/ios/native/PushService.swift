import Foundation

/// One instance for the native gateway. Persist consent, never the APNs token or session.
public actor PushService {
    private let directory: URL
    private let apns: PushRegistration
    private weak var verifiedSession: MobileSession?
    private var verifiedOwner: Data?
    private var registration: Task<Void, Error>?
    private var updates: Task<Void, Never>?
    private var stopping = false

    public init() {
        directory = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("MonoriPush", isDirectory: true)
        apns = .live
    }

    init(suite: String, apns: PushRegistration) {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
        self.apns = apns
    }

    public func enable(session: MobileSession, handle: String) async throws {
        try await connect(session, handle, prompt: true)
    }

    /// Reconcile every sign-in without prompting or inheriting another account's consent.
    public func resume(session: MobileSession, handle: String) async throws {
        try await connect(session, handle, prompt: false)
    }

    private func connect(_ session: MobileSession, _ handle: String, prompt: Bool) async throws {
        guard registration == nil, !stopping else { throw PushError.busy }
        let task = Task { try await register(session, handle, prompt: prompt) }
        registration = task
        defer { registration = nil }
        try await withTaskCancellationHandler { try await task.value } onCancel: { task.cancel() }
    }

    private func owner(_ session: MobileSession, _ handle: String) async throws -> Data {
        // A MobileSession has exactly one sign-in. Don't require a second round-trip at logout.
        if verifiedSession === session, let verifiedOwner { return verifiedOwner }
        struct User: Decodable { let id: Int64 }
        let me = try await Self.send(session, handle, "GET", "/api/auth/me")
        let id = try JSONDecoder().decode(User.self, from: me).id
        let account = PushState.hash("\(session.server)\n\(id)")
        verifiedSession = session
        verifiedOwner = account
        return account
    }

    private func loadState() async throws -> PushState {
        await stopUpdates()
        do { return try PushState.load(from: directory) }
        catch {
            await unregister()
            throw error
        }
    }

    private func retire(_ state: inout PushState) async throws {
        guard state.active != nil else { return }
        state.active = nil
        let write = Result { try state.save(to: directory) }
        await unregister()
        try write.get()
    }

    private func revoke(_ state: inout PushState, _ account: Data,
                        _ session: MobileSession, _ handle: String) async throws {
        guard let device = state.installations[account] else { return }
        _ = try await Self.send(session, handle, "DELETE", device.path)
        state.installations[account] = nil
        try state.save(to: directory)
    }

    private func register(_ session: MobileSession, _ handle: String, prompt: Bool) async throws {
        var state = try await loadState()
        if let active = state.active, state.installations[active]?.server != PushState.hash(session.server) {
            try await retire(&state)
        }
        guard prompt || state.knows(session.server) else { return }
        let account: Data
        do { account = try await owner(session, handle) }
        catch {
            // Don't leave delivery running for an unverified login.
            if state.active != nil { await unregister() }
            throw error
        }
        if state.active != account {
            try await retire(&state)
            try await revoke(&state, account, session, handle)
        }
        let existing = state.installations[account]
        guard prompt || existing != nil else { return }
        try Task.checkCancellation()
        guard try await apns.authorize(prompt) else { throw PushError.denied }
        try Task.checkCancellation()
        do {
            let (first, tokens) = try await Self.listen(apns)
            let path: String
            if let existing {
                path = existing.path
                try await Self.upload(first, session, handle, path)
            } else {
                path = try await enroll(first, session, handle, account, state)
            }
            // APNs can rotate the token without another explicit registration request.
            updates = Task { [weak session] in
                for await token in tokens {
                    guard let session, !Task.isCancelled else { break }
                    do { try await Self.upload(token, session, handle, path) }
                    catch { break }
                }
            }
        } catch {
            if existing == nil { await unregister() }
            else { await Self.didFail() }
            throw error
        }
    }

    private func enroll(_ token: Data, _ session: MobileSession, _ handle: String,
                        _ account: Data, _ state: PushState) async throws -> String {
        let device = PushState.Installation(server: PushState.hash(session.server), id: UUID())
        // A lost response can mask a committed PUT. Stage cleanup, not consent, before sending.
        var next = state
        next.installations[account] = device
        try next.save(to: directory)
        do {
            try await Self.upload(token, session, handle, device.path)
        } catch let error as PushError {
            try state.save(to: directory)
            throw error
        }
        next.active = account
        try next.save(to: directory)
        return device.path
    }

    private func stopUpdates() async {
        updates?.cancel()
        await updates?.value
        updates = nil
    }

    private func unregister() async {
        await Self.didFail()
        await apns.unregister()
    }

    private func reset() async throws -> PushState {
        registration?.cancel()
        _ = await registration?.result
        var state = try await loadState()
        try await retire(&state)
        return state
    }

    /// Local logout cleanup when no authenticated request is possible.
    public func forget() async {
        guard !stopping else { return }
        stopping = true
        _ = try? await reset()
        stopping = false
    }

    public func disable(session: MobileSession, handle: String) async throws {
        guard !stopping else { throw PushError.busy }
        stopping = true
        defer { stopping = false }
        var state = try await reset()
        guard state.knows(session.server) else { return }
        let account = try await owner(session, handle)
        try await revoke(&state, account, session, handle)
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
