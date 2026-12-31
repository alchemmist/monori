import Foundation
import Testing
@testable import MonoriIOS

private actor PushTransport: Transport {
    var requests = [URLRequest]()
    let status: Int
    let user: Int
    let rotated = AsyncStream<Void>.makeStream()

    init(status: Int = 200, user: Int = 42) {
        self.status = status
        self.user = user
    }

    nonisolated func close() {}

    func login(_ server: String = "example.org/base") async throws -> (MobileSession, String) {
        let session = MobileSession(endpoint: try Endpoint(server), transport: self)
        return (session, try await session.login(email: "a", password: "b"))
    }

    func send(_ request: URLRequest) async throws -> APIResponse {
        if request.url?.lastPathComponent == "token" {
            return APIResponse(status: 200, headers: [:], body: Data(#"{"access_token":"secret"}"#.utf8))
        }
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer secret")
        requests.append(request)
        if request.url?.lastPathComponent == "me" {
            #expect(request.httpMethod == "GET")
            return APIResponse(status: 200, headers: [:], body: Data("{\"id\":\(user)}".utf8))
        }
        if requests.count == 3 { rotated.continuation.yield(()) }
        return APIResponse(status: status, headers: [:], body: Data())
    }
}

@Suite(.serialized) struct PushTests {
    let suite = UUID().uuidString

    func service(prompt: Bool = true, granted: Bool = true, token: Data = Data([0, 10, 255])) -> PushService {
        PushService(suite: suite, apns: PushRegistration(authorize: { interactive in
            #expect(interactive == prompt)
            return granted
        }, register: { PushService.didRegister(token) }, unregister: {}))
    }

    @Test(.timeLimit(.minutes(1))) func rotatesResumesAndDeletes() async throws {
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }
        let transport = PushTransport()
        let (session, handle) = try await transport.login()
        let push = service()
        try await push.resume(session: session, handle: handle)
        #expect(await transport.requests.isEmpty)
        try await push.enable(session: session, handle: handle)
        await PushService.didRegister(Data([1, 254]))
        for await _ in transport.rotated.stream { break }
        let requests = await transport.requests
        let path = try #require(requests[1].url)
        #expect(UUID(uuidString: path.lastPathComponent) != nil)
        #expect(path.absoluteString == "https://example.org/base/api/push/devices/" + path.lastPathComponent)
        #if DEBUG
        let environment = "sandbox"
        #else
        let environment = "production"
        #endif
        for (request, token) in zip(requests.dropFirst(), ["000aff", "01fe"]) {
            #expect(request.url == path)
            #expect(request.httpMethod == "PUT")
            #expect(request.value(forHTTPHeaderField: "Content-Type") == "application/json")
            let data = try #require(request.httpBody)
            #expect(try JSONDecoder().decode([String: String].self, from: data) == ["token": token, "environment": environment])
        }
        let restored = service(prompt: false)
        for (server, id) in [("example.org/base", 7), ("other.org", 42)] {
            let other = PushTransport(user: id)
            let (session, handle) = try await other.login(server)
            try await restored.resume(session: session, handle: handle)
            #expect(await other.requests.count == 1)
        }
        let (fresh, newHandle) = try await transport.login()
        try await restored.resume(session: fresh, handle: newHandle)
        try await restored.disable(session: fresh, handle: newHandle)
        await PushService.didRegister(Data([9]))
        try await restored.resume(session: fresh, handle: newHandle)
        let all = await transport.requests
        #expect(all.map(\.httpMethod) == ["GET", "PUT", "PUT", "GET", "PUT", "DELETE"])
        #expect(all.suffix(2).allSatisfy { $0.url == path })
        #expect(all.last?.httpBody == nil)
    }

    @Test(arguments: [409, 503, 401]) func failedEnrollment(status: Int) async throws {
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }
        let transport = PushTransport(status: status)
        let (session, handle) = try await transport.login()
        let push = service()
        let error: PushError = status == 409 ? .otherOwner : status == 503 ? .disabled : .rejected(status)
        await #expect(throws: error) { try await push.enable(session: session, handle: handle) }
        try await push.resume(session: session, handle: handle)
        #expect(await transport.requests.count == 2)
    }

    @Test func noTokenOrConsent() async throws {
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }
        let transport = PushTransport()
        let (session, handle) = try await transport.login()
        await #expect(throws: TransportError.invalidSession) { try await service().enable(session: session, handle: "wrong") }
        await #expect(throws: PushError.denied) { try await service(granted: false).enable(session: session, handle: handle) }
        await #expect(throws: PushError.registrationFailed) { try await service(token: Data()).enable(session: session, handle: handle) }
        #expect(await transport.requests.map(\.httpMethod) == ["GET", "GET"])
    }

    @Test(.timeLimit(.minutes(1))) func logoutWhileWaitingForAPNs() async throws {
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }
        let registered = AsyncStream<Void>.makeStream()
        let push = PushService(suite: suite, apns: PushRegistration(authorize: { _ in true },
            register: { registered.continuation.yield(()) }, unregister: {}))
        let transport = PushTransport()
        let (session, handle) = try await transport.login()
        let pending = Task { try await push.enable(session: session, handle: handle) }
        for await _ in registered.stream { break }
        await push.forget()
        await PushService.didRegister(Data([1]))
        await #expect(throws: CancellationError.self) { try await pending.value }
        try await push.resume(session: session, handle: handle)
        #expect(await transport.requests.count == 1)
    }

    @Test func eventAllowlist() {
        #expect(PushEvent(rawValue: "announcement") == .announcement)
        #expect(PushEvent(rawValue: "recurring_reminder") == .recurringReminder)
        #expect(PushEvent(rawValue: "https://example.org") == nil)
    }
}
