// simv-originals: writes a few Live Photo originals with PhotoKit (issue #887). Run it through
// tools/media/export_photos_originals.py, which holds the destination policy.
// Only identifiers, error domains and codes are printed: never names or paths.
import Foundation
#if canImport(Darwin)
import Darwin
#endif
#if canImport(Photos)
import Photos
#endif

let usage = """
usage: simv-originals --dest <folder> (--id <asset id>... | --count <1-5>) [--skip <uuid>...] [--skip-stdin] [--lock-fd <fd>]
       simv-originals --check-access     (checks status without prompting; writes nothing)
       simv-originals --request-access   (may show a macOS dialog; a person in an interactive terminal only)
       simv-originals --help
"""
let maximum = 5
let markerName = ".photos-originals-export"

func stop(_ message: String, _ code: Int32) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(code)
}

func lstatInfo(_ path: String) -> stat? {
    var info = stat()
    return lstat(path, &info) == 0 ? info : nil
}

func fileType(_ info: stat) -> mode_t { info.st_mode & S_IFMT }

// Every argument is checked before the first PhotoKit call.
var destination: String?
var identifiers: [String] = []
var skipped = Set<String>()
var readSkipFromStdin = false
var count: Int?
var lockFd: Int32?
var arguments = Array(CommandLine.arguments.dropFirst())
if arguments == ["--help"] {
    print(usage)
    exit(0)
}
let checkOnly = arguments == ["--check-access"]
let requestOnly = arguments == ["--request-access"]
if checkOnly || requestOnly { arguments = [] }
while !arguments.isEmpty {
    let flag = arguments.removeFirst()
    if flag == "--skip-stdin" {
        readSkipFromStdin = true
        continue
    }
    guard !arguments.isEmpty else { stop(usage, 64) }
    let value = arguments.removeFirst()
    switch flag {
    case "--dest" where destination == nil && value.hasPrefix("/"): destination = value
    case "--id": identifiers.append(value)
    case "--skip": skipped.insert(value)
    case "--count" where count == nil:
        guard let number = Int(value), (1...maximum).contains(number) else { stop(usage, 64) }
        count = number
    case "--lock-fd" where lockFd == nil:
        guard let fd = Int32(value), fd >= 3 else { stop(usage, 64) }
        lockFd = fd
    default: stop(usage, 64)
    }
}
if !requestOnly && !checkOnly && (destination == nil || identifiers.isEmpty == (count == nil) || identifiers.count > maximum) {
    stop(usage, 64)
}
// An existing folder without this tool's non-symlink regular marker may be another export's root or a symlink trap.
if let destination, let destInfo = lstatInfo(destination) {
    if fileType(destInfo) == S_IFLNK {
        stop("--dest is a symlink.", 64)
    }
    if fileType(destInfo) != S_IFDIR {
        stop("--dest already exists and is not a folder.", 64)
    }
    let markerPath = destination + "/" + markerName
    guard let markerInfo = lstatInfo(markerPath) else {
        stop("--dest already exists and was not made by this tool.", 64)
    }
    if fileType(markerInfo) == S_IFLNK {
        stop("The export marker is a symlink.", 64)
    }
    if fileType(markerInfo) != S_IFREG {
        stop("--dest already exists and was not made by this tool.", 64)
    }
}

