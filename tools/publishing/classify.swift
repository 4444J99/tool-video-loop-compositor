import Foundation
import AVFoundation
import SoundAnalysis

final class Obs: NSObject, SNResultsObserving {
    var windows = 0, speechTop = 0
    var maxSpeech = 0.0
    var tops: [String: Int] = [:]
    var failure: Error?
    func request(_ request: SNRequest, didFailWithError error: Error) { failure = error }
    func request(_ request: SNRequest, didProduce result: SNResult) {
        guard let r = result as? SNClassificationResult, let top = r.classifications.first else { return }
        windows += 1
        tops[top.identifier, default: 0] += 1
        if top.identifier == "speech" { speechTop += 1 }
        maxSpeech = max(maxSpeech, r.classification(forIdentifier: "speech")?.confidence ?? 0)
    }
}
for path in CommandLine.arguments.dropFirst() {
    do {
        let analyzer = try SNAudioFileAnalyzer(url: URL(fileURLWithPath: path))
        let req = try SNClassifySoundRequest(classifierIdentifier: .version1)
        req.windowDuration = CMTimeMakeWithSeconds(1.0, preferredTimescale: 48000)
        req.overlapFactor = 0.5
        let o = Obs()
        try analyzer.add(req, withObserver: o)
        analyzer.analyze()
        if let failure = o.failure { throw failure }
        let tops = o.tops.sorted { $0.value > $1.value }.map { "\($0.key):\($0.value)" }.joined(separator: " ")
        print("\((path as NSString).lastPathComponent) windows=\(o.windows) speechTop=\(o.speechTop) maxSpeech=\(String(format: "%.6f", o.maxSpeech)) | \(tops)")
    } catch { print("\(path) ERROR \(error)") }
}
