import AVFoundation
import Foundation

/// Turns an arbitrary local video into an MP4 the library accepts (at most 64 MiB, at most 4096 px).
public enum ClipTranscoder {
    public static let presets = [AVAssetExportPreset1920x1080, AVAssetExportPreset1280x720, AVAssetExportPreset640x480]

    /// Always returns a re-exported copy in `scratch` with all source metadata (GPS, creation date,
    /// device) removed. A camera MP4 that "already fits" is NOT passed through: it would carry its
    /// location tags straight into the library.
    public static func prepare(_ source: URL, scratch: URL) async throws -> URL {
        try await export(asset: AVURLAsset(url: source), scratch: scratch)
    }

    /// An MP4 can be used as it is only when it already meets every library bound.
    public static func needsExport(width: Int, height: Int, bytes: Int) -> Bool {
        !((1...LibraryLimits.maxSide).contains(width) && (1...LibraryLimits.maxSide).contains(height)
            && (1...LibraryLimits.maxClipBytes).contains(bytes))
    }

    static func byteCount(_ url: URL) throws -> Int {
        (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.intValue ?? 0
    }

    static func fits(_ url: URL) throws -> Bool {
        let bytes = (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.intValue ?? 0
        return bytes > 0 && bytes <= LibraryLimits.maxClipBytes
    }

    /// Try each preset from large to small until one fits the library's size bound.
    public static func export(asset: AVAsset, scratch: URL) async throws -> URL {
        try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
        var lastError: Error = LibraryError("no export preset produced a usable clip")
        for preset in presets {
            guard let session = AVAssetExportSession(asset: asset, presetName: preset) else { continue }
            let target = scratch.appendingPathComponent("\(UUID().uuidString).mp4")
            session.outputURL = target
            session.outputFileType = .mp4
            session.shouldOptimizeForNetworkUse = true
            session.metadata = []
            session.metadataItemFilter = .forSharing()
            await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
                session.exportAsynchronously { done.resume() }
            }
            if session.status == .completed {
                // The export session passes MP4 location/date atoms through, so remux the media into a
                // fresh container with no metadata, then prove the result clean. Fail closed on any doubt.
                let clean = scratch.appendingPathComponent("\(UUID().uuidString).mp4")
                defer { try? FileManager.default.removeItem(at: clean) }
                try await MetadataStripper.remux(target, to: clean)
                try FileManager.default.removeItem(at: target)
                try FileManager.default.moveItem(at: clean, to: target)
            }
            if session.status == .completed, try fits(target) {
                try MetadataAudit.requireClean(target)
                try await MetadataAudit.requireClean(asset: AVURLAsset(url: target), name: target.lastPathComponent)
                let (width, height) = try await MediaProbe.displaySize(of: target)
                if !needsExport(width: width, height: height, bytes: try byteCount(target)) { return target }
            }
            lastError = session.error ?? LibraryError("export at \(preset) exceeded the clip size bound")
            try? FileManager.default.removeItem(at: target)
        }
        throw lastError
    }
}
