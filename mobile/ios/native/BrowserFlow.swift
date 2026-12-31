import Foundation
#if os(iOS)
import AuthenticationServices
#endif

struct BrowserFlow {
    static let host = "monori.alchemmist.xyz"
    static let callback = "https://\(host)/oidc/callback"
    let url: URL
    private let state: String
    private let transaction: String
    private let expiry = ProcessInfo.processInfo.systemUptime + 300

    static var supported: Bool {
        #if os(iOS)
        if #available(iOS 17.4, *) { return true }
        #endif
        return false
    }

    private static func one(_ name: String, _ url: URLComponents) throws -> String {
        let values = url.queryItems?.filter { $0.name == name }
        guard values?.count == 1, let value = values?.first?.value, !value.isEmpty
        else { throw TransportError.invalidResponse }
        return value
    }

    init(data: Data) throws {
        let response = try JSONDecoder().decode([String: String].self, from: data)
        guard let raw = response["url"], let parts = URLComponents(string: raw),
              parts.scheme == "https", parts.host != nil, parts.user == nil, parts.password == nil,
              parts.fragment == nil, let url = parts.url,
              try Self.one("redirect_uri", parts) == Self.callback,
              try Self.one("response_type", parts) == "code",
              try Self.one("code_challenge_method", parts) == "S256",
              let transaction = response["transaction"], !transaction.isEmpty else { throw TransportError.invalidResponse }
        _ = try Self.one("code_challenge", parts)
        self.transaction = transaction
        state = try Self.one("state", parts)
        self.url = url
    }

    func finish(_ callback: URL) throws -> URLRequest {
        guard ProcessInfo.processInfo.systemUptime < expiry, callback.absoluteString.utf8.count <= 32768,
              callback.absoluteString.split(separator: "?", maxSplits: 1).first == Substring(Self.callback),
              let parts = URLComponents(url: callback, resolvingAgainstBaseURL: false), parts.fragment == nil,
              parts.queryItems?.contains(where: { $0.name == "error" }) == false,
              try Self.one("state", parts) == state else { throw TransportError.invalidResponse }
        return try Self.request("finish", ["state": state, "transaction": transaction, "code": Self.one("code", parts)])
    }

    static func start() throws -> URLRequest { try request("start", [:]) }

    private static func request(_ action: String, _ body: [String: String]) throws -> URLRequest {
        guard let url = URL(string: "https://\(host)/api/auth/oidc/\(action)") else { throw TransportError.invalidServer }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = try JSONEncoder().encode(body)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return request
    }
}

#if os(iOS)
@available(iOS 17.4, *)
@MainActor final class SignInBrowser: NSObject, ASWebAuthenticationPresentationContextProviding {
    static let shared = SignInBrowser()
    private var browser: ASWebAuthenticationSession?
    private var window: UIWindow?

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        window ?? ASPresentationAnchor()
    }

    func cancel() { browser?.cancel() }

    func open(_ url: URL) async throws -> URL {
        guard browser == nil, let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive }),
              let key = scene.windows.first(where: { $0.isKeyWindow }) else { throw TransportError.busy }
        window = key
        defer { browser = nil; window = nil }
        return try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: url,
                callback: .https(host: BrowserFlow.host, path: "/oidc/callback")) { result, _ in
                if let result { continuation.resume(returning: result) }
                else { continuation.resume(throwing: TransportError.invalidSession) }
            }
            session.presentationContextProvider = self
            session.prefersEphemeralWebBrowserSession = true
            browser = session
            if !session.start() { continuation.resume(throwing: TransportError.invalidSession) }
        }
    }
}
#endif
