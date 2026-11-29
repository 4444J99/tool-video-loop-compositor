import AVFoundation
import Foundation

/// Privacy gate for clips entering the library: a clip must carry no location, creation-time or
/// device metadata. Mirrors the guarantees of `tools/media/build_public_demo.py` (container tags
/// dropped, no metadata marker bytes, no non-empty `ilst`), and fails closed on any doubt.
public enum MetadataAudit {
    /// Byte patterns that only appear when a container carries personal metadata.
    static let forbiddenMarkers: [Data] = [
        Data([0xA9, 0x78, 0x79, 0x7A]),                 // ©xyz: QuickTime/iTunes GPS atom
        Data("ISO6709".utf8),                           // location string key/value
        Data("com.apple.quicktime.".utf8),              // Apple location/make/model/software/creationdate keys
        Data("com.android.".utf8),                      // Android capture metadata keys
        Data([0xA9, 0x6D, 0x61, 0x6B]),                 // ©mak
        Data([0xA9, 0x6D, 0x6F, 0x64]),                 // ©mod
        Data([0xA9, 0x73, 0x77, 0x72]),                 // ©swr
        Data([0xA9, 0x64, 0x61, 0x79]),                 // ©day
    ]

    /// Cheap synchronous scan of the file bytes; also rejects any `ilst` that is not the empty muxer one.
    public static func byteFindings(of url: URL) throws -> [String] {
        let blob = try Data(contentsOf: url, options: .mappedIfSafe)
        var found: [String] = []
        for marker in forbiddenMarkers where blob.range(of: marker) != nil {
            found.append("metadata marker \(String(decoding: marker.map { $0 < 0x20 || $0 > 0x7E ? 0x3F : $0 }, as: UTF8.self))")
        }
        found += atomFindings(blob)
        let ilst = Data("ilst".utf8), emptyIlst = Data([0, 0, 0, 8]) + ilst
        if count(of: ilst, in: blob) != count(of: emptyIlst, in: blob) { found.append("non-empty metadata item list") }
        return found
    }

    /// Structural check of the MP4 header boxes (never the media payload, so no false hits in `mdat`):
    /// any `udta`/`meta`/`uuid`/`©xxx` atom under `moov` or its tracks, or a top-level `uuid`, is private metadata.
    static func atomFindings(_ blob: Data) -> [String] {
        var found: [String] = []
        let containers: Set<String> = ["moov", "trak", "mdia", "minf"]
        func walk(_ start: Int, _ end: Int, depth: Int) {
            var at = start
            while at + 8 <= end {
                var size = 0
                for byte in blob[blob.startIndex + at ..< blob.startIndex + at + 4] { size = size << 8 | Int(byte) }
                let kind = blob[blob.startIndex + at + 4 ..< blob.startIndex + at + 8]
                let type = String(decoding: kind.map { $0 < 0x20 || $0 > 0x7E ? 0x3F : $0 }, as: UTF8.self)
                if size == 1, at + 16 <= end {
                    size = 0
                    for byte in blob[blob.startIndex + at + 8 ..< blob.startIndex + at + 16] { size = size << 8 | Int(byte) }
                } else if size == 0 { size = end - at }
                guard size >= 8, at + size <= end else { found.append("malformed box \(type)"); return }
                if ["udta", "meta", "uuid"].contains(type) || kind.first == 0xA9 { found.append("metadata atom \(type)") }
                if depth < 5, containers.contains(type) { walk(at + 8, at + size, depth: depth + 1) }
                at += size
            }
        }
        walk(0, blob.count, depth: 0)
        return found
    }

    /// Throws when the file carries any metadata a camera would have written.
    public static func requireClean(_ url: URL) throws {
        let findings = try byteFindings(of: url)
        guard findings.isEmpty else {
            throw LibraryError("\(url.lastPathComponent) carries private metadata (\(findings.joined(separator: ", ")))")
        }
    }

    /// Asset-level check on top of the byte scan: no metadata items in any format, on the file or its tracks.
    public static func requireClean(asset: AVAsset, name: String) async throws {
        var items = try await asset.load(.metadata)
        items += try await asset.load(.commonMetadata)
        for track in try await asset.load(.tracks) { items += try await track.load(.metadata) }
        guard items.isEmpty else { throw LibraryError("\(name) still carries \(items.count) metadata items after export") }
    }

    private static func count(of needle: Data, in haystack: Data) -> Int {
        var total = 0, from = haystack.startIndex
        while let hit = haystack.range(of: needle, in: from..<haystack.endIndex) { total += 1; from = hit.upperBound }
        return total
    }
}
