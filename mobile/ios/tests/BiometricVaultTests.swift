import Foundation
import LocalAuthentication
import Testing
@testable import MonoriIOS

// No live Keychain, biometric UI, or network in host tests.
private final class FakeKeychain: VaultKeychain, @unchecked Sendable {
    let available = true
    private let lock = NSLock()
    private var items: [String: Data] = [:]
    private var prompts = 0
    private let authenticateUser: @Sendable (Int) async throws -> Void

    init(_ authenticateUser: @escaping @Sendable (Int) async throws -> Void = { _ in }) {
        self.authenticateUser = authenticateUser
    }

    var promptCount: Int { lock.withLock { prompts } }
    var empty: Bool { lock.withLock { items.isEmpty } }

    func authenticate(_ reason: String) async throws -> LAContext {
        let count = lock.withLock { prompts += 1; return prompts }
        try await authenticateUser(count)
        return LAContext()
    }

    func contains(_ account: String) -> Bool { lock.withLock { items[account] != nil } }
    func add(_ data: Data, account: String, context: LAContext) { lock.withLock { items[account] = data } }
    func clear() { lock.withLock { items.removeAll() } }
    func read(_ account: String, context: LAContext) throws -> Data {
        guard let data = lock.withLock({ items[account] }) else { throw TransportError.invalidSession }
        return data
    }
}

private struct Server: Transport {
    func close() {}
    func send(_ request: URLRequest) async throws -> APIResponse {
        if request.url?.path == "/base/api/auth/token" {
            return APIResponse(status: 200, headers: [:], body: Data(#"{"access_token":"private"}"#.utf8))
        }
        #expect(request.url?.absoluteString == "https://example.org:8443/base/api/auth/me")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer private")
        return APIResponse(status: 401, headers: [:], body: Data())
    }
}

private func session(_ vault: BiometricVault, server: String = "example.org:8443/base") throws -> MobileSession {
    MobileSession(endpoint: try Endpoint(server), transport: Server(), vault: vault)
}

private func pendingRequest(_ handle: String) -> APIRequest {
    APIRequest(method: "GET", path: "/api/auth/me", headers: ["authorization": "Bearer " + handle], body: nil)
}

@Test func optedInRestore() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let keychain = FakeKeychain()
    let vault = BiometricVault(keychain: keychain, directory: directory)
    let first = try session(vault)
    await #expect(throws: TransportError.invalidSession) { try await first.enroll() }
    let old = try await first.login(email: "a", password: "b")
    #expect(keychain.empty && !vault.saved)
    await #expect(throws: TransportError.invalidSession) { try await session(vault).restore() }
    #expect(keychain.promptCount == 0)
    try await first.enroll()
    #expect(vault.saved && keychain.promptCount == 1)
    #expect(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true)
    let marker = try String(contentsOf: directory.appendingPathComponent("account"), encoding: .utf8)
    #expect(UUID(uuidString: marker) != nil && marker != old)

    let reopened = BiometricVault(keychain: keychain, directory: directory)
    let second = try session(reopened, server: "https://example.org:8443/base/api/")
    let handle = try await second.restore()
    #expect(UUID(uuidString: handle) != nil && handle != old && keychain.promptCount == 2)
    await #expect(throws: TransportError.busy) { try await second.restore() }
    await #expect(throws: TransportError.invalidSession) { try await second.request(pendingRequest(old)) }
    #expect(try await second.request(pendingRequest(handle)).status == 401)
    #expect(keychain.empty && !reopened.saved)
    await #expect(throws: TransportError.invalidSession) { try await second.request(pendingRequest(handle)) }
}

@Test func endpointBindingAndReinstall() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let keychain = FakeKeychain()
    let vault = BiometricVault(keychain: keychain, directory: directory)
    let first = try session(vault)
    _ = try await first.login(email: "a", password: "b")
    try await first.enroll()
    for server in ["other.org:8443/base", "example.org/base", "example.org:8443/other"] {
        await #expect(throws: TransportError.invalidSession) { try await session(vault, server: server).restore() }
    }
    try FileManager.default.removeItem(at: directory)
    let reinstalled = BiometricVault(keychain: keychain, directory: directory)
    #expect(!keychain.empty && !reinstalled.saved)
    let before = keychain.promptCount
    await #expect(throws: TransportError.invalidSession) { try await session(reinstalled).restore() }
    #expect(keychain.promptCount == before)
    try reinstalled.forget()
    try reinstalled.forget()
    #expect(keychain.empty)
}

@Test func deniedPromptCanRetry() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let keychain = FakeKeychain { if $0 == 1 || $0 == 3 { throw CancellationError() } }
    let vault = BiometricVault(keychain: keychain, directory: directory)
    let first = try session(vault)
    _ = try await first.login(email: "a", password: "b")
    await #expect(throws: CancellationError.self) { try await first.enroll() }
    #expect(!vault.saved && keychain.empty)
    try await first.enroll()
    let next = try session(vault)
    await #expect(throws: CancellationError.self) { try await next.restore() }
    #expect(vault.saved)
    _ = try await next.restore()
    await next.logout()
    #expect(!vault.saved && keychain.empty)
}

@Test(arguments: [true, false], [true, false])
func interruptedPrompt(restoring: Bool, cancel: Bool) async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let started = AsyncStream<Void>.makeStream()
    let release = AsyncStream<Void>.makeStream()
    let keychain = FakeKeychain { attempt in
        if restoring && attempt == 1 { return }
        started.continuation.yield(())
        for await _ in release.stream { break }
    }
    let vault = BiometricVault(keychain: keychain, directory: directory)
    let first = try session(vault)
    _ = try await first.login(email: "a", password: "b")
    if restoring { try await first.enroll() }
    let current = try restoring ? session(vault) : first
    let pending = Task {
        if restoring { _ = try await current.restore() } else { try await current.enroll() }
    }
    for await _ in started.stream { break }
    if restoring {
        await #expect(throws: TransportError.busy) { try await current.login(email: "a", password: "b") }
    } else {
        await #expect(throws: TransportError.busy) { try await current.enroll() }
    }
    if cancel { pending.cancel() } else { await current.logout() }
    release.continuation.finish()
    if cancel {
        await #expect(throws: CancellationError.self) { try await pending.value }
        #expect(vault.saved == restoring)
    } else {
        await #expect(throws: TransportError.invalidSession) { try await pending.value }
        #expect(!vault.saved && keychain.empty)
    }
}
