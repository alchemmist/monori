import Foundation

protocol Transport: Sendable {
    func send(_ request: URLRequest) async throws -> APIResponse
    func close()
}

final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct HTTPS: Transport {
    private let session: URLSession
    private let limit: Int

    init(configuration: URLSessionConfiguration = .ephemeral, limit: Int = 64 * 1024 * 1024) {
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.timeoutIntervalForResource = 50
        configuration.timeoutIntervalForRequest = 40
        session = URLSession(configuration: configuration, delegate: NoRedirect(), delegateQueue: nil)
        self.limit = limit
    }

    func close() { session.invalidateAndCancel() }

    func send(_ request: URLRequest) async throws -> APIResponse {
        do {
            try Task.checkCancellation()
            let (bytes, response) = try await session.bytes(for: request)
            guard let http = response as? HTTPURLResponse,
                  !(300...399).contains(http.statusCode) || http.statusCode == 304
            else {
                bytes.task.cancel()
                throw TransportError.invalidResponse
            }
            var data = Data()
            for try await byte in bytes {
                guard data.count < limit else {
                    bytes.task.cancel()
                    throw TransportError.tooLarge
                }
                data.append(byte)
            }
            try Task.checkCancellation()
            var headers = [String: String]()
            for key in ["content-type", "etag", "retry-after", "content-disposition",
                        "x-monori-ledger", "x-monori-target", "x-monori-cursor", "x-monori-parent"] {
                headers[key] = http.value(forHTTPHeaderField: key)
            }
            return APIResponse(status: http.statusCode, headers: headers, body: data)
        } catch let error as TransportError { throw error }
        catch {
            try Task.checkCancellation()
            throw TransportError.network
        }
    }
}
