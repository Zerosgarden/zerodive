// Ear — the assistant's ear (and mouth): microphone with Apple's voice processing (echo cancellation like FaceTime,
// noise suppression), on-device speech recognition (SpeechAnalyzer / SpeechTranscriber, macOS 26+) and playback of
// the assistant's voice through the SAME audio engine, so the echo of its own voice is removed from the mic.
// The user can talk while the assistant speaks ("barge-in").
//
// Modes
//   Ear live --locale de-DE [--aec 0] [--silent] [--file x.wav] [--levels]
//   Ear --languages          -> one JSON line {"languages": [{"id", "name", "installed"}]}
//   Ear --install de-DE      -> downloads the on-device speech model: {"event":"progress","fraction":0.4} … {"event":"installed"}
//
// live: stdin, framed: 1 byte kind + 4 bytes little-endian length + payload
//   'M' "1"/"0" = mic on/off · 'P' "<id>\t<path>" = play an audio file (queued) · 'X' = stop playback now
//   'H' = pause playback · 'W' = resume · 'E' = end the current speech segment now
// live: stdout, JSON lines with field "event":
//   ready{aec} · mic{on, aec, format?, start?, file?, error?} · speech_start{t} · speech_sure{t} · partial{text}
//   segment{text, duration, finalize, t, length, aborted?} · playing{id, duration} · played{id, ok, reason?}
//   levels{max, floor, threshold, speaking} (only with --levels) · info{text} · error{text, code?}
//   duration = seconds of voiced audio in the segment, finalize = seconds the recognizer needed after the pause,
//   length = total segment seconds, t = audio seconds since start (for measurements).
// --file: reads a WAV in real time instead of the mic (tests, silent). --silent: plays nothing audible (only waits).
//
// Speech detection: level against a tracked noise floor (×3.5, min 0.006, ≥60 ms voiced within 0.12 s ->
// speech_start, 0.22 s -> speech_sure, 0.35 s silence -> segment), 0.45 s pre-roll, max 15 s per segment.

import AVFoundation
import Foundation
import Speech

let outputLock = NSLock()
func emit(_ event: String, _ fields: [String: Any] = [:]) {
    var d = fields
    d["event"] = event
    if let j = try? JSONSerialization.data(withJSONObject: d), let s = String(data: j, encoding: .utf8) {
        outputLock.lock()
        FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!)
        outputLock.unlock()
    }
}

func printJSON(_ object: [String: Any]) {
    if let j = try? JSONSerialization.data(withJSONObject: object), let s = String(data: j, encoding: .utf8) {
        print(s)
        fflush(stdout)
    }
}

let arguments = Array(CommandLine.arguments.dropFirst())
func option(_ name: String) -> String? {
    guard let i = arguments.firstIndex(of: name), i + 1 < arguments.count else { return nil }
    return arguments[i + 1]
}

enum Command {
    case mic(Bool), buffer(AVAudioPCMBuffer), play(String, String), stop, pause, resume, endSegment
    case played(String), restart
}

// MARK: - Recognizer (one SpeechAnalyzer session per speech segment)

@available(macOS 26.0, *)
final class Recognizer {
    let locale: Locale
    var target: AVAudioFormat?
    var converter: AVAudioConverter?
    var converterFrom: AVAudioFormat?
    var input: AsyncStream<AnalyzerInput>.Continuation?
    var analyzer: SpeechAnalyzer?
    var reader: Task<Void, Never>?
    var finalParts: [String] = []
    var volatile = ""
    var reported = ""

    init(locale: Locale) { self.locale = locale }

    var fullText: String {
        (finalParts + [volatile]).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
            .joined(separator: " ")
    }

