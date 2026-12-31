import Foundation
import Testing
@testable import MonoriIOS

private final class Fixture: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let url = request.url!
        let status = Int(url.lastPathComponent)!
        let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: [
            "ETag": "revision", "X-Monori-Ledger": "9007199254740993",
            "Set-Cookie": "private", "Authorization": "private",
        ])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        if status != 304 { client?.urlProtocol(self, didLoad: Data([255, 0])) }
        client?.urlProtocolDidFinishLoading(self)
    }
}

private func fixture(limit: Int = 2) -> HTTPS {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [Fixture.self]
    return HTTPS(configuration: configuration, limit: limit)
}

@Test(arguments: [200, 304, 409, 429, 500])
func preservesHTTP(status: Int) async throws {
    let transport = fixture()
    defer { transport.close() }
    let result = try await transport.send(URLRequest(url: URL(string: "https://example.org/\(status)")!))
    #expect(result.status == status)
    #expect(result.headers == ["etag": "revision", "x-monori-ledger": "9007199254740993"])
    #expect(result.body == (status == 304 ? Data() : Data([255, 0])))
}

@Test func boundedResponse() async {
    let transport = fixture(limit: 1)
    defer { transport.close() }
    await #expect(throws: TransportError.tooLarge) {
        try await transport.send(URLRequest(url: URL(string: "https://example.org/200")!))
    }
    await #expect(throws: TransportError.invalidResponse) {
        try await transport.send(URLRequest(url: URL(string: "https://example.org/302")!))
    }
}
