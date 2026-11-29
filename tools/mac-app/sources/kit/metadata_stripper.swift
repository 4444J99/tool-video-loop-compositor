import AVFoundation
import Foundation

/// Rewrites a finished clip into a fresh container that carries only the media: compressed samples
/// are copied across untouched (no re-encode) and no source metadata is handed to the writer, so
/// GPS, creation-date and device atoms cannot follow. `AVAssetExportSession` does not do this: it
/// passes MP4 `udta` location/date atoms through even with `metadata = []`.
public enum MetadataStripper {
    public static func remux(_ source: URL, to target: URL) async throws {
        try? FileManager.default.removeItem(at: target)
        let asset = AVURLAsset(url: source)
        let reader = try AVAssetReader(asset: asset)
        let writer = try AVAssetWriter(outputURL: target, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true     // faststart, like the public-demo pipeline
        writer.metadata = []
        var pairs: [(AVAssetReaderTrackOutput, AVAssetWriterInput)] = []
        for track in try await asset.load(.tracks) where track.mediaType == .video || track.mediaType == .audio {
            let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
            output.alwaysCopiesSampleData = false
            guard reader.canAdd(output) else { throw LibraryError("cannot read a \(track.mediaType.rawValue) track") }
            reader.add(output)
            let hint = try await track.load(.formatDescriptions).first
            let input = AVAssetWriterInput(mediaType: track.mediaType, outputSettings: nil, sourceFormatHint: hint)
            input.transform = try await track.load(.preferredTransform)   // keep the display rotation
            input.metadata = []
            guard writer.canAdd(input) else { throw LibraryError("cannot write a \(track.mediaType.rawValue) track") }
            writer.add(input)
            pairs.append((output, input))
        }
        guard !pairs.isEmpty else { throw LibraryError("\(source.lastPathComponent) has no audio or video track") }
        guard reader.startReading() else { throw reader.error ?? LibraryError("could not read \(source.lastPathComponent)") }
        guard writer.startWriting() else { throw writer.error ?? LibraryError("could not start writing the clean clip") }
        writer.startSession(atSourceTime: .zero)
        // Interleave: a writer withholds readiness from one input until the other catches up.
        var open = Array(pairs.indices)
        while !open.isEmpty {
            var progressed = false
            for index in open {
                let (output, input) = pairs[index]
                while input.isReadyForMoreMediaData {
                    if let sample = output.copyNextSampleBuffer() { input.append(sample); progressed = true }
                    else { input.markAsFinished(); open.removeAll { $0 == index }; progressed = true; break }
                }
            }
            if !progressed { try await Task.sleep(nanoseconds: 2_000_000) }
        }
        await writer.finishWriting()
        guard writer.status == .completed else { throw writer.error ?? LibraryError("clean remux failed") }
        guard reader.status == .completed else { throw reader.error ?? LibraryError("source read ended early") }
    }
}