#if canImport(Photos)
if requestOnly {
    guard isatty(STDIN_FILENO) != 0 else {
        stop("simv-originals --request-access requires an interactive terminal (a person at the Mac).", 64)
    }
    FileHandle.standardError.write(Data("Type \"allow\" to ask macOS for full Photos access: ".utf8))
    guard let reply = readLine()?.trimmingCharacters(in: .whitespacesAndNewlines), reply == "allow" else {
        stop("Cancelled; Photos access was not requested.", 3)
    }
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
if checkOnly {
    exit(0)
}
if readSkipFromStdin {
    while let line = readLine() {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { skipped.insert(trimmed) }
    }
}

let files = FileManager.default
let root = URL(fileURLWithPath: destination!, isDirectory: true)
let markerPath = root.appendingPathComponent(markerName).path
let originalsURL = root.appendingPathComponent("originals", isDirectory: true)

var createdRoot = false
var createdMarker = false
var createdOriginals = false
var ownedLockFd: Int32 = -1

func rollbackInit() {
    if createdOriginals { _ = rmdir(originalsURL.path) }
    if createdMarker { _ = unlink(markerPath) }
    if createdRoot { _ = rmdir(root.path) }
    if ownedLockFd >= 0 {
        close(ownedLockFd)
        ownedLockFd = -1
    }
}

do {
    if let rootInfo = lstatInfo(root.path) {
        guard fileType(rootInfo) == S_IFDIR else {
            stop("--dest already exists and is not a folder.", 64)
        }
    } else {
        try files.createDirectory(at: root, withIntermediateDirectories: false)
        createdRoot = true
    }

    if let markerInfo = lstatInfo(markerPath) {
        if fileType(markerInfo) == S_IFLNK {
            rollbackInit()
            stop("The export marker is a symlink.", 64)
        }
        if fileType(markerInfo) != S_IFREG {
            rollbackInit()
            stop("--dest already exists and was not made by this tool.", 64)
        }
    } else {
        let mfd = open(markerPath, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o644)
        if mfd < 0 {
            let err = errno
            rollbackInit()
            stop("The export marker could not be created (POSIX \(err)).", 5)
        }
        close(mfd)
        createdMarker = true
    }

    if let inheritedFd = lockFd {
        var fdInfo = stat()
        guard fstat(inheritedFd, &fdInfo) == 0,
              let markerInfo = lstatInfo(markerPath),
              fdInfo.st_dev == markerInfo.st_dev && fdInfo.st_ino == markerInfo.st_ino else {
            rollbackInit()
            stop("The destination lock descriptor does not match the export marker.", 64)
        }
    } else {
        let fd = open(markerPath, O_RDONLY | O_NOFOLLOW)
        if fd < 0 {
            let err = errno
            rollbackInit()
            stop("The destination lock could not be opened (POSIX \(err)).", 5)
        }
        if flock(fd, LOCK_EX | LOCK_NB) != 0 {
            let err = errno
            close(fd)
            if err == EWOULDBLOCK || err == EAGAIN {
                stop("Another export is already running for this destination.", 4)
            }
            rollbackInit()
            stop("The destination lock could not be acquired (POSIX \(err)).", 5)
        }
        ownedLockFd = fd
    }

    if let originalsInfo = lstatInfo(originalsURL.path) {
        guard fileType(originalsInfo) == S_IFDIR else {
            rollbackInit()
            stop("The originals path is not a folder.", 64)
        }
    } else {
        try files.createDirectory(at: originalsURL, withIntermediateDirectories: false)
        createdOriginals = true
    }
} catch {
    rollbackInit()
    stop("The destination could not be created (\((error as NSError).domain) \((error as NSError).code)).", 5)
}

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

for asset in chosen {
    let name = uuid(of: asset.localIdentifier)
    let folder = originalsURL.appendingPathComponent(name, isDirectory: true)
    if files.fileExists(atPath: folder.appendingPathComponent(".done").path) {
        continue
    }
    let resources = PHAssetResource.assetResources(for: asset)
    guard let movie = resources.first(where: { $0.type == .pairedVideo }),
          let still = resources.first(where: { $0.type == .photo }) else {
        print("fail \(asset.localIdentifier)")
        failed = true
        continue
    }
    let extensionOfStill = (still.originalFilename as NSString).pathExtension.lowercased()
    guard !extensionOfStill.isEmpty && !extensionOfStill.contains("/") else {
        print("fail \(asset.localIdentifier)")
        failed = true
        continue
    }
    do {
        try? files.removeItem(at: folder)  // locked destination and no receipt, so an earlier attempt did not finish
        try files.createDirectory(at: folder, withIntermediateDirectories: false)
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
if ownedLockFd >= 0 { close(ownedLockFd) }
exit(failed ? 1 : 0)
#else
stop("PhotoKit is not available on this platform.", 69)
#endif
