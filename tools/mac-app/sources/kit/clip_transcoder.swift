import AVFoundation
import CoreMedia
import CoreVideo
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

    /// Builds a boomerang rendition of `source`: the video plays forward then backward at a
    /// constant 30 fps and the audio plays forward, so the Studio can loop it without reverse
    /// GOP seeks. Writes a fresh MP4 into `scratch` and returns the manifest asset (carrying
    /// `fps`, `frame_count` and `seam_offset_seconds`) and the file URL.
    public static func boomerangVariant(of source: URL, scratch: URL) async throws -> (asset: ClipAsset, url: URL) {
        try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
        let asset = AVURLAsset(url: source)
        let videoTracks = try await asset.loadTracks(withMediaType: .video)
        guard let videoTrack = videoTracks.first else {
            throw LibraryError("\(source.lastPathComponent) has no video track")
        }
        let audioTracks = try await asset.loadTracks(withMediaType: .audio)
        let hasAudio = !audioTracks.isEmpty

        let size = try await videoTrack.load(.naturalSize)
        let transform = try await videoTrack.load(.preferredTransform)
        let shown = size.applying(transform)
        let width = Int(abs(shown.width).rounded())
        let height = Int(abs(shown.height).rounded())

        let fps = 30
        let timescale = CMTimeScale(fps)

        // Read every video frame as a retained pixel buffer so it can be re-emitted forward,
        // then backward.
        let reader = try AVAssetReader(asset: asset)
        let videoOutput = AVAssetReaderTrackOutput(track: videoTrack,
            outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA])
        videoOutput.alwaysCopiesSampleData = true
        guard reader.canAdd(videoOutput) else { throw LibraryError("cannot read video track") }
        reader.add(videoOutput)

        var audioOutput: AVAssetReaderTrackOutput?
        if hasAudio, let audioTrack = audioTracks.first {
            audioOutput = AVAssetReaderTrackOutput(track: audioTrack, outputSettings: [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVLinearPCMBitDepthKey: 32,
                AVLinearPCMIsFloatKey: true,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsNonInterleaved: false,
                AVSampleRateKey: 48_000.0,
                AVNumberOfChannelsKey: 2,
            ])
            guard reader.canAdd(audioOutput!) else { throw LibraryError("cannot read audio track") }
            reader.add(audioOutput!)
        }
        guard reader.startReading() else { throw reader.error ?? LibraryError("could not read \(source.lastPathComponent)") }

        var frames: [CVPixelBuffer] = []
        while let buffer = videoOutput.copyNextSampleBuffer() {
            guard let pb = CMSampleBufferGetImageBuffer(buffer) else { continue }
            frames.append(pb)
        }
        let count = frames.count
        guard count >= 2 else { throw LibraryError("\(source.lastPathComponent) is too short to boomerang") }

        // Audio PCM, interleaved stereo Float.
        var audioSamples: [Float] = []
        if let audioOutput {
            while let buffer = audioOutput.copyNextSampleBuffer() {
                guard let block = CMSampleBufferGetDataBuffer(buffer) else { continue }
                let length = CMBlockBufferGetDataLength(block)
                var samples = [Float](repeating: 0, count: length / MemoryLayout<Float>.size)
                let status = samples.withUnsafeMutableBytes { raw in
                    CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: length,
                                               destination: raw.baseAddress!)
                }
                guard status == kCMBlockBufferNoErr else { throw LibraryError("audio buffer could not be copied") }
                audioSamples.append(contentsOf: samples)
            }
        }

        // Forward frames 0..count-1, then backward frames count-2..0. The seam sits after the
        // forward half: `count` frames at 30 fps = `count / 30` seconds.
        let totalFrames = count + (count - 1)
        let samplesPerFrame = 48_000 / fps
        let neededAudioSamples = totalFrames * samplesPerFrame
        var audioFrames: [Float] = []
        if audioSamples.count >= neededAudioSamples {
            audioFrames = Array(audioSamples.prefix(neededAudioSamples))
        } else {
            audioFrames = audioSamples
            audioFrames.append(contentsOf: [Float](repeating: 0, count: neededAudioSamples - audioSamples.count))
        }

        let target = scratch.appendingPathComponent("\(UUID().uuidString).mp4")
        try? FileManager.default.removeItem(at: target)
        let writer = try AVAssetWriter(outputURL: target, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true
        writer.metadata = []

        let videoInput = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: width,
            AVVideoHeightKey: height,
        ])
        videoInput.transform = transform
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: videoInput,
            sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                kCVPixelBufferWidthKey as String: width,
                kCVPixelBufferHeightKey as String: height,
            ])
        guard writer.canAdd(videoInput) else { throw LibraryError("cannot write video track") }
        writer.add(videoInput)

        var audioInput: AVAssetWriterInput?
        if hasAudio {
            audioInput = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC,
                AVSampleRateKey: 48_000,
                AVNumberOfChannelsKey: 2,
                AVEncoderBitRateKey: 128_000,
            ])
            guard writer.canAdd(audioInput!) else { throw LibraryError("cannot write audio track") }
            writer.add(audioInput!)
        }

        guard writer.startWriting() else { throw writer.error ?? LibraryError("could not start writing the boomerang") }
        writer.startSession(atSourceTime: .zero)

        var frameIndex = 0
        var audioPosition = 0
        while frameIndex < totalFrames || audioPosition < neededAudioSamples {
            var progressed = false
            if frameIndex < totalFrames, videoInput.isReadyForMoreMediaData {
                let sourceIndex: Int
                if frameIndex < count { sourceIndex = frameIndex }
                else { sourceIndex = count - 2 - (frameIndex - count) }
                let pb = frames[sourceIndex]
                if adaptor.append(pb, withPresentationTime: CMTime(value: CMTimeValue(frameIndex), timescale: timescale)) {
                    frameIndex += 1; progressed = true
                    if frameIndex == totalFrames { videoInput.markAsFinished() }
                }
            }
            if let audioInput, audioPosition < neededAudioSamples, audioInput.isReadyForMoreMediaData {
                let chunk = min(samplesPerFrame, neededAudioSamples - audioPosition)
                let samples = Array(audioFrames[audioPosition ..< audioPosition + chunk])
                do {
                    audioInput.append(try audioSampleBuffer(samples: samples, frames: chunk, start: audioPosition))
                    audioPosition += chunk; progressed = true
                    if audioPosition >= neededAudioSamples { audioInput.markAsFinished() }
                } catch { throw error }
            }
            if !progressed { try await Task.sleep(nanoseconds: 2_000_000) }
        }
        await writer.finishWriting()
        guard writer.status == .completed else {
            throw writer.error ?? LibraryError("boomerang write failed")
        }

        let bytes = try byteCount(target)
        let id = try ContentID.of(fileAt: target)
        let facts = try await MediaProbe.facts(of: target)
        let variant = ClipAsset(id: id, width: width, height: height, bytes: bytes,
                                durationSeconds: facts.duration, audio: facts.audio,
                                fps: fps, frameCount: totalFrames,
                                seamOffsetSeconds: Double(count) / Double(fps))
        return (variant, target)
    }

    /// Makes one interleaved-stereo PCM audio sample buffer at 48 kHz.
    private static func audioSampleBuffer(samples: [Float], frames: Int, start: Int) throws -> CMSampleBuffer {
        var description = AudioStreamBasicDescription(
            mSampleRate: 48_000, mFormatID: kAudioFormatLinearPCM,
            mFormatFlags: kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked, mBytesPerPacket: 8, mFramesPerPacket: 1,
            mBytesPerFrame: 8, mChannelsPerFrame: 2, mBitsPerChannel: 32, mReserved: 0)
        var format: CMAudioFormatDescription?
        CMAudioFormatDescriptionCreate(allocator: nil, asbd: &description, layoutSize: 0, layout: nil, magicCookieSize: 0,
                                       magicCookie: nil, extensions: nil, formatDescriptionOut: &format)
        var block: CMBlockBuffer?
        let length = samples.count * MemoryLayout<Float>.size
        CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: length, blockAllocator: nil,
                                           customBlockSource: nil, offsetToData: 0, dataLength: length, flags: 0,
                                           blockBufferOut: &block)
        samples.withUnsafeBytes { raw in
            _ = CMBlockBufferReplaceDataBytes(with: raw.baseAddress!, blockBuffer: block!, offsetIntoDestination: 0,
                                              dataLength: length)
        }
        var buffer: CMSampleBuffer?
        CMAudioSampleBufferCreateReadyWithPacketDescriptions(
            allocator: nil, dataBuffer: block!, formatDescription: format!, sampleCount: frames,
            presentationTimeStamp: CMTime(value: CMTimeValue(start), timescale: 48_000),
            packetDescriptions: nil, sampleBufferOut: &buffer)
        guard let result = buffer else { throw LibraryError("could not create audio sample buffer") }
        return result
    }
}
