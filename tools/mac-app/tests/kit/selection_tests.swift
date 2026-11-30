import Foundation
@testable import SimvltaneaKit

final class SelectionTests: XCTestCase {
    func candidate(_ id: String, _ seconds: Double, favorite: Bool = false, day: Double = 0) -> PhotoCandidate {
        PhotoCandidate(localIdentifier: id, duration: seconds, pixelWidth: 1080, pixelHeight: 1920,
                       created: Date(timeIntervalSince1970: 1_700_000_000 + day * 86_400), isFavorite: favorite)
    }

    func testDurationBoundsFavouritesAndLibraryLimitsApply() {
        let pool = [candidate("short", 0.4), candidate("ok", 5), candidate("long", 45), candidate("fav", 8, favorite: true)]
        var criteria = PhotoCriteria()
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["fav", "ok"])
        criteria.favoritesOnly = true
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["fav"])
        criteria = PhotoCriteria(); criteria.maxSeconds = 10_000
        XCTAssertFalse(ExportPlanner.select([candidate("huge", 700)], criteria: criteria, index: PhotosIndex()).contains { $0.localIdentifier == "huge" })
    }

    func testNewestFirstWithAStableTieBreakAndALimit() {
        let pool = [candidate("b", 3, day: 1), candidate("a", 3, day: 1), candidate("c", 3, day: 9)]
        var criteria = PhotoCriteria()
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["c", "a", "b"])
        criteria.limit = 2
        XCTAssertEqual(ExportPlanner.select(pool.reversed(), criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["c", "a"])
        criteria.limit = 0
        XCTAssertTrue(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).isEmpty)
    }

    func testAlreadyImportedAndRefusedVideosAreNotPlannedAgain() throws {
        var index = PhotosIndex()
        index.imported["done"] = "aaaaaaaaaaaa"; index.skipped["bad"] = "export failed"
        let plan = ExportPlanner.select([candidate("done", 3), candidate("bad", 3), candidate("new", 3)], criteria: PhotoCriteria(), index: index)
        XCTAssertEqual(plan.map(\.localIdentifier), ["new"])
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("simv-index-\(UUID().uuidString).json")
        defer { try? FileManager.default.removeItem(at: url) }
        try index.save(to: url)
        XCTAssertEqual(PhotosIndex.load(from: url), index)
        XCTAssertEqual(PhotosIndex.load(from: url.appendingPathExtension("missing")), PhotosIndex())
    }

    func testDateWindowIncludesItsStartExcludesItsEndAndDropsUndatedVideos() {
        let undated = PhotoCandidate(localIdentifier: "undated", duration: 3, pixelWidth: 1080, pixelHeight: 1920, created: nil)
        let pool = [candidate("d0", 3, day: 0), candidate("d1", 3, day: 1), candidate("d2", 3, day: 2), undated]
        var criteria = PhotoCriteria()
        XCTAssertEqual(Set(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier)),
                       ["d0", "d1", "d2", "undated"], "no window keeps undated videos")
        criteria.createdFrom = Date(timeIntervalSince1970: 1_700_000_000 + 86_400)
        criteria.createdBefore = Date(timeIntervalSince1970: 1_700_000_000 + 2 * 86_400)
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["d1"])
        criteria.createdBefore = nil
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["d2", "d1"])
        criteria.createdFrom = nil; criteria.createdBefore = Date(timeIntervalSince1970: 1_700_000_000 + 86_400)
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["d0"])
    }

    func newYork() -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/New_York")!
        return calendar
    }

    func testPickedDaysBecomeWholeLocalDaysWithTheLastDayIncluded() throws {
        let calendar = newYork()
        let first = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 3, day: 7, hour: 15)))
        let last = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 3, day: 8, hour: 9)))
        var request = ImportRequest(today: first)
        request.lastDay = last
        request.limitDates = true
        let criteria = request.criteria(calendar: calendar, libraryClips: 0)
        XCTAssertEqual(criteria.createdFrom, calendar.date(from: DateComponents(year: 2026, month: 3, day: 7)))
        XCTAssertEqual(criteria.createdBefore, calendar.date(from: DateComponents(year: 2026, month: 3, day: 9)))
        // 8 March 2026 is the US clock change: the window still ends at local midnight, 47 hours later.
        XCTAssertEqual(try XCTUnwrap(criteria.createdBefore).timeIntervalSince(try XCTUnwrap(criteria.createdFrom)), 47 * 3600)
        let lateOnLastDay = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 3, day: 8, hour: 23, minute: 59)))
        let nextMorning = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 3, day: 9, hour: 0)))
        let pool = [PhotoCandidate(localIdentifier: "late", duration: 3, pixelWidth: 10, pixelHeight: 10, created: lateOnLastDay),
                    PhotoCandidate(localIdentifier: "next", duration: 3, pixelWidth: 10, pixelHeight: 10, created: nextMorning)]
        XCTAssertEqual(ExportPlanner.select(pool, criteria: criteria, index: PhotosIndex()).map(\.localIdentifier), ["late"])
        request.limitDates = false
        let open = request.criteria(calendar: calendar, libraryClips: 0)
        XCTAssertNil(open.createdFrom); XCTAssertNil(open.createdBefore)
    }

    func testRequestCarriesAlbumFavouritesAndAClipCountCappedByLibraryRoom() {
        let calendar = newYork()
        var request = ImportRequest()
        XCTAssertTrue(request.limitClips)
        XCTAssertEqual(request.clipCount, ImportRequest.defaultClipCount)
        request.albumIdentifier = "album-1"; request.favoritesOnly = true; request.clipCount = 12
        var criteria = request.criteria(calendar: calendar, libraryClips: 100)
        XCTAssertEqual(criteria.albumIdentifier, "album-1")
        XCTAssertTrue(criteria.favoritesOnly)
        XCTAssertEqual(criteria.limit, 12)
        criteria = request.criteria(calendar: calendar, libraryClips: LibraryLimits.maxClips - 5)
        XCTAssertEqual(criteria.limit, 5, "never plans past the library's clip ceiling")
        request.limitClips = false
        XCTAssertEqual(request.criteria(calendar: calendar, libraryClips: 0).limit, LibraryLimits.maxClips)
        XCTAssertEqual(request.criteria(calendar: calendar, libraryClips: 4990).limit, 10)
    }

    func testRequestProblemsNameWhatToFix() throws {
        let calendar = newYork()
        let day = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 5, day: 2, hour: 12)))
        var request = ImportRequest(today: day)
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0))
        request.limitDates = true
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0), "a single day is a valid window")
        request.lastDay = try XCTUnwrap(calendar.date(byAdding: .day, value: -1, to: day))
        XCTAssertEqual(request.problem(calendar: calendar, libraryClips: 0), "The last day is before the first day.")
        request.limitDates = false
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0), "a reversed window is ignored while dates are off")
        request.clipCount = 0
        XCTAssertEqual(request.problem(calendar: calendar, libraryClips: 0), "Import at least one clip.")
        request.limitClips = false
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0))
        XCTAssertNotNil(request.problem(calendar: calendar, libraryClips: LibraryLimits.maxClips))
    }

    func testAChosenAlbumMissingFromTheListingBlocksTheImport() {
        let calendar = newYork()
        let listed = [PhotoAlbum(localIdentifier: "kept", title: "Kept", videoCount: 3)]
        var request = ImportRequest()
        request.albumIdentifier = "gone"
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0), "before any listing the importer itself refuses a vanished album")
        XCTAssertEqual(request.problem(calendar: calendar, libraryClips: 0, albums: listed),
                       "The chosen album is gone from Photos or has no videos. Choose another album or All videos.")
        XCTAssertEqual(request.criteria(calendar: calendar, libraryClips: 0).albumIdentifier, "gone", "never widened to every video")
        request.albumIdentifier = "kept"
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0, albums: listed))
        request.albumIdentifier = nil
        XCTAssertNil(request.problem(calendar: calendar, libraryClips: 0, albums: []), "All videos is always valid")
    }

    func testOfferedAlbumsHoldVideosAndSortByTitleThenIdentifier() {
        let albums = [PhotoAlbum(localIdentifier: "z", title: "Trips", videoCount: 4),
                      PhotoAlbum(localIdentifier: "b", title: "Album 10", videoCount: 1),
                      PhotoAlbum(localIdentifier: "a", title: "Album 9", videoCount: 2),
                      PhotoAlbum(localIdentifier: "y", title: "Trips", videoCount: 1),
                      PhotoAlbum(localIdentifier: "c", title: "Stills only", videoCount: 0)]
        XCTAssertEqual(PhotoAlbum.offered(albums).map(\.localIdentifier), ["a", "b", "y", "z"])
    }
}
