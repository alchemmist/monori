import Foundation

/// One server and one sign-in per instance. Replace the instance after logout or expiry.
public actor MobileSession {
    private enum State {
        case anonymous, signingIn, active(handle: String, bearer: String), closed
    }
    private struct Token: Decodable { let access_token: String }
    private var state = State.anonymous
    private let endpoint: Endpoint
    private let transport: any Transport

    public init(server: String) throws {
        endpoint = try Endpoint(server)
        transport = HTTPS()
    }

    init(endpoint: Endpoint, transport: any Transport) {
        self.endpoint = endpoint
        self.transport = transport
    }

    deinit { transport.close() }

    public func logout() {
        state = .closed
        transport.close()
    }

    /// Only the opaque handle may cross the WebView boundary.
    public func login(email: String, password: String) async throws -> String {
        guard case .anonymous = state else { throw TransportError.busy }
        state = .signingIn
        defer { if case .signingIn = state { state = .anonymous } }
        let response = try await transport.send(endpoint.login(email: email, password: password))
        try Task.checkCancellation()
        guard case .signingIn = state else { throw TransportError.invalidSession }
        guard response.status == 200 else { throw TransportError.loginRejected(response.status) }
        guard let token = try? JSONDecoder().decode(Token.self, from: response.body),
              !token.access_token.isEmpty,
              token.access_token.utf8.allSatisfy({ (33...126).contains($0) })
        else { throw TransportError.invalidResponse }
        let handle = UUID().uuidString
        state = .active(handle: handle, bearer: token.access_token)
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