    func makeTranscriber() -> SpeechTranscriber {
        SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults, .fastResults],
                          attributeOptions: [])
    }

    func begin() async throws {
        if analyzer != nil { _ = try? await end() }
        let transcriber = makeTranscriber()
        let a = SpeechAnalyzer(modules: [transcriber])
        if target == nil {
            target = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber])
        }
        let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream()
        input = continuation
        finalParts = []; volatile = ""; reported = ""
        reader = Task { [weak self] in
            do {
                for try await r in transcriber.results {
                    guard let self = self else { return }
                    let text = String(r.text.characters)
                    if r.isFinal { self.finalParts.append(text); self.volatile = "" } else { self.volatile = text }
                    let all = self.fullText
                    if all != self.reported { self.reported = all; emit("partial", ["text": all]) }
                }
            } catch {
                emit("error", ["text": "\(error)"])
            }
        }
        try await a.start(inputSequence: stream)
        analyzer = a
    }

    /// Mic buffer (Float32 mono, mic rate) -> recognizer format.
    func feed(_ b: AVAudioPCMBuffer) {
        guard let input = input, let target = target else { return }
        if b.format == target { input.yield(AnalyzerInput(buffer: b)); return }
        if converter == nil || converterFrom != b.format {
            converter = AVAudioConverter(from: b.format, to: target)
            converterFrom = b.format
        }
        guard let c = converter, let out = Recognizer.convert(b, c, target) else { return }
        input.yield(AnalyzerInput(buffer: out))
    }

    /// Warm-up: a short silent buffer, so the first real sentence starts immediately.
    func feedSilence(seconds: Double) {
        guard let f = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000, channels: 1, interleaved: false),
              let b = AVAudioPCMBuffer(pcmFormat: f, frameCapacity: AVAudioFrameCount(16000 * seconds)) else { return }
        b.frameLength = b.frameCapacity
        if let z = b.floatChannelData { memset(z[0], 0, Int(b.frameLength) * MemoryLayout<Float>.size) }
        feed(b)
    }

    static func convert(_ raw: AVAudioPCMBuffer, _ converter: AVAudioConverter, _ target: AVAudioFormat) -> AVAudioPCMBuffer? {
        let capacity = AVAudioFrameCount(Double(raw.frameLength) * target.sampleRate / raw.format.sampleRate) + 64
        guard let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else { return nil }
        var given = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if given { status.pointee = .noDataNow; return nil }
            given = true
            status.pointee = .haveData
            return raw
        }
        return out.frameLength > 0 ? out : nil
    }

    @discardableResult
    func end() async throws -> String {
        guard let a = analyzer else { return "" }
        input?.finish()
        input = nil
        analyzer = nil
        try await a.finalizeAndFinishThroughEndOfInput()
        _ = await reader?.value
        reader = nil
        return fullText
    }
}

// MARK: - stdin (own blocking thread) -> commands, processed in order

let (commands, commandStream) = AsyncStream<Command>.makeStream()

func startStdinReader() {
    Thread.detachNewThread {
        let input = FileHandle.standardInput
        func read(_ n: Int) -> Data? {
            var d = Data()
            while d.count < n {
                let chunk = input.readData(ofLength: n - d.count)
                if chunk.isEmpty { return nil }
                d.append(chunk)
            }
            return d
        }
        while let head = read(5) {
            let kind = head[0]
            let length = Int(head[1]) | Int(head[2]) << 8 | Int(head[3]) << 16 | Int(head[4]) << 24
            let data = length > 0 ? (read(length) ?? Data()) : Data()
            let text = String(data: data, encoding: .utf8) ?? ""
            switch kind {
            case UInt8(ascii: "M"): commandStream.yield(.mic(text == "1"))
            case UInt8(ascii: "P"):
                let parts = text.split(separator: "\t", maxSplits: 1).map(String.init)
                if parts.count == 2 { commandStream.yield(.play(parts[0], parts[1])) }
            case UInt8(ascii: "X"): commandStream.yield(.stop)
            case UInt8(ascii: "H"): commandStream.yield(.pause)
            case UInt8(ascii: "W"): commandStream.yield(.resume)
            case UInt8(ascii: "E"): commandStream.yield(.endSegment)
            default: break
            }
        }
        commandStream.finish()   // brain is gone -> ear ends
    }
}

// MARK: - Helpers

func monoCopy(_ b: AVAudioPCMBuffer, _ mono: AVAudioFormat) -> AVAudioPCMBuffer? {
    let n = Int(b.frameLength)
    guard n > 0, let k = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: b.frameLength),
          let z = k.floatChannelData else { return nil }
    k.frameLength = b.frameLength
    if let q = b.floatChannelData {
        if b.format.isInterleaved {
            let c = Int(b.format.channelCount)
            for i in 0..<n { z[0][i] = q[0][i * c] }
        } else {
            memcpy(z[0], q[0], n * MemoryLayout<Float>.size)       // channel 0 = the processed voice
        }
    } else if let q = b.int16ChannelData {
        let c = b.format.isInterleaved ? Int(b.format.channelCount) : 1
        for i in 0..<n { z[0][i] = Float(q[0][i * c]) / 32768 }
    } else {
        return nil
    }
    return k
}

