#if canImport(Photos)
import AVFoundation
import Foundation
import Photos

/// Reads videos from the user's Photos library with PhotoKit and turns them into library clips.
/// Nothing is written back to Photos; originals stay where they are.
public final class PhotosImporter {
    private let store: LibraryStore
    public init(store: LibraryStore) { self.store = store }

    public static func requestAccess() async -> Bool {
        let status = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        return status == .authorized || status == .limited
    }

    /// Albums that hold videos: the user's own albums and folders' albums, plus the smart albums a
    /// person would pick from (Favourites, Recently Added, Slo-mo, Time-lapse, Selfies). Hidden and
    /// Recently Deleted are never offered. Call only after `requestAccess()` has returned true.
    public static func albums() -> [PhotoAlbum] {
        var found: [PhotoAlbum] = []
        func add(_ collections: PHFetchResult<PHAssetCollection>) {
            collections.enumerateObjects { collection, _, _ in
                let count = PHAsset.fetchAssets(in: collection, options: Self.videoOptions()).count
                found.append(PhotoAlbum(localIdentifier: collection.localIdentifier,
                                        title: collection.localizedTitle ?? "Untitled album", videoCount: count))
            }
        }
        add(PHAssetCollection.fetchAssetCollections(with: .album, subtype: .any, options: nil))
        let smart: [PHAssetCollectionSubtype] = [.smartAlbumFavorites, .smartAlbumRecentlyAdded,
                                                 .smartAlbumSlomoVideos, .smartAlbumTimelapses, .smartAlbumSelfPortraits]
        for subtype in smart {
            add(PHAssetCollection.fetchAssetCollections(with: .smartAlbum, subtype: subtype, options: nil))
        }
        return PhotoAlbum.offered(found)
    }

    /// Every video in the library, or only the given album's. An album that has gone from Photos
    /// is an error, never a silent fall-back to the whole library.
    public func candidates(albumIdentifier: String? = nil) throws -> [PhotoCandidate] {
        let options = Self.videoOptions()
        let result: PHFetchResult<PHAsset>
        if let albumIdentifier {
            guard let album = PHAssetCollection.fetchAssetCollections(withLocalIdentifiers: [albumIdentifier], options: nil).firstObject else {
                throw LibraryError("the chosen album is no longer in Photos")
            }
            result = PHAsset.fetchAssets(in: album, options: options)
        } else {
            result = PHAsset.fetchAssets(with: .video, options: options)
        }
        var found: [PhotoCandidate] = []
        result.enumerateObjects { asset, _, _ in
            found.append(PhotoCandidate(localIdentifier: asset.localIdentifier, duration: asset.duration,
                                        pixelWidth: asset.pixelWidth, pixelHeight: asset.pixelHeight,
                                        created: asset.creationDate, isFavorite: asset.isFavorite))
        }
        return found
    }

    private static func videoOptions() -> PHFetchOptions {
        let options = PHFetchOptions()
        options.predicate = NSPredicate(format: "mediaType == %d", PHAssetMediaType.video.rawValue)
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        return options
    }

    /// Import the plan one clip at a time, committing the manifest every few clips so an
    /// interrupted import keeps what it finished.
    @discardableResult
    public func run(criteria: PhotoCriteria, progress: @escaping (ImportProgress) -> Void) async throws -> ImportProgress {
        let plan = ExportPlanner.select(try candidates(albumIdentifier: criteria.albumIdentifier), criteria: criteria, index: PhotosIndex.load(from: store.photosIndexURL))
        let scratch = FileManager.default.temporaryDirectory.appendingPathComponent("simvltanea-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: scratch) }
        return try await ImportRunner.run(plan: plan, store: store,
                                          export: { [self] candidate in
                                              try await exportVideo(identifier: candidate.localIdentifier, scratch: scratch)
                                          },
                                          tagsFor: { candidate in
                                              Self.tags(for: candidate)
                                          },
                                          scratch: scratch, progress: progress)
    }

    /// Tags derived from what the planner already knows about a candidate: its orientation as the
    /// `shot`, plus a `favorite` keyword when it is marked in Photos. These drive the Studio's
    /// look/mood variety and are stored per clip in the manifest.
    public static func tags(for candidate: PhotoCandidate) -> ClipTags {
        let shot = candidate.pixelHeight > candidate.pixelWidth ? "portrait" : "landscape"
        var keywords: [String] = []
        if candidate.isFavorite { keywords.append("favorite") }
        return ClipTags(keywords: keywords, shot: shot)
    }

    func exportVideo(identifier: String, scratch: URL) async throws -> URL {
        guard let asset = PHAsset.fetchAssets(withLocalIdentifiers: [identifier], options: nil).firstObject else {
            throw LibraryError("the video is no longer in Photos")
        }
        let options = PHVideoRequestOptions()
        options.isNetworkAccessAllowed = true
        options.deliveryMode = .highQualityFormat
        options.version = .current
        let source: AVAsset = try await withCheckedThrowingContinuation { continuation in
            PHImageManager.default().requestAVAsset(forVideo: asset, options: options) { avAsset, _, info in
                if let avAsset { continuation.resume(returning: avAsset) }
                else { continuation.resume(throwing: LibraryError("Photos could not provide the video: \((info?[PHImageErrorKey] as? Error)?.localizedDescription ?? "unavailable")")) }
            }
        }
        return try await ClipTranscoder.export(asset: source, scratch: scratch)
    }
}
#endif
