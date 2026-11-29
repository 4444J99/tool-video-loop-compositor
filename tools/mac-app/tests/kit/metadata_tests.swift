import AVFoundation
import Foundation
@testable import SimvltaneaKit

/// Privacy (#154): nothing a camera wrote about where, when or on what may reach library/clips.
final class MetadataStripTests: XCTestCase {
    var work: URL!

    override func setUpWithError() throws {
        work = FileManager.default.temporaryDirectory.appendingPathComponent("simv-meta-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: work, withIntermediateDirectories: true)
    }

    override func tearDown() { try? FileManager.default.removeItem(at: work) }

    func testAGpsTaggedSmallMp4IsReExportedCleanNotPassedThrough() async throws {
        let tagged = work.appendingPathComponent("camera.mp4")
        try await FixtureVideo.write(to: tagged, width: 160, height: 120, seconds: 1, tone: 330, privateMetadata: true)
        // The fixture really is dirty, so a clean result proves stripping rather than a weak fixture.
        XCTAssertFalse(try MetadataAudit.byteFindings(of: tagged).isEmpty)
        let ready = try await ClipTranscoder.prepare(tagged, scratch: work.appendingPathComponent("scratch"))
        XCTAssertTrue(ready.path != tagged.path)
        XCTAssertEqual(try MetadataAudit.byteFindings(of: ready), [])
        try await MetadataAudit.requireClean(asset: AVURLAsset(url: ready), name: "out")
        let blob = try Data(contentsOf: ready)
        for needle in ["37.7749", "122.4194", "iPhone", "2025-06-01", "Apple"] {
            XCTAssertNil(blob.range(of: Data(needle.utf8)), "\(needle) leaked into the exported clip")
        }
        // And it still lands in the library as an ordinary clip.
        let store = LibraryStore(root: work.appendingPathComponent("root"))
        _ = try store.ingest(file: ready, facts: try await MediaProbe.facts(of: ready))
    }

    func testIngestRefusesAFileThatStillCarriesLocation() async throws {
        let tagged = work.appendingPathComponent("camera.mp4")
        try await FixtureVideo.write(to: tagged, width: 160, height: 120, seconds: 1, tone: nil, privateMetadata: true)
        let store = LibraryStore(root: work.appendingPathComponent("root"))
        let facts = try await MediaProbe.facts(of: tagged)
        XCTAssertThrowsError(try store.ingest(file: tagged, facts: facts))
        XCTAssertFalse(FileManager.default.fileExists(atPath: store.clipsDirectory.path)
                       && !((try? FileManager.default.contentsOfDirectory(atPath: store.clipsDirectory.path)) ?? []).isEmpty)
    }
}
