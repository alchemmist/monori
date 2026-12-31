import Foundation
import Testing
@testable import MonoriIOS

@Test(arguments: ["http://example.org", "https://", "user@example.org", "host/../api", "host/%2e", "host?query", "host#fragment", "host:0", "host//base"])
func rejectsServer(address: String) {
    #expect(throws: TransportError.invalidServer) { try Endpoint(address) }
}

private func api(_ path: String, _ headers: [String: String] = [:]) -> APIRequest {
    APIRequest(method: "GET", path: path, headers: headers, body: nil)
}

@Test(arguments: ["https://other/api/x", "/api/..", "/api/%2F", "/api/x#frag", "/api/\\", "/api//", "/api/auth/token", "/api/auth/oidc/exchange", "/api/auth/me/../token"])
func rejectsPath(path: String) throws {
    let endpoint = try Endpoint("example.org")
    #expect(throws: TransportError.invalidRequest) {
        try endpoint.request(api(path), handle: "id", bearer: "private")
    }
}

@Test func multipartAndRevision() throws {
    let input = try JSONDecoder().decode(APIRequest.self, from: Data(#"""
        {"method":"POST","path":"/api/import?file=a%20b","body":"AP8=",
         "headers":{"authorization":"Bearer id","if-match":"rev","cookie":"blocked",
                    "host":"other","content-type":"multipart/form-data; boundary=example"}}
        """#.utf8))
    let endpoint = try Endpoint("example.org:8443/base/api/")
    let request = try endpoint.request(input, handle: "id", bearer: "private")
    #expect(request.url?.absoluteString == "https://example.org:8443/base/api/import?file=a%20b")
    #expect(request.httpBody == Data([0, 255]))
    #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer private")
    #expect(request.value(forHTTPHeaderField: "Cookie") == nil)
    #expect(request.value(forHTTPHeaderField: "Host") == nil)
    #expect(request.value(forHTTPHeaderField: "If-Match") == "rev")
    #expect(request.value(forHTTPHeaderField: "Content-Type") == "multipart/form-data; boundary=example")
    #expect(throws: TransportError.invalidSession) {
        try endpoint.request(input, handle: "other", bearer: "private")
    }
}

private struct Synthetic: Transport {
    func close() {}
    func send(_ request: URLRequest) async throws -> APIResponse {
        if request.url?.path == "/api/auth/token" {
            #expect(request.httpBody == Data("username=a%2Bb&password=%26%3D%20".utf8))
            return APIResponse(status: 200, headers: [:], body: Data(#"{"access_token":"secret"}"#.utf8))
        }
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer secret")
        return APIResponse(status: 401, headers: [:], body: Data())
    }
}

@Test func expiresSession() async throws {
    let session = MobileSession(endpoint: try Endpoint("example.org"), transport: Synthetic())
    let handle = try await session.login(email: "a+b", password: "&= ")
    #expect(UUID(uuidString: handle) != nil)
    let input = api("/api/auth/me", ["authorization": "Bearer " + handle])
    let response = try await session.request(input)
    #expect(response.status == 401)
    await #expect(throws: TransportError.invalidSession) { try await session.request(input) }
}

private struct Paused: Transport {
    let started: AsyncStream<Void>.Continuation
    let release: AsyncStream<Void>
    func close() {}
    func send(_ request: URLRequest) async throws -> APIResponse {
        started.yield(())
        for await _ in release { break }
        return APIResponse(status: 200, headers: [:], body: Data(#"{"access_token":"late"}"#.utf8))
    }
}

@Test(arguments: [true, false])
func lateLogin(cancel: Bool) async throws {
    let started = AsyncStream<Void>.makeStream()
    let release = AsyncStream<Void>.makeStream()
    let paused = Paused(started: started.continuation, release: release.stream)
    let session = MobileSession(endpoint: try Endpoint("example.org"), transport: paused)
    let first = Task { try await session.login(email: "a", password: "b") }
    for await _ in started.stream { break }
    await #expect(throws: TransportError.busy) { try await session.login(email: "a", password: "b") }
    if cancel { first.cancel() } else { await session.logout() }
    release.continuation.finish()
    if cancel {
        await #expect(throws: CancellationError.self) { try await first.value }
    } else {
        await #expect(throws: TransportError.invalidSession) { try await first.value }
    }
    await #expect(throws: TransportError.invalidSession) { try await session.request(api("/api/auth/me")) }
}
