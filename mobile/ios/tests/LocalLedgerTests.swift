#if os(macOS)
import Foundation
import Testing
@testable import MonoriIOS

// Test target only. The loopback port belongs to scripts/ios/integration.py.
private struct Loopback: Transport {
    let port: UInt16
    let client = HTTPS()
    func close() { client.close() }
    func send(_ original: URLRequest) async throws -> APIResponse {
        guard let url = original.url, url.host == "test.invalid",
              var parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        else { throw TransportError.invalidRequest }
        parts.scheme = "http"
        parts.host = "127.0.0.1"
        parts.port = Int(port)
        var request = original
        request.url = parts.url
        return try await client.send(request)
    }
}

private struct Account: Decodable { let id: Int }
private struct Row: Decodable { let amount: Int; let date: String }
private struct Ledger: Decodable { let accounts: [Account]; let transactions: [Row] }

@Test(.enabled(if: ProcessInfo.processInfo.environment["MONORI_TEST_PORT"] != nil))
func localLedger() async throws {
    let port = try #require(UInt16(ProcessInfo.processInfo.environment["MONORI_TEST_PORT"] ?? ""))
    let endpoint = try Endpoint("test.invalid")
    let password = UUID().uuidString
    func login(_ email: String, create: Bool) async throws -> (MobileSession, String) {
        let transport = Loopback(port: port)
        if create {
            let response = try await transport.send(endpoint.register(email: email, password: password))
            try #require(response.status == 200)
        }
        let session = MobileSession(endpoint: endpoint, transport: transport)
        return (session, try await session.login(email: email, password: password))
    }
    let (a, handle) = try await login("first@example.invalid", create: true)
    func read(_ session: MobileSession, _ handle: String) async throws -> Ledger {
        let result = try await session.request(APIRequest(method: "GET", path: "/api/snapshot",
            headers: ["authorization": "Bearer " + handle], body: nil))
        try #require(result.status == 200)
        return try JSONDecoder().decode(Ledger.self, from: result.body)
    }
    let initial = try await read(a, handle)
    let account = try #require(initial.accounts.first).id
    let headers = ["authorization": "Bearer " + handle, "content-type": "application/json",
                   "idempotency-key": UUID().uuidString]
    let create = APIRequest(method: "POST", path: "/api/transactions", headers: headers,
        body: Data("{\"accountId\":\(account),\"amount\":-10050,\"date\":\"2024-02-29\"}".utf8))
    let result = try await a.request(create)
    try #require(result.status == 200)
    let id = try JSONDecoder().decode(Account.self, from: result.body).id
    // A replay of the exact request after a lost response must return the same receipt.
    let replay = try await a.request(create)
    #expect(replay.status == 200)
    #expect(replay.body == result.body)
    let rows = try await read(a, handle).transactions
    #expect(rows.count == 1)
    #expect(rows.first?.amount == -10050)
    #expect(rows.first?.date.hasPrefix("2024-02-29") == true)
    await a.logout()
    await #expect(throws: TransportError.invalidSession) { try await a.request(create) }
    let (b, other) = try await login("second@example.invalid", create: true)
    #expect(try await read(b, other).transactions.isEmpty)
    let (again, restored) = try await login("first@example.invalid", create: false)
    #expect(try await read(again, restored).transactions.count == 1)
    let path = "/api/transactions/\(id)"
    let current = ["authorization": "Bearer " + restored, "content-type": "application/json"]
    let edit = APIRequest(method: "PATCH", path: path, headers: current,
                          body: Data(#"{"amount":-1,"date":"2025-01-01"}"#.utf8))
    #expect(try await again.request(edit).status == 200)
    #expect(try await read(again, restored).transactions.first?.amount == -1)
    let delete = APIRequest(method: "DELETE", path: path, headers: current, body: nil)
    #expect(try await again.request(delete).status == 200)
    #expect(try await read(again, restored).transactions.isEmpty)
}
#endif
