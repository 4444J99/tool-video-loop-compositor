import AppKit
import SimvltaneaKit
import SwiftUI
import WebKit

/// The Mac app: the Studio in a web view, served from the app bundle and the private library,
/// with a Photos import that fills that library from the user's own videos.
@MainActor
final class AppModel: ObservableObject {
    @Published var status = "Starting"
    @Published var clipCount = 0
    @Published var importing = false
    @Published var address: URL?
    @Published var reloadCount = 0
    @Published var request = ImportRequest()
    @Published var choosing = false
    @Published var albums: [PhotoAlbum] = []
    @Published var albumNote = "Every video in Photos. List albums to choose one."
    @Published var listingAlbums = false
    @Published var listedAlbums = false

    /// A chosen album that the last listing no longer contains; kept selected so the import is
    /// blocked instead of silently widening to every video.
    var missingAlbum: String? {
        guard listedAlbums, let chosen = request.albumIdentifier,
              !albums.contains(where: { $0.localIdentifier == chosen }) else { return nil }
        return chosen
    }

    let store: LibraryStore
    private var server: LocalSiteServer?
    private var task: Task<Void, Never>?

    init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Simvltanea", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        store = LibraryStore(root: support)
    }

    func start() {
        guard server == nil else { return }
        guard let studio = Bundle.main.resourceURL?.appendingPathComponent("studio"),
              FileManager.default.fileExists(atPath: studio.appendingPathComponent("index.html").path) else {
            status = "The Studio files are missing from the app bundle."
            return
        }
        try? FileManager.default.createDirectory(at: store.clipsDirectory, withIntermediateDirectories: true)
        let server = LocalSiteServer(mounts: [
            .init(prefix: "library", directory: store.libraryDirectory),
            .init(prefix: "", directory: studio),
        ])
        do { try server.start() } catch { status = "\(error)"; return }
        self.server = server
        address = server.baseURL
        refreshCount()
    }

    func refreshCount() {
        clipCount = (try? store.loadManifest()?.clips.count) ?? 0
        status = clipCount == 0 ? "No library yet: import from Photos to play your own clips." : "\(clipCount) clips in your library"
    }

    /// Lists albums only when the person asks, after Photos access is granted: touching PhotoKit
    /// collections before that can raise the permission prompt on its own.
    func listAlbums() {
        guard !listingAlbums else { return }
        listingAlbums = true
        albumNote = "Asking Photos for access"
        Task {
            defer { listingAlbums = false }
            guard await PhotosImporter.requestAccess() else {
                albumNote = "Photos access is off. Allow it in System Settings, Privacy and Security, Photos."
                return
            }
            albumNote = "Reading albums"
            let found = await Task.detached(priority: .userInitiated) { PhotosImporter.albums() }.value
            albums = found
            listedAlbums = true
            albumNote = found.isEmpty ? "No albums with videos; importing from every video." : "\(found.count) albums with videos"
        }
    }

    var requestProblem: String? {
        request.problem(calendar: .current, libraryClips: clipCount, albums: listedAlbums ? albums : nil)
    }

    func importChosen() {
        guard requestProblem == nil else { return }
        choosing = false
        importFromPhotos(criteria: request.criteria(calendar: .current, libraryClips: clipCount))
    }

    func importFromPhotos(criteria: PhotoCriteria) {
        guard !importing else { return }
        importing = true
        status = "Asking Photos for access"
        task = Task {
            defer { importing = false }
            guard await PhotosImporter.requestAccess() else {
                status = "Photos access is off. Allow it in System Settings, Privacy and Security, Photos."
                return
            }
            let importer = PhotosImporter(store: store)
            do {
                let result = try await importer.run(criteria: criteria) { state in
                    Task { @MainActor in
                        self.status = "Importing \(state.done) of \(state.total): \(state.added) added, \(state.skipped) skipped, \(state.failed) to retry"
                    }
                }
                refreshCount()
                status += result.total == 0 ? " (nothing new to import)" : ""
                reloadCount += 1
            } catch is CancellationError {
                refreshCount(); status += " (import stopped)"
            } catch {
                // Earlier checkpoints may have committed clips before the failure.
                refreshCount()
                status = "Import failed: \(error)"
            }
        }
    }

    func cancelImport() { task?.cancel() }
}

struct StudioView: NSViewRepresentable {
    let address: URL
    let generation: Int

    final class Coordinator { var generation = -1 }
    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.mediaTypesRequiringUserActionForPlayback = []
        return WKWebView(frame: .zero, configuration: configuration)
    }

    func updateNSView(_ view: WKWebView, context: Context) {
        guard context.coordinator.generation != generation else { return }
        context.coordinator.generation = generation
        view.load(URLRequest(url: address))
    }
}

struct ContentView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Button(model.importing ? "Stop" : "Import from Photos…") {
                    if model.importing { model.cancelImport() } else { model.choosing = true }
                }
                Spacer()
                Text(model.status).font(.callout).foregroundStyle(.secondary).lineLimit(1)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            Divider()
            if let address = model.address {
                StudioView(address: address, generation: model.reloadCount)
            } else {
                Spacer()
            }
        }
        .frame(minWidth: 900, minHeight: 600)
        .onAppear { model.start() }
        .sheet(isPresented: $model.choosing) { ImportPicker(model: model) }
    }
}

/// The import choice: which album, which days, how many clips, favourites or not.
struct ImportPicker: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Import from Photos").font(.headline)
            Form {
                HStack {
                    Picker("Album", selection: $model.request.albumIdentifier) {
                        Text("All videos").tag(String?.none)
                        if let missing = model.missingAlbum {
                            Text("Album no longer available").tag(Optional(missing))
                        }
                        ForEach(model.albums) { album in
                            Text("\(album.title) (\(album.videoCount))").tag(Optional(album.localIdentifier))
                        }
                    }
                    Button("List albums") { model.listAlbums() }.disabled(model.listingAlbums)
                }
                Text(model.albumNote).font(.caption).foregroundStyle(.secondary)
                Toggle("Only videos taken between", isOn: $model.request.limitDates)
                HStack {
                    DatePicker("From", selection: $model.request.firstDay, displayedComponents: .date)
                    DatePicker("through", selection: $model.request.lastDay, displayedComponents: .date)
                }
                .disabled(!model.request.limitDates)
                Toggle("Favourites only", isOn: $model.request.favoritesOnly)
                HStack {
                    Toggle("At most", isOn: $model.request.limitClips)
                    TextField("Clips", value: $model.request.clipCount, format: .number)
                        .frame(width: 70).disabled(!model.request.limitClips)
                    Stepper("clips", value: $model.request.clipCount, in: 1...LibraryLimits.maxClips)
                        .disabled(!model.request.limitClips)
                }
                Text("Videos from 1 to 30 seconds, favourites first and then newest first; ones already imported are skipped.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let problem = model.requestProblem {
                Text(problem).font(.callout).foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("Cancel") { model.choosing = false }.keyboardShortcut(.cancelAction)
                Button("Import") { model.importChosen() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(model.requestProblem != nil)
            }
        }
        .padding(20)
        .frame(width: 520)
    }
}

@main
struct SimvltaneaApp: App {
    // One window and one model: imports write a single library, so two windows must not run two imports.
    @StateObject private var model = AppModel()

    var body: some Scene {
        Window("Simvltanea", id: "main") { ContentView(model: model) }
    }
}