func level(_ b: AVAudioPCMBuffer) -> Float {
    guard let z = b.floatChannelData, b.frameLength > 0 else { return 0 }
    var s: Float = 0
    let n = Int(b.frameLength)
    for i in 0..<n { s += z[0][i] * z[0][i] }
    return (s / Float(n)).squareRoot()
}

// MARK: - Live engine: mic + speech detection + playback in one

@available(macOS 26.0, *)
final class Engine {
    let recognizer: Recognizer
    let wantsAEC = option("--aec") != "0"
    let silent = arguments.contains("--silent")
    let file = option("--file")
    let reportLevels = arguments.contains("--levels")
    // Speech detection by level. Values measured with Apple's voice processing.
    let minStart = Float(option("--min") ?? "") ?? 0.006   // never count anything quieter as speech
    let factor = Float(option("--factor") ?? "") ?? 3.5    // speech = this much louder than the noise floor
    let pauseLength = Double(option("--pause") ?? "") ?? 0.35   // this much silence -> segment done
    let onsetNeeded = 0.06                                 // this much voiced audio within 0.12 s -> speech_start
    let sureNeeded = 0.22                                  // this much -> speech_sure (pause the voice)
    let segmentMax = 15.0

    var engine: AVAudioEngine?
    var player: AVAudioPlayerNode?
    let playFormat = AVAudioFormat(standardFormatWithSampleRate: 24000, channels: 1)!   // edge-tts: 24 kHz mono
    var playConverters: [String: AVAudioConverter] = [:]
    var aecOn = false
    var micOn = false
    var format = ""
    var fileTask: Task<Void, Never>?
    var observer: NSObjectProtocol?

    var floor: Float = 0.002
    var speaking = false
    var voiced = 0.0, quiet = 0.0, segmentLength = 0.0
    var onset: [(Double, Double)] = []
    var preroll: [AVAudioPCMBuffer] = []
    var prerollLength = 0.0
    var sureReported = false
    var clock = 0.0                      // processed audio seconds since start (for measurements)
    var levelSeconds = 0.0, levelMax: Float = 0

    var queued: [String] = []            // ids playing or waiting
    var paused = false
    var silentEnds: [String: Task<Void, Never>] = [:]

    var isPlaying: Bool { !queued.isEmpty && !paused }

    init(recognizer: Recognizer) { self.recognizer = recognizer }

