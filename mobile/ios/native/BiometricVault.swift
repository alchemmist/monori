import Foundation
import LocalAuthentication
import Security

protocol VaultKeychain: Sendable {
    var available: Bool { get }
    func authenticate(_ reason: String) async throws -> LAContext
    func contains(_ account: String) -> Bool
    func add(_ data: Data, account: String, context: LAContext) throws
    func read(_ account: String, context: LAContext) throws -> Data
    func clear() throws
}

private struct DeviceKeychain: VaultKeychain {
    var available: Bool {
        LAContext().canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil)
    }

    // Only invalidate() can run concurrently with the evaluation it cancels.
    private struct Prompt: @unchecked Sendable { let context = LAContext() }

    func authenticate(_ reason: String) async throws -> LAContext {
        let prompt = Prompt()
        prompt.context.localizedFallbackTitle = ""
        try await withTaskCancellationHandler {
            try Task.checkCancellation()
            guard try await prompt.context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
                                                          localizedReason: reason)
            else { throw TransportError.invalidSession }
        } onCancel: { prompt.context.invalidate() }
        return prompt.context
    }

    private func query(_ account: String? = nil, context: LAContext = LAContext()) -> [CFString: Any] {
        context.interactionNotAllowed = true
        var item: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: "io.monori.app.unlock.v1",
            kSecAttrSynchronizable: false,
            kSecUseDataProtectionKeychain: true,
            kSecUseAuthenticationContext: context,
        ]
        item[kSecAttrAccount] = account
        return item
    }

    func contains(_ account: String) -> Bool {
        // Metadata only. A status check must never read a bearer or ask for biometrics.
        let status = SecItemCopyMatching(query(account) as CFDictionary, nil)
        return status == errSecSuccess || status == errSecInteractionNotAllowed
    }

    func add(_ data: Data, account: String, context: LAContext) throws {
        guard let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly,
                                                           .biometryCurrentSet, nil)
        else { throw TransportError.invalidSession }
        var item = query(account, context: context)
        item[kSecAttrAccessControl] = access
        item[kSecValueData] = data
        guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else { throw TransportError.invalidSession }
    }

    func read(_ account: String, context: LAContext) throws -> Data {
        var item = query(account, context: context)
        item[kSecReturnData] = true
        var result: CFTypeRef?
        guard SecItemCopyMatching(item as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { throw TransportError.invalidSession }
        return data
    }

    func clear() throws {
        let status = SecItemDelete(query() as CFDictionary)
        #if targetEnvironment(simulator)
        // Unsigned Simulator archives have no access group and cannot persist an item.
        if status == errSecMissingEntitlement { return }
        #endif
        guard status == errSecSuccess || status == errSecItemNotFound else { throw TransportError.invalidSession }
    }
}

/// One enrollment across session instances. The lock serializes marker/Keychain changes,
/// never biometric prompts. A logout or replacement invalidates outstanding prompts.
final class BiometricVault: @unchecked Sendable {
    static let shared = BiometricVault(keychain: DeviceKeychain(), directory:
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("MonoriUnlock", isDirectory: true))

    private struct Credential: Codable {
        let endpoint: String
        let bearer: String
    }

    private let keychain: any VaultKeychain
    private let directory: URL
    private let lock = NSLock()
    private var generation = UUID()
    private var marker: URL { directory.appendingPathComponent("account") }
    private var account: String? {
        guard let value = try? String(contentsOf: marker, encoding: .utf8) else { return nil }
        return UUID(uuidString: value)?.uuidString
    }

    init(keychain: any VaultKeychain, directory: URL) {
        self.keychain = keychain
        self.directory = directory
    }

    var available: Bool { keychain.available }
    var saved: Bool { lock.withLock { account.map(keychain.contains) ?? false } }
    var revision: UUID { lock.withLock { generation } }

    private func clear() throws {
        generation = UUID()
        // Invalidate the app-side reference even if the device won't allow Keychain deletion.
        let removal = Result { try FileManager.default.removeItem(at: marker) }
        try keychain.clear()
        if case let .failure(error) = removal, (error as? CocoaError)?.code != .fileNoSuchFile { throw error }
    }

    func forget() throws { try lock.withLock { try clear() } }

    func enroll(endpoint: String, bearer: String, revision: UUID) async throws {
        let context = try await keychain.authenticate(Locale.preferredLanguages.first?.hasPrefix("ru") == true
            ? "Включить вход в Monori по биометрии" : "Enable biometric sign-in to Monori")
        defer { context.invalidate() }
        try lock.withLock {
            try Task.checkCancellation()
            guard generation == revision else { throw TransportError.invalidSession }
            let data = try JSONEncoder().encode(Credential(endpoint: endpoint, bearer: bearer))
            // Keychain items may survive uninstall. Keep only a fresh random lookup ID
            // in the app container and never search for credentials without it.
            var folder = directory
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try folder.setResourceValues(values)
            try clear()
            let id = UUID().uuidString
            try keychain.add(data, account: id, context: context)
            do {
                try Task.checkCancellation()
                try Data(id.utf8).write(to: marker, options: .atomic)
            } catch {
                try? keychain.clear()
                throw error
            }
        }
    }

    func restore(endpoint: String, revision: UUID) async throws -> String {
        guard saved else { throw TransportError.invalidSession }
        let context = try await keychain.authenticate(Locale.preferredLanguages.first?.hasPrefix("ru") == true
            ? "Разблокировать Monori" : "Unlock Monori")
        defer { context.invalidate() }
        return try lock.withLock {
            try Task.checkCancellation()
            guard generation == revision, let account else { throw TransportError.invalidSession }
            let data = try keychain.read(account, context: context)
            guard let saved = try? JSONDecoder().decode(Credential.self, from: data),
                  saved.endpoint == endpoint else { throw TransportError.invalidSession }
            return saved.bearer
        }
    }
}
