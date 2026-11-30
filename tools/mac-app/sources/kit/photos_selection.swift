import Foundation

/// A Photos video as the planner sees it. PhotoKit values are copied into this struct so the
/// choice of what to import is pure, deterministic and testable without a Photos library.
public struct PhotoCandidate: Equatable {
    public var localIdentifier: String
    public var duration: Double
    public var pixelWidth: Int
    public var pixelHeight: Int
    public var created: Date?
    public var isFavorite: Bool

    public init(localIdentifier: String, duration: Double, pixelWidth: Int, pixelHeight: Int,
                created: Date? = nil, isFavorite: Bool = false) {
        self.localIdentifier = localIdentifier
        self.duration = duration
        self.pixelWidth = pixelWidth
        self.pixelHeight = pixelHeight
        self.created = created
        self.isFavorite = isFavorite
    }
}

public struct PhotoCriteria: Equatable {
    public var minSeconds = 1.0
    public var maxSeconds = 30.0
    public var favoritesOnly = false
    public var limit: Int?
    /// A Photos album or smart album to read from; nil reads every video in the library.
    /// The planner never sees albums: `PhotosImporter` fetches only that album's videos.
    public var albumIdentifier: String?
    /// Creation-time window, start inclusive and end exclusive. A video with no creation date is
    /// left out whenever either bound is set, because it cannot be shown to be inside the window.
    public var createdFrom: Date?
    public var createdBefore: Date?
    public init() {}
}

/// A Photos album as the import picker lists it.
public struct PhotoAlbum: Equatable, Identifiable {
    public var localIdentifier: String
    public var title: String
    public var videoCount: Int
    public var id: String { localIdentifier }

    public init(localIdentifier: String, title: String, videoCount: Int) {
        self.localIdentifier = localIdentifier
        self.title = title
        self.videoCount = videoCount
    }

    /// Albums worth offering: those holding at least one video, by title and then identifier so
    /// two albums with the same name keep a stable order.
    public static func offered(_ albums: [PhotoAlbum]) -> [PhotoAlbum] {
        albums.filter { $0.videoCount > 0 }.sorted { left, right in
            let order = left.title.localizedStandardCompare(right.title)
            if order != .orderedSame { return order == .orderedAscending }
            return left.localIdentifier < right.localIdentifier
        }
    }
}

/// What the import picker asks for, in the picker's own terms (whole days, an on/off clip cap),
/// turned into `PhotoCriteria` here so the conversion is tested without a window.
public struct ImportRequest: Equatable {
    public static let defaultClipCount = 48

    public var albumIdentifier: String?
    public var favoritesOnly = false
    public var limitDates = false
    public var firstDay: Date
    public var lastDay: Date
    public var limitClips = true
    public var clipCount = ImportRequest.defaultClipCount

    public init(today: Date = Date()) {
        firstDay = today
        lastDay = today
    }

    /// Why the request cannot run, or nil when it can. `albums` is the last album listing, or nil
    /// before one was made; a chosen album missing from it blocks the import rather than widening
    /// it to every video.
    public func problem(calendar: Calendar, libraryClips: Int, albums: [PhotoAlbum]? = nil) -> String? {
        if let chosen = albumIdentifier, let albums, !albums.contains(where: { $0.localIdentifier == chosen }) {
            return "The chosen album is gone from Photos or has no videos. Choose another album or All videos."
        }
        if limitDates && calendar.startOfDay(for: lastDay) < calendar.startOfDay(for: firstDay) {
            return "The last day is before the first day."
        }
        if limitClips && clipCount < 1 { return "Import at least one clip." }
        if libraryClips >= LibraryLimits.maxClips {
            return "The library already holds the most clips it can (\(LibraryLimits.maxClips))."
        }
        return nil
    }

    /// The planner criteria for this request. Days are whole days in `calendar`'s time zone, the
    /// last one included; the clip count never plans past the room left in the library.
    public func criteria(calendar: Calendar, libraryClips: Int) -> PhotoCriteria {
        var criteria = PhotoCriteria()
        criteria.albumIdentifier = albumIdentifier
        criteria.favoritesOnly = favoritesOnly
        if limitDates {
            criteria.createdFrom = calendar.startOfDay(for: firstDay)
            criteria.createdBefore = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: lastDay))
        }
        let room = max(0, LibraryLimits.maxClips - libraryClips)
        criteria.limit = limitClips ? min(max(0, clipCount), room) : room
        return criteria
    }
}

/// What was already taken or refused, kept beside the library so a re-run only does new work.
public struct PhotosIndex: Codable, Equatable {
    public var imported: [String: String] = [:]   // Photos local identifier -> clip id
    public var skipped: [String: String] = [:]    // Photos local identifier -> reason
    public init() {}

    public static func load(from url: URL) -> PhotosIndex {
        (try? JSONDecoder().decode(PhotosIndex.self, from: Data(contentsOf: url))) ?? PhotosIndex()
    }

    public func save(to url: URL) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
        try AtomicFile.write(try encoder.encode(self), to: url)
    }
}

public enum ExportPlanner {
    /// Candidates inside the criteria that are new to the index, favourites first and then newest
    /// first, with the identifier as the final tie-break so the same library always plans the same way.
    public static func select(_ candidates: [PhotoCandidate], criteria: PhotoCriteria, index: PhotosIndex) -> [PhotoCandidate] {
        let wanted = candidates.filter { candidate in
            candidate.duration.isFinite
                && candidate.duration >= max(criteria.minSeconds, LibraryLimits.minSeconds)
                && candidate.duration <= min(criteria.maxSeconds, LibraryLimits.maxSeconds)
                && candidate.pixelWidth > 0 && candidate.pixelHeight > 0
                && (!criteria.favoritesOnly || candidate.isFavorite)
                && inWindow(candidate.created, criteria)
                && index.imported[candidate.localIdentifier] == nil
                && index.skipped[candidate.localIdentifier] == nil
        }
        let ordered = wanted.sorted { left, right in
            if left.isFavorite != right.isFavorite { return left.isFavorite }
            let (a, b) = (left.created ?? .distantPast, right.created ?? .distantPast)
            if a != b { return a > b }
            return left.localIdentifier < right.localIdentifier
        }
        guard let limit = criteria.limit else { return ordered }
        return Array(ordered.prefix(max(0, limit)))
    }

    static func inWindow(_ created: Date?, _ criteria: PhotoCriteria) -> Bool {
        if criteria.createdFrom == nil && criteria.createdBefore == nil { return true }
        guard let created else { return false }
        if let from = criteria.createdFrom, created < from { return false }
        if let before = criteria.createdBefore, created >= before { return false }
        return true
    }
}

public struct ImportProgress: Equatable {
    public var done: Int
    public var total: Int
    public var added: Int
    public var skipped: Int
    public var failed: Int
}
