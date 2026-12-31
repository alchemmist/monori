import Foundation
import Testing
@testable import MonoriIOS

private actor PushTransport: Transport {
    var requests = [URLRequest]()
    let status: Int?
    let meStatus: Int
    let user: Int
    let rotated = AsyncStream<Void>.makeStream()
    var offline = false

    init(status: Int? = 200, user: Int = 42, meStatus: Int = 200) {
        self.status = status
        self.user = user
        self.meStatus = meStatus
    }

    func disconnect() { offline = true }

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
        if offline { throw TransportError.network }
        if request.url?.lastPathComponent == "me" {
            #expect(request.httpMethod == "GET")
            return APIResponse(status: meStatus, headers: [:], body: Data("{\"id\":\(user)}".utf8))
        }
        guard let status else { throw TransportError.network }
        if requests.count == 3 { rotated.continuation.yield(()) }
        return APIResponse(status: status, headers: [:], body: Data())
    }
}

@Suite(.serialized) struct PushTests {
    let suite = UUID().uuidString

    private var directory: URL { FileManager.default.temporaryDirectory.appendingPathComponent(suite) }

    func service(prompt: Bool = true, granted: Bool = true, token: Data = Data([0, 10, 255]),
                 unregister: @escaping @MainActor @Sendable () -> Void = {}) -> PushService {
        PushService(suite: suite, apns: PushRegistration(authorize: { interactive in
            #expect(interactive == prompt)
            return granted
        }, register: { PushService.didRegister(token) }, unregister: unregister))
    }