    // ---------------- Mic ----------------
    /// Build the audio graph once (voice processing on, player attached) — the mic stays CLOSED.
    /// Enabling voice processing takes ~0.75 s; afterwards the mic starts in ~0.05 s. So do it ahead of time.
    @discardableResult
    func build() -> Bool {
        if file != nil { return true }
        if let o = observer { NotificationCenter.default.removeObserver(o); observer = nil }
        if let old = engine { old.inputNode.removeTap(onBus: 0); old.stop() }
        engine = nil; player = nil
        let e = AVAudioEngine()
        // IMPORTANT: touch output + mixer BEFORE enabling voice processing, otherwise starting fails with -10875
        // (kAUInitialize on the output) as soon as a player node is attached (measured: 0/4 vs. 8/8).
        _ = e.outputNode
        _ = e.mainMixerNode
        let input = e.inputNode
        aecOn = false
        if wantsAEC {
            do {
                try input.setVoiceProcessingEnabled(true)
                aecOn = true
                // do not duck other audio (music, videos) while the assistant listens
                input.voiceProcessingOtherAudioDuckingConfiguration =
                    AVAudioVoiceProcessingOtherAudioDuckingConfiguration(enableAdvancedDucking: false, duckingLevel: .min)
            } catch {
                emit("info", ["text": "echo cancellation not available (\(error)) -> without"])
            }
        }
        let fmt = input.outputFormat(forBus: 0)
        guard fmt.sampleRate > 0, fmt.channelCount > 0,
              let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: fmt.sampleRate, channels: 1, interleaved: false)
        else {
            emit("error", ["text": "No microphone found.", "code": "no_mic"])
            return false
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { b, _ in
            if let m = monoCopy(b, mono) { commandStream.yield(.buffer(m)) }
        }
        let p = AVAudioPlayerNode()
        e.attach(p)
        e.connect(p, to: e.mainMixerNode, format: playFormat)
        e.prepare()
        engine = e
        player = p
        format = "\(Int(fmt.sampleRate)) Hz, \(fmt.channelCount) channels"
        observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: e,
                                                          queue: nil) { _ in commandStream.yield(.restart) }
        return true
    }

    func micOnNow() async {
        if micOn { return }
        floor = 0.002
        if let path = file {
            micOn = true
            startFile(path)
            emit("mic", ["on": true, "aec": false, "file": true])
            return
        }
        let t0 = Date()
        if engine == nil && !build() { emit("mic", ["on": false, "error": "build"]); return }
        do {
            try engine?.start()
        } catch {
            emit("info", ["text": "mic start failed (\(error)) -> rebuilding"])
            guard build() else { emit("mic", ["on": false, "error": "build"]); return }
            do { try engine?.start() } catch {
                emit("error", ["text": "Microphone does not start: \(error)", "code": "mic_start"])
                emit("mic", ["on": false, "error": "start"])
                return
            }
        }
        micOn = true
        emit("mic", ["on": true, "aec": aecOn, "format": format, "start": Date().timeIntervalSince(t0)])
    }

    func micOff(report: Bool = true) {
        if !micOn {
            if report { emit("mic", ["on": false]) }
            return
        }
        micOn = false
        fileTask?.cancel(); fileTask = nil
        stopPlayback()
        engine?.stop()          // mic really closed (the graph stays built -> next start ~0.05 s)
        if speaking {
            speaking = false
            Task { [recognizer] in _ = try? await recognizer.end() }
            emit("segment", ["text": "", "duration": voiced, "finalize": 0.0, "t": clock, "length": segmentLength,
                             "aborted": true])
        }
        preroll.removeAll(); prerollLength = 0; onset.removeAll()
        if report { emit("mic", ["on": false]) }
    }

    func restart() async {
        // audio device changed (e.g. headphones) -> rebuild, mic on again if it was on
        guard file == nil else { return }
        if micOn, let e = engine, e.isRunning { return }    // notification without a real outage
        emit("info", ["text": "audio device changed -> rebuilding"])
        let wasOn = micOn
        if wasOn { micOff(report: false) }
        build()
        if wasOn { await micOnNow() }
    }

    func startFile(_ path: String) {
        fileTask = Task {
            guard let f = try? AVAudioFile(forReading: URL(fileURLWithPath: path)),
                  let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: f.processingFormat.sampleRate,
                                           channels: 1, interleaved: false)
            else { emit("error", ["text": "file not readable: \(path)"]); return }
            let block: AVAudioFrameCount = 1024
            let tick = Double(block) / f.processingFormat.sampleRate
            var next = Date()
            while !Task.isCancelled {
                guard let raw = AVAudioPCMBuffer(pcmFormat: f.processingFormat, frameCapacity: block) else { break }
                do { try f.read(into: raw, frameCount: block) } catch { break }
                if raw.frameLength == 0 { break }
                if let m = monoCopy(raw, mono) { commandStream.yield(.buffer(m)) }
                next = next.addingTimeInterval(tick)
                let wait = next.timeIntervalSinceNow
                if wait > 0 { try? await Task.sleep(nanoseconds: UInt64(wait * 1e9)) }
            }
            emit("info", ["text": "file finished"])
        }
    }

    // ---------------- Speech detection ----------------
    func process(_ b: AVAudioPCMBuffer) async {
        guard micOn else { return }
        let duration = Double(b.frameLength) / b.format.sampleRate
        clock += duration
        let p = level(b)
        var start = max(floor * factor, minStart)
        if isPlaying { start *= aecOn ? 1.6 : 5.0 }       // do not take the echo of our own voice for the user
        let hold = start * 0.6

        if reportLevels {
            levelSeconds += duration; levelMax = max(levelMax, p)
            if levelSeconds >= 1.0 {
                emit("levels", ["max": Double(levelMax), "floor": Double(floor), "threshold": Double(start), "speaking": speaking])
                levelSeconds = 0; levelMax = 0
            }
        }

        if !speaking {
            preroll.append(b); prerollLength += duration
            while prerollLength > 0.45, preroll.count > 1 {
                prerollLength -= Double(preroll[0].frameLength) / preroll[0].format.sampleRate
                preroll.removeFirst()
            }
            onset.append((p > start ? duration : 0, duration))
            var total = onset.reduce(0) { $0 + $1.1 }
            while total > 0.12, onset.count > 1 { total -= onset[0].1; onset.removeFirst() }
            let loud = onset.reduce(0) { $0 + $1.0 }
            if loud >= onsetNeeded {
                speaking = true
                voiced = loud; quiet = 0; segmentLength = prerollLength; sureReported = false
                do { try await recognizer.begin() } catch { emit("error", ["text": "recognition does not start: \(error)"]) }
                for v in preroll { recognizer.feed(v) }
                preroll.removeAll(); prerollLength = 0; onset.removeAll()
                emit("speech_start", ["t": clock])
            } else if p < start {
                // track the noise floor: down fast, up slowly
                floor = p < floor ? floor * 0.85 + p * 0.15 : floor * 0.995 + p * 0.005
                floor = min(max(floor, 0.00005), 0.05)
            }
            return
        }

        recognizer.feed(b)
        segmentLength += duration
        if p > hold {
            quiet = 0
            if p > start { voiced += duration }
        } else {
            quiet += duration
        }
        if !sureReported && voiced >= sureNeeded {
            sureReported = true
            emit("speech_sure", ["t": clock])
        }
        if quiet >= pauseLength || segmentLength >= segmentMax { await endSegment() }
    }

    func endSegment() async {
        guard speaking else { return }
        speaking = false
        let t0 = Date()
        var text = ""
        do { text = try await recognizer.end() } catch { text = recognizer.fullText }
        emit("segment", ["text": text, "duration": voiced, "finalize": Date().timeIntervalSince(t0),
                         "t": clock, "length": segmentLength])
        onset.removeAll()
    }

    // ---------------- Playback (same graph -> echo is cancelled) ----------------
    func play(_ id: String, _ path: String) {
        do {
            let f = try AVAudioFile(forReading: URL(fileURLWithPath: path))
            let length = Double(f.length) / f.processingFormat.sampleRate
            if silent || file != nil {
                queued.append(id)
                emit("playing", ["id": id, "duration": length])
                silentEnds[id] = Task {
                    try? await Task.sleep(nanoseconds: UInt64(length * 1e9))
                    if !Task.isCancelled { commandStream.yield(.played(id)) }
                }
                return
            }
            guard let p = player, engine?.isRunning == true else {
                emit("played", ["id": id, "ok": false, "reason": "mic off"])
                return
            }
            guard let raw = AVAudioPCMBuffer(pcmFormat: f.processingFormat, frameCapacity: AVAudioFrameCount(f.length) + 8192)
            else { throw NSError(domain: "Ear", code: 1) }
            try f.read(into: raw)
            guard raw.frameLength > 0 else { throw NSError(domain: "Ear", code: 4, userInfo: [NSLocalizedDescriptionKey: "empty file"]) }
            var buffer = raw
            if raw.format != playFormat {
                let key = "\(raw.format)"
                if playConverters[key] == nil { playConverters[key] = AVAudioConverter(from: raw.format, to: playFormat) }
                guard let c = playConverters[key] else { throw NSError(domain: "Ear", code: 2) }
                c.reset()
                let capacity = AVAudioFrameCount(Double(raw.frameLength) * playFormat.sampleRate / raw.format.sampleRate) + 1024
                guard let out = AVAudioPCMBuffer(pcmFormat: playFormat, frameCapacity: capacity) else { throw NSError(domain: "Ear", code: 3) }
                var given = false
                var error: NSError?
                let status = c.convert(to: out, error: &error) { _, s in
                    if given { s.pointee = .endOfStream; return nil }
                    given = true
                    s.pointee = .haveData
                    return raw
                }
                if status == .error || error != nil || out.frameLength == 0 {
                    throw error ?? NSError(domain: "Ear", code: 5, userInfo: [NSLocalizedDescriptionKey: "conversion failed"])
                }
                buffer = out
            }
            queued.append(id)
            p.scheduleBuffer(buffer, at: nil, options: [], completionCallbackType: .dataPlayedBack) { _ in
                commandStream.yield(.played(id))
            }
            if !paused && !p.isPlaying { p.play() }
            emit("playing", ["id": id, "duration": length])
        } catch {
            emit("played", ["id": id, "ok": false, "reason": "\(error)"])
        }
    }

    func played(_ id: String) {
        guard let i = queued.firstIndex(of: id) else { return }   // already reported as stopped
        queued.remove(at: i)
        silentEnds[id] = nil
        emit("played", ["id": id, "ok": true])
    }

    func stopPlayback() {
        let gone = queued
        queued.removeAll()
        paused = false
        for (_, t) in silentEnds { t.cancel() }
        silentEnds.removeAll()
        player?.stop()
        for id in gone { emit("played", ["id": id, "ok": false, "reason": "stopped"]) }
    }

    func pause() {
        guard !queued.isEmpty, !paused else { return }
        paused = true
        player?.pause()
    }

    func resume() {
        guard paused else { return }
        paused = false
        if let p = player, !queued.isEmpty { p.play() }
    }
}

