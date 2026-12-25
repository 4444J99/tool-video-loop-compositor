// simv-originals: writes a few Live Photo originals with PhotoKit (issue #887). Run it through
// tools/media/export_photos_originals.py, which holds the destination policy.
// Only identifiers, error domains and codes are printed: never names or paths.
import Foundation
#if canImport(Photos)
import Photos
#endif

let usage = """
usage: simv-originals --dest <folder> (--id <asset id>... | --count <1-5>) [--skip <uuid>...]
       simv-originals --request-access   (may show a macOS dialog; a person at the Mac only)
       simv-originals --help
"""
let maximum = 5

func stop(_ message: String, _ code: Int32) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(code)
}

// Every argument is checked before the first PhotoKit call.
var destination: String?
var identifiers: [String] = []
var skipped = Set<String>()
var count: Int?
var arguments = Array(CommandLine.arguments.dropFirst())
if arguments == ["--help"] {
    print(usage)
    exit(0)
}
let requestOnly = arguments == ["--request-access"]
if requestOnly { arguments = [] }
while !arguments.isEmpty {
    let flag = arguments.removeFirst()
    guard !arguments.isEmpty else { stop(usage, 64) }
    let value = arguments.removeFirst()
    switch flag {
    case "--dest" where destination == nil && value.hasPrefix("/"): destination = value
    case "--id": identifiers.append(value)
    case "--skip": skipped.insert(value)
    case "--count" where count == nil:
        guard let number = Int(value), (1...maximum).contains(number) else { stop(usage, 64) }
        count = number
    default: stop(usage, 64)
    }
}
if !requestOnly && (destination == nil || identifiers.isEmpty == (count == nil) || identifiers.count > maximum) {
    stop(usage, 64)
}
// An existing folder without this tool's marker may be another export's root, where unfinished items must survive.
if let destination, FileManager.default.fileExists(atPath: destination),
   !FileManager.default.fileExists(atPath: destination + "/.photos-originals-export") {
    stop("--dest already exists and was not made by this tool.", 64)
}

#if canImport(Photos)
if requestOnly {
    let answered = DispatchSemaphore(value: 0)
    var granted = false
    PHPhotoLibrary.requestAuthorization(for: .readWrite) { status in
        granted = status == .authorized
        answered.signal()
    }
    answered.wait()
    if !granted { stop("Full Photos access was not granted.", 3) }
    print("Full Photos access is granted.")
    exit(0)
}

// Must stay the first PhotoKit call: it reads the status without prompting.
let status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
guard status == .authorized else {
    stop("Photos access is not granted (status \(status.rawValue)). Nothing was written and nothing was asked. " +
         "A person at the Mac can run simv-originals --request-access.", 3)
}

let files = FileManager.default
let root = URL(fileURLWithPath: destination!, isDirectory: true)

func uuid(of identifier: String) -> String { String(identifier.prefix { $0 != "/" }) }

func isWanted(_ asset: PHAsset) -> Bool {
    let name = uuid(of: asset.localIdentifier)
    return !skipped.contains(name) && !files.fileExists(atPath: root.appendingPathComponent("originals/\(name)/.done").path)
}

var chosen: [PHAsset] = []
var failed = false
if let count {
    let options = PHFetchOptions()
    options.predicate = NSPredicate(format: "(mediaSubtypes & %d) != 0", PHAssetMediaSubtype.photoLive.rawValue)
    options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
    PHAsset.fetchAssets(with: .image, options: options).enumerateObjects { asset, _, done in
        if isWanted(asset) { chosen.append(asset) }
        if chosen.count == count { done.pointee = true }
    }
} else {
    for identifier in identifiers {
        if let asset = PHAsset.fetchAssets(withLocalIdentifiers: [identifier], options: nil).firstObject {
            if isWanted(asset) { chosen.append(asset) }
        } else {
            print("fail \(identifier)")
            failed = true
        }
    }
}

func write(_ resource: PHAssetResource, to url: URL) throws {
    let options = PHAssetResourceRequestOptions()
    options.isNetworkAccessAllowed = true
    let finished = DispatchSemaphore(value: 0)
    var failure: Error?
    PHAssetResourceManager.default().writeData(for: resource, toFile: url, options: options) { error in
        failure = error
        finished.signal()
    }
    finished.wait()
    if let failure { throw failure }
}

do {
    try files.createDirectory(at: root.appendingPathComponent("originals"), withIntermediateDirectories: true)
    try Data().write(to: root.appendingPathComponent(".photos-originals-export"))
} catch {
    stop("The destination could not be created (\((error as NSError).domain) \((error as NSError).code)).", 5)
}

for asset in chosen {
    let name = uuid(of: asset.localIdentifier)
    let folder = root.appendingPathComponent("originals/\(name)", isDirectory: true)
    let resources = PHAssetResource.assetResources(for: asset)
    guard let movie = resources.first(where: { $0.type == .pairedVideo }),
          let still = resources.first(where: { $0.type == .photo }) else {
        print("fail \(asset.localIdentifier)")
        failed = true
        continue
    }
    do {
        try? files.removeItem(at: folder)  // no receipt, so an earlier attempt did not finish
        try files.createDirectory(at: folder, withIntermediateDirectories: false)
        let extensionOfStill = (still.originalFilename as NSString).pathExtension.lowercased()
        try write(movie, to: folder.appendingPathComponent("\(name).mov"))
        try write(still, to: folder.appendingPathComponent("\(name).\(extensionOfStill)"))
        print("ok \(asset.localIdentifier)")
    } catch {
        try? files.removeItem(at: folder)
        print("fail \(asset.localIdentifier)")
        FileHandle.standardError.write(Data("\(name): \((error as NSError).domain) \((error as NSError).code)\n".utf8))
        failed = true
    }
}
exit(failed ? 1 : 0)
#else
stop("PhotoKit is not available on this platform.", 69)
#endif
