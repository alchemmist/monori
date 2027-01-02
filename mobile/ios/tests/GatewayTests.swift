import Foundation
import Testing
@testable import MonoriIOS

@Test(arguments: ["/api/auth/token", "/api/auth/register", "/api/auth/oidc/exchange", "/api/mcp-token",
                  "/api/admin", "/api/push/devices/device", "/api/connections", "/api/demo-data"])
func privateRoutes(path: String) {
    #expect(!IOSGateway.allowed(APIRequest(method: "POST", path: path, headers: [:], body: nil)))
}

@Test func registrationContract() throws {
    let endpoint = try Endpoint("example.org/prefix/api")
    #expect(endpoint.server == "https://example.org/prefix")
    #expect(try endpoint.status().url?.path == "/prefix/api/auth/oidc/status")
    let request = try endpoint.register(email: "a@example.org", password: "a&b+cd=1")
    #expect(request.url?.path == "/prefix/api/auth/register")
    #expect(request.httpMethod == "POST")
    let body = try JSONDecoder().decode([String: String].self, from: #require(request.httpBody))
    #expect(body == ["email": "a@example.org", "password": "a&b+cd=1"])
}

@Test func malformedCommandsDoNotReflectInput() async {
    let gateway = IOSGateway()
    for payload in [#"{"action":"login","password":"private"}"#, #"{"action":"private"}"#, "private"] {
        let response = await gateway.call(payload)
        #expect(response.contains("error"))
        #expect(!response.contains("private"))
    }
}

@Test func demoSealsGateway() async {
    let gateway = IOSGateway()
    #expect(await gateway.call(#"{"action":"demo"}"#) == "{}")
    #expect(await gateway.call(#"{"action":"biometrics"}"#).contains("error"))
}

@Test func browserCallback() throws {
    let data = try JSONEncoder().encode(["url": "https://identity.example.org/?state=original&code_challenge=test&code_challenge_method=S256&response_type=code&redirect_uri=\(BrowserFlow.callback)", "transaction": "synthetic"])
    let flow = try BrowserFlow(data: data)
    let callback = BrowserFlow.callback + "?state=original&code=ok"
    let request = try flow.finish(#require(URL(string: callback)))
    #expect(request.url?.path == "/api/auth/oidc/finish")
    for invalid in [callback + "&code=again", callback + "&error=no", callback + "#fragment",
                    callback + "&state=original", callback.replacingOccurrences(of: "original", with: "changed"),
                    callback.replacingOccurrences(of: BrowserFlow.host, with: "example.org")] {
        let url = try #require(URL(string: invalid))
        #expect(throws: TransportError.invalidResponse) { try flow.finish(url) }
    }
}

@Test func workspaceContracts() throws {
    let endpoint = try Endpoint("example.invalid")
    let key = UUID().uuidString
    for (method, path) in [("GET", "/api/snapshot"), ("PUT", "/api/dashboard/layout?owner_id=2"),
                           ("PATCH", "/api/announcements"), ("DELETE", "/api/announcements/id"),
                           ("GET", "/api/currencies"), ("POST", "/api/transactions"), ("POST", "/api/transfers")] {
        let input = APIRequest(method: method, path: path, headers: ["idempotency-key": key], body: nil)
        #expect(IOSGateway.allowed(input))
        let request = try endpoint.request(input, handle: "opaque", bearer: "synthetic")
        #expect(request.value(forHTTPHeaderField: "Idempotency-Key") == (method == "POST" ? key : nil))
    }
}
