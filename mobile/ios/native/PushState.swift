import CryptoKit
import Foundation

/// Keys are hashes of the approved server and user ID. Only the active owner has consent;
/// all other installation IDs are retained solely for an authenticated DELETE.
struct PushState: Codable {
    struct Installation: Codable {
        let server: Data
        let id: UUID
        var path: String { "/api/push/devices/" + id.uuidString.lowercased() }
    }

    var active: Data?
    var installations = [Data: Installation]()

    static func hash(_ value: String) -> Data { Data(SHA256.hash(data: Data(value.utf8))) }

    func knows(_ server: String) -> Bool {
        let key = Self.hash(server)
        return installations.values.contains { $0.server == key }
    }

    static func load(from directory: URL) throws -> Self {
        do {
            let data = try Data(contentsOf: directory.appendingPathComponent("registrations"))
            return try JSONDecoder().decode(Self.self, from: data)
        } catch CocoaError.fileReadNoSuchFile {
            return Self()
        }
    }

    func save(to directory: URL) throws {
        var folder = directory
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try folder.setResourceValues(values)
        try JSONEncoder().encode(self).write(to: folder.appendingPathComponent("registrations"), options: .atomic)
    }
}
