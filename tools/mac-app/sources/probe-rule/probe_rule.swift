// The rule behind `simv-originals --probe` (issue #887), apart from PhotoKit so it can be tested without access.
import Foundation

/// Whether a text is a Photos asset identifier, `<uuid>/L0/<n>`.
public func isAssetIdentifier(_ text: String) -> Bool {
    let parts = text.split(separator: "/", omittingEmptySubsequences: false)
    return parts.count == 3 && UUID(uuidString: String(parts[0])) != nil && parts[1] == "L0"
        && !parts[2].isEmpty && parts[2].allSatisfy { "0123456789".contains($0) }
}

/// One entry per resource read with the network off (nil: it was read). "local" only when all were read, "icloud"
/// only when every failure is PhotoKit asking for the network (PHPhotosErrorNetworkAccessRequired), else "unknown".
public func probeVerdict(_ errors: [NSError?]) -> String {
    if errors.isEmpty { return "unknown" }
    let failures = errors.compactMap { $0 }
    if failures.isEmpty { return "local" }
    return failures.allSatisfy { $0.domain == "PHPhotosErrorDomain" && $0.code == 3164 } ? "icloud" : "unknown"
}