// MARK: - Languages / install

@available(macOS 26.0, *)
func bcp47(_ l: Locale) -> String { l.identifier(.bcp47) }

@available(macOS 26.0, *)
func listLanguages() async {
    let supported = await SpeechTranscriber.supportedLocales
    let installed = Set(await SpeechTranscriber.installedLocales.map { bcp47($0) })
    let display = Locale(identifier: Locale.preferredLanguages.first ?? "en")
    let list = supported.map { l -> [String: Any] in
        let id = bcp47(l)
        return ["id": id, "name": display.localizedString(forIdentifier: id) ?? id, "installed": installed.contains(id)]
    }.sorted { ($0["name"] as? String ?? "") < ($1["name"] as? String ?? "") }
    printJSON(["languages": list])
}

/// Makes sure the on-device model for the locale is there; downloads it with progress events if not.
@available(macOS 26.0, *)
func ensureInstalled(_ locale: Locale) async throws {
    let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [], attributeOptions: [])
    if await AssetInventory.status(forModules: [transcriber]) == .installed { return }
    _ = try? await AssetInventory.reserve(locale: locale)
    guard let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) else { return }
    let progress = request.progress
    let reporter = Task {
        var last = -1.0
        while !Task.isCancelled {
            let f = progress.fractionCompleted
            if f != last { last = f; emit("progress", ["fraction": f]) }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
    }
    defer { reporter.cancel() }
    try await request.downloadAndInstall()
}

