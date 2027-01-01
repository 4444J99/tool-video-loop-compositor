import Foundation
import AVFoundation
import SoundAnalysis

final class Obs: NSObject, SNResultsObserving {
    var windows = 0, speechTop = 0
    var maxSpeech = 0.0
    var tops: [String: Int] = [:]
    var peaks: [String: Double] = [:]
    var failure: Error?
    func request(_ request: SNRequest, didFailWithError error: Error) { failure = error }
    func request(_ request: SNRequest, didProduce result: SNResult) {
        guard let r = result as? SNClassificationResult, let top = r.classifications.first else { return }
        windows += 1
        tops[top.identifier, default: 0] += 1
        if top.identifier == "speech" { speechTop += 1 }
        maxSpeech = max(maxSpeech, r.classification(forIdentifier: "speech")?.confidence ?? 0)
        // A sound under a louder one is never the top label: keep each label's highest confidence too.
        for c in r.classifications where c.confidence >= 0.01 {
            peaks[c.identifier] = max(peaks[c.identifier] ?? 0, c.confidence)
        }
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
        // Full precision: a rounded 0.1504 reads as 0.150 and passes a "above 0.15" hold.
        let peaks = o.peaks.sorted { $0.value > $1.value }.map { "\($0.key):\(String(format: "%.17f", $0.value))" }.joined(separator: ",")
        print("\((path as NSString).lastPathComponent) windows=\(o.windows) speechTop=\(o.speechTop) maxSpeech=\(String(format: "%.17f", o.maxSpeech)) peaks=\(peaks) | \(tops)")
    } catch { print("\(path) ERROR \(error)") }
}