    @Test(.timeLimit(.minutes(1))) func rotatesResumesAndDeletes() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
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
        let next = PushTransport()
        let (fresh, newHandle) = try await next.login()
        try await restored.resume(session: fresh, handle: newHandle)
        await PushService.didRegister(Data([8]))
        for await _ in next.rotated.stream { break }
        try await restored.disable(session: fresh, handle: newHandle)
        await PushService.didRegister(Data([9]))
        try await restored.resume(session: fresh, handle: newHandle)
        let all = await next.requests
        #expect(all.map(\.httpMethod) == ["GET", "PUT", "PUT", "DELETE"])
        #expect(all.dropFirst().allSatisfy { $0.url == path })
        #expect(all.last?.httpBody == nil)
        #expect(await transport.requests.count == 3)
    }

    @Test func logoutWithoutOptIn() async throws {
        let transport = PushTransport()
        let (session, handle) = try await transport.login()
        let push = service()
        try await push.disable(session: session, handle: handle)
        await push.forget()
        #expect(await transport.requests.isEmpty)
        #expect(!FileManager.default.fileExists(atPath: directory.path))
    }

    @Test(arguments: ["example.org/base", "example.org/other", "other.org"])
    func ownerMismatchRetiresConsent(server: String) async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let first = PushTransport()
        let (session, handle) = try await first.login()
        try await service().enable(session: session, handle: handle)
        let path = try #require(await first.requests.last?.url)
        try await confirmation("Unregister stale delivery") { stopped in
            let other = PushTransport(user: server == "example.org/base" ? 7 : 42)
            let (fresh, token) = try await other.login(server)
            try await service(unregister: { stopped() }).resume(session: fresh, handle: token)
            await PushService.didRegister(Data([2]))
            #expect(await other.requests.allSatisfy { $0.httpMethod == "GET" })
        }
        let (owner, token) = try await first.login()
        try await service().resume(session: owner, handle: token)
        #expect(await first.requests.map(\.httpMethod) == ["GET", "PUT", "GET", "DELETE"])
        #expect(await first.requests.last?.url == path)
    }

    @Test func offlineLogoutRetriesOnlyForOwner() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let first = PushTransport()
        let (session, handle) = try await first.login()
        let push = service()
        try await push.enable(session: session, handle: handle)
        let path = try #require(await first.requests.last?.url)
        #expect(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true)
        await first.disconnect()
        await #expect(throws: TransportError.network) { try await push.disable(session: session, handle: handle) }
        await session.logout()
        await push.forget()
        for (server, id) in [("example.org/base", 7), ("other.org", 42)] {
            let other = PushTransport(user: id)
            let (fresh, token) = try await other.login(server)
            let restored = service()
            try await restored.resume(session: fresh, handle: token)
            try await restored.disable(session: fresh, handle: token)
            #expect(await other.requests.allSatisfy { $0.httpMethod == "GET" })
        }
        let failed = PushTransport(status: 503)
        let (retry, token) = try await failed.login()
        await #expect(throws: PushError.disabled) { try await service().resume(session: retry, handle: token) }
        #expect(await failed.requests.last?.url == path)
        let next = PushTransport()
        let (owner, fresh) = try await next.login()
        try await service().resume(session: owner, handle: fresh)
        try await service().resume(session: owner, handle: fresh)
        #expect(await next.requests.map(\.httpMethod) == ["GET", "DELETE"])
        #expect(await next.requests.last?.url == path)
    }

    @Test func distinctServersKeepIndependentRevocations() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        var paths = [URL]()
        let servers = ["example.org", "other.org"]
        for server in servers {
            let transport = PushTransport()
            let (session, handle) = try await transport.login(server)
            let push = service()
            try await push.enable(session: session, handle: handle)
            paths.append(try #require(await transport.requests.last?.url))
            await push.forget()
        }
        #expect(paths[0].lastPathComponent != paths[1].lastPathComponent)
        for (server, path) in zip(servers, paths) {
            let transport = PushTransport()
            let (session, handle) = try await transport.login(server)
            try await service().resume(session: session, handle: handle)
            #expect(await transport.requests.map(\.httpMethod) == ["GET", "DELETE"])
            #expect(await transport.requests.last?.url == path)
        }
    }

    @Test func lostEnrollmentResponseDoesNotGrantConsent() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let first = PushTransport(status: nil)
        let (session, handle) = try await first.login()
        await #expect(throws: TransportError.network) { try await service().enable(session: session, handle: handle) }
        let path = try #require(await first.requests.last?.url)
        let next = PushTransport()
        let (owner, fresh) = try await next.login()
        try await service().resume(session: owner, handle: fresh)
        #expect(await next.requests.map(\.httpMethod) == ["GET", "DELETE"])
        #expect(await next.requests.last?.url == path)
    }

    @Test func refreshFailurePreservesVerifiedRegistration() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let (session, handle) = try await PushTransport().login()
        try await service().enable(session: session, handle: handle)
        let (fresh, token) = try await PushTransport(status: 503).login()
        await confirmation("Keep existing registration", expectedCount: 0) { stopped in
            let push = service(prompt: false, token: Data([2]), unregister: { stopped() })
            await #expect(throws: PushError.disabled) { try await push.resume(session: fresh, handle: token) }
        }
    }

    @Test func expiredLoginUnregistersAndReportsUnauthorized() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let (session, handle) = try await PushTransport().login()
        try await service().enable(session: session, handle: handle)
        let (expired, token) = try await PushTransport(meStatus: 401).login()
        await confirmation("Unregister on unverified identity") { stopped in
            let push = service(unregister: { stopped() })
            await #expect(throws: PushError.rejected(401)) { try await push.resume(session: expired, handle: token) }
        }
    }

    @Test(arguments: [409, 503, 401]) func failedEnrollment(status: Int) async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let transport = PushTransport(status: status)
        let (session, handle) = try await transport.login()
        let push = service()
        let error: PushError = status == 409 ? .otherOwner : status == 503 ? .disabled : .rejected(status)
        await #expect(throws: error) { try await push.enable(session: session, handle: handle) }
        try await push.resume(session: session, handle: handle)
        #expect(await transport.requests.count == 2)
    }

    @Test func noTokenOrConsent() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
        let transport = PushTransport()
        let (session, handle) = try await transport.login()
        await #expect(throws: TransportError.invalidSession) { try await service().enable(session: session, handle: "wrong") }
        await #expect(throws: PushError.denied) { try await service(granted: false).enable(session: session, handle: handle) }
        await #expect(throws: PushError.registrationFailed) { try await service(token: Data()).enable(session: session, handle: handle) }
        #expect(await transport.requests.map(\.httpMethod) == ["GET", "GET"])
    }

    @Test(.timeLimit(.minutes(1))) func logoutWhileWaitingForAPNs() async throws {
        defer { try? FileManager.default.removeItem(at: directory) }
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