@available(macOS 26.0, *)
func resolveLocale(_ id: String) async -> Locale? {
    await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: id))
}

// MARK: - Start

guard #available(macOS 26.0, *) else {
    emit("error", ["text": "Needs macOS 26 or newer (SpeechAnalyzer).", "code": "macos"])
    exit(1)
}

let done = DispatchSemaphore(value: 0)

if arguments.contains("--languages") {
    Task { await listLanguages(); done.signal() }
    done.wait()
    exit(0)
}

if let id = option("--install") {
    Task {
        guard let locale = await resolveLocale(id) else {
            emit("error", ["text": "Language not supported: \(id)", "code": "unsupported"]); exit(2)
        }
        do {
            try await ensureInstalled(locale)
            emit("installed", ["id": bcp47(locale)])
            exit(0)
        } catch {
            emit("error", ["text": "\(error)", "code": "install"]); exit(3)
        }
    }
    done.wait()
}

guard arguments.first == "live" else {
    FileHandle.standardError.write("usage: Ear live --locale de-DE [--aec 0] [--silent] [--file x.wav] [--levels] | --languages | --install <locale>\n".data(using: .utf8)!)
    exit(64)
}

startStdinReader()
Task {
    let wanted = option("--locale") ?? Locale.preferredLanguages.first ?? "en-US"
    guard let locale = await resolveLocale(wanted) else {
        emit("error", ["text": "Language not supported for on-device speech recognition: \(wanted)", "code": "unsupported"])
        exit(2)
    }
    do {
        try await ensureInstalled(locale)
    } catch {
        emit("error", ["text": "Speech model for \(bcp47(locale)) could not be installed: \(error)", "code": "install"])
        exit(3)
    }
    let recognizer = Recognizer(locale: locale)
    let engine = Engine(recognizer: recognizer)
    // Warm-up: recognize a short silence once, so the first real sentence starts immediately
    do {
        try await recognizer.begin()
        recognizer.feedSilence(seconds: 0.2)
        try await recognizer.end()
        engine.build()
        emit("ready", ["aec": engine.aecOn, "locale": bcp47(locale)])
    } catch {
        emit("error", ["text": "start: \(error)", "code": "start"])
    }
    for await c in commands {
        switch c {
        case .mic(let on): if on { await engine.micOnNow() } else { engine.micOff() }
        case .buffer(let b): await engine.process(b)
        case .play(let id, let path): engine.play(id, path)
        case .played(let id): engine.played(id)
        case .stop: engine.stopPlayback()
        case .pause: engine.pause()
        case .resume: engine.resume()
        case .endSegment: await engine.endSegment()
        case .restart: await engine.restart()
        }
    }
    engine.micOff(report: false)
    done.signal()
}
done.wait()
