import Foundation
import SimvProbeRule

final class ProbeRuleTests: XCTestCase {
    func testVerdictIsLocalOnlyWhenEveryResourceWasRead() {
        let network = NSError(domain: "PHPhotosErrorDomain", code: 3164)
        let other = NSError(domain: NSCocoaErrorDomain, code: 3164)
        XCTAssertEqual(probeVerdict([nil, nil]), "local")
        XCTAssertEqual(probeVerdict([network, nil]), "icloud")
        XCTAssertEqual(probeVerdict([network, network]), "icloud")
        XCTAssertEqual(probeVerdict([network, other]), "unknown")
        XCTAssertEqual(probeVerdict([]), "unknown")
    }

    func testOnlyAssetIdentifiersAreAccepted() {
        XCTAssertTrue(isAssetIdentifier("00000001-0000-0000-0000-000000000000/L0/001"))
        for text in ["", "name.mov", "00000001/L0/001", "00000001-0000-0000-0000-000000000000/L0/",
                     "00000001-0000-0000-0000-000000000000/L1/001"] {
            XCTAssertFalse(isAssetIdentifier(text))
        }
    }
}
