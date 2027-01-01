import Foundation

/// One server and one sign-in per instance. Replace the instance after logout or expiry.
public actor MobileSession {
    private enum State {
        case anonymous, signingIn, active(handle: String, bearer: String), closed
    }
    private struct Token: Decodable { let access_token: String }
    private var state = State.anonymous
    private let endpoint: Endpoint
    nonisolated var server: String { endpoint.server }
    private let transport: any Transport
    private let vault: BiometricVault?
    private var enrolling = false

    public init(server: String) throws {
        endpoint = try Endpoint(server)
        transport = HTTPS()
        vault = .shared
    }

    init(endpoint: Endpoint, transport: any Transport, vault: BiometricVault? = nil) {
        self.endpoint = endpoint
        self.transport = transport
        self.vault = vault
    }

    deinit { transport.close() }

    public func logout() {
        if case .closed = state { return }
        state = .closed
        transport.close()
        try? vault?.forget()
    }

    public static func biometrics() -> (available: Bool, saved: Bool) {
        let vault = BiometricVault.shared
        return (vault.available, vault.saved)
    }

    /// Use before switching servers or accounts, including when there is no live session.
    public static func forget() throws { try BiometricVault.shared.forget() }

    // Bind to the exact HTTPS destination including port and path prefix.
    private func binding() throws -> String {
        guard let url = try endpoint.login(email: "", password: "").url else { throw TransportError.invalidServer }
        return url.absoluteString
    }

    public func enroll() async throws {
        guard case let .active(_, bearer) = state, let vault else { throw TransportError.invalidSession }
        guard !enrolling else { throw TransportError.busy }
        enrolling = true
        defer { enrolling = false }
        try await vault.enroll(endpoint: binding(), bearer: bearer, revision: vault.revision)
        guard case .active = state else { throw TransportError.invalidSession }
    }

    /// Restore only after an explicit unlock request. Never reuse a previous web handle.
    public func restore() async throws -> String {
        guard case .anonymous = state else { throw TransportError.busy }
        guard let vault else { throw TransportError.invalidSession }
        state = .signingIn
        defer { if case .signingIn = state { state = .anonymous } }
        let revision = vault.revision
        let bearer = try await vault.restore(endpoint: binding(), revision: revision)
        try Task.checkCancellation()
        guard case .signingIn = state, vault.revision == revision else { throw TransportError.invalidSession }
        return try activate(bearer)
    }

    /// Only the opaque handle may cross the WebView boundary.
    public func login(email: String, password: String) async throws -> String {
        try await authenticate(endpoint.login(email: email, password: password))
    }

    func finish(_ flow: BrowserFlow, callback: URL) async throws -> String {
        guard server == "https://" + BrowserFlow.host else { throw TransportError.invalidServer }
        return try await authenticate(flow.finish(callback))
    }

    private func authenticate(_ request: URLRequest) async throws -> String {
        guard case .anonymous = state else { throw TransportError.busy }
        state = .signingIn
        defer { if case .signingIn = state { state = .anonymous } }
        let response = try await transport.send(request)
        try Task.checkCancellation()
        guard case .signingIn = state else { throw TransportError.invalidSession }
        guard response.status == 200 else { throw TransportError.loginRejected(response.status) }
        guard let token = try? JSONDecoder().decode(Token.self, from: response.body)
        else { throw TransportError.invalidResponse }
        return try activate(token.access_token)
    }

    private func activate(_ bearer: String) throws -> String {
        guard !bearer.isEmpty, bearer.utf8.allSatisfy({ (33...126).contains($0) })
        else { throw TransportError.invalidResponse }
        let handle = UUID().uuidString
        state = .active(handle: handle, bearer: bearer)
        return handle
    }

    public func request(_ input: APIRequest) async throws -> APIResponse {
        guard case let .active(handle, bearer) = state else { throw TransportError.invalidSession }
        let request = try endpoint.request(input, handle: handle, bearer: bearer)
        let response = try await transport.send(request)
        try Task.checkCancellation()
        guard case .active = state else { throw TransportError.invalidSession }
        if response.status == 401 && input.headers["authorization"] != nil { logout() }
        return response
    }
}
