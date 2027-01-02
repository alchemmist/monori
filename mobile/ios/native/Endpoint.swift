import Foundation

public enum TransportError: Error, Equatable {
    case invalidServer, invalidRequest, invalidSession, busy, tooLarge, invalidResponse
    case loginRejected(Int)
    case network
}

public struct APIRequest: Decodable, Sendable {
    let method: String
    let path: String
    let headers: [String: String]
    let body: Data?
}

public struct APIResponse: Encodable, Sendable {
    let status: Int
    let headers: [String: String]
    let body: Data
}

struct Endpoint: Sendable {
    private let base: String

    init(_ address: String) throws {
        let raw = address.contains("://") ? address : "https://" + address
        guard !raw.contains(where: { $0.isWhitespace || "@?#\\%".contains($0) }),
              let parts = URLComponents(string: raw), parts.scheme == "https",
              let host = parts.host, !host.isEmpty, !host.hasPrefix("."),
              (1...65535).contains(parts.port ?? 443),
              let authority = raw.dropFirst(8).split(separator: "/").first, !authority.hasSuffix(":"),
              !parts.path.contains("//"), parts.path.split(separator: "/").allSatisfy(Self.segment),
              let url = parts.url else { throw TransportError.invalidServer }
        base = (url.lastPathComponent == "api" ? url : url.appendingPathComponent("api"))
            .absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    }

    private static func segment(_ value: Substring) -> Bool {
        value != "." && value != ".." && value.allSatisfy {
            $0.isASCII && ($0.isLetter || $0.isNumber || "-_.~".contains($0))
        }
    }

    var server: String { String(base.dropLast(4)) }

    func status() throws -> URLRequest {
        guard let url = URL(string: base + "/auth/oidc/status") else { throw TransportError.invalidServer }
        return URLRequest(url: url)
    }

    func register(email: String, password: String) throws -> URLRequest {
        guard let url = URL(string: base + "/auth/register") else { throw TransportError.invalidServer }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = try JSONEncoder().encode(["email": email, "password": password])
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return request
    }

    func login(email: String, password: String) throws -> URLRequest {
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
        guard let url = URL(string: base + "/auth/token"),
              let user = email.addingPercentEncoding(withAllowedCharacters: allowed),
              let secret = password.addingPercentEncoding(withAllowedCharacters: allowed)
        else { throw TransportError.invalidRequest }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = Data("username=\(user)&password=\(secret)".utf8)
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        return request
    }

    func request(_ input: APIRequest, handle: String, bearer: String) throws -> URLRequest {
        let path = input.path.prefix { $0 != "?" }
        guard path.hasPrefix("/api/"), !path.contains("//"), path.count > 5,
              path.split(separator: "/").allSatisfy(Self.segment),
              path.split(separator: "/")[1].lowercased() != "auth" || path == "/api/auth/me",
              !input.path.contains(where: { "#\\".contains($0) || $0.isWhitespace }),
              ["GET", "POST", "PUT", "PATCH", "DELETE"].contains(input.method),
              input.method != "GET" || input.body == nil,
              let url = URL(string: base + input.path.dropFirst(4))
        else { throw TransportError.invalidRequest }
        var request = URLRequest(url: url)
        request.httpMethod = input.method
        request.httpBody = input.body
        for (name, value) in input.headers {
            guard value.utf8.allSatisfy({ $0 >= 32 && $0 != 127 }) else { throw TransportError.invalidRequest }
            switch name {
            case "idempotency-key":
                guard UUID(uuidString: value) != nil else { throw TransportError.invalidRequest }
                if input.method == "POST", path == "/api/transactions" || path == "/api/transfers" {
                    request.setValue(value, forHTTPHeaderField: name)
                }
            case "authorization":
                guard value == "Bearer " + handle else { throw TransportError.invalidSession }
                request.setValue("Bearer " + bearer, forHTTPHeaderField: name)
            case "accept", "content-type", "if-match", "if-none-match", "x-monori-tab":
                request.setValue(value, forHTTPHeaderField: name)
            default: continue
            }
        }
        return request
    }
}
