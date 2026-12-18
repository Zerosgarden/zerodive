// The brain (Python) is a child process of the app. brain -> app: JSON lines on its stdout. app -> brain: HTTP GET
// to 127.0.0.1:APP_PORT with the header X-App-Token. Its stderr is appended to ~/Library/Logs/<name>/brain.log
// (private, rotated). A crashed brain is restarted (at most every 10 s); after 5 failures within 2 minutes the app
// gives up and shows an error instead of looping. The brain gets an explicit allow-list environment (no stray
// tokens/credentials from the user's shell). Development overrides (APP_BRAIN_CMD, APP_EAR, APP_EAR_ARGS …) work
// only when the app does not run from a bundle. See docs/ARCHITECTURE.md.

import AppKit
import Security

final class Brain {
    private(set) var process: Process?
    private(set) var port: Int = 0
    private(set) var token = ""
    private var lastStart = Date.distantPast
    private var stopping = false
    private var restartWork: DispatchWorkItem?
    private var splitter = LineSplitter()
    private let bufferLock = NSLock()
    private lazy var log = LogFile(Log.folder.appendingPathComponent("brain.log"))
    private var failures: [Date] = []
    private(set) var failed = false          // gave up after too many crashes in a short time
    var onMessage: (([String: Any]) -> Void)?
    var onStart: (() -> Void)?
    var onFailed: (() -> Void)?
    var running: Bool { process?.isRunning == true }

    static let maxFailures = 5
    static let failureWindow: TimeInterval = 120
    /// seconds between starts (tests may shorten it – development builds only)
    static var restartDelay: Double {
        if !Product.isBundled, let v = ProcessInfo.processInfo.environment["APP_RESTART_DELAY"].flatMap(Double.init) { return v }
        return 10
    }

    // MARK: Paths

    static var resources: URL { Bundle.main.resourceURL ?? URL(fileURLWithPath: FileManager.default.currentDirectoryPath) }

    static var supportFolder: URL {
        let f = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(Product.name, isDirectory: true)
        try? FileManager.default.createDirectory(at: f, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return f
    }

    /// The Ear: APP_EAR (development only) or next to the app executable (<name>Ear, then Ear).
    static var earPath: String {
        if !Product.isBundled, let e = ProcessInfo.processInfo.environment["APP_EAR"], !e.isEmpty { return e }
        let dir = Bundle.main.executableURL?.deletingLastPathComponent() ?? URL(fileURLWithPath: ".")
        for name in ["\(Product.name)Ear", "Ear"] {
            let p = dir.appendingPathComponent(name).path
            if FileManager.default.isExecutableFile(atPath: p) { return p }
        }
        return dir.appendingPathComponent("\(Product.name)Ear").path
    }

    /// (executable, arguments, working directory) or nil if there is no brain to start.
    static func command() -> (URL, [String], URL)? {
        // development only: a bundled app never runs a command from the environment (anything that can set launchd
        // variables would otherwise get code execution with all of the app's permissions)
        if !Product.isBundled, let cmd = ProcessInfo.processInfo.environment["APP_BRAIN_CMD"], !cmd.isEmpty {
            let cwd = ProcessInfo.processInfo.environment["APP_BRAIN_CWD"].map { URL(fileURLWithPath: $0) }
                ?? URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
            return (URL(fileURLWithPath: "/bin/sh"), ["-c", "exec " + cmd], cwd)
        }
        let python = resources.appendingPathComponent("python/bin/python3")
        guard FileManager.default.isExecutableFile(atPath: python.path) else { return nil }
        // -s/-B + the env below: nothing may be written into the signed bundle at runtime
        return (python, ["-s", "-B", "-m", "brain"], resources)
    }

    static func freePort() -> Int {
        let s = socket(AF_INET, SOCK_STREAM, 0)
        guard s >= 0 else { return 8790 }
        defer { close(s) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        addr.sin_port = 0
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let bound = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(s, $0, len) == 0 && getsockname(s, $0, &len) == 0 }
        }
        return bound ? Int(UInt16(bigEndian: addr.sin_port)) : 8790
    }

    static func randomToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 24)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        return Data(bytes).base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }

    /// Which variables of the app's own environment may reach the brain: an allow-list, so tokens and credentials
    /// the user has in their shell (GITHUB_TOKEN, AWS keys …) never do. Cloud credentials only when that cloud is
    /// switched on with CLAUDE_CODE_USE_*. Development knobs only outside a bundle.
    static func allowedEnvironment(_ source: [String: String], bundled: Bool) -> [String: String] {
        let exact: Set<String> = ["PATH", "HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "SHELL", "TERM",
                                  "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
                                  "https_proxy", "http_proxy", "no_proxy"]
        let devOnly: Set<String> = ["APP_BRAIN_CMD", "APP_BRAIN_CWD", "APP_EAR", "APP_EAR_ARGS", "APP_KEEP_CLAUDE_CONFIG",
                                    "APP_NO_MODEL", "APP_RESTART_DELAY", "APP_DEFAULTS_SUITE", "APP_NO_KEYCHAIN"]
        let clouds: [(String, [String])] = [("CLAUDE_CODE_USE_BEDROCK", ["AWS_"]), ("CLAUDE_CODE_USE_VERTEX", ["GOOGLE_", "CLOUD_ML_", "VERTEX_"]),
                                            ("CLAUDE_CODE_USE_FOUNDRY", ["AZURE_", "ANTHROPIC_FOUNDRY_"]),
                                            ("CLAUDE_CODE_USE_ANTHROPIC_AWS", ["AWS_", "ANTHROPIC_AWS_"])]
        var cloudPrefixes: [String] = []
        for (flag, prefixes) in clouds where !(source[flag] ?? "").isEmpty && source[flag] != "0" { cloudPrefixes += prefixes }
        var env: [String: String] = [:]
        for (k, v) in source {
            if bundled && devOnly.contains(k) { continue }
            if exact.contains(k) || k.hasPrefix("LC_") || k.hasPrefix("APP_") || k.hasPrefix("CLAUDE_CODE_USE_")
                || cloudPrefixes.contains(where: { k.hasPrefix($0) }) {
                env[k] = v
            }
        }
        return env
    }

    /// Environment for the brain (docs/ARCHITECTURE.md).
    func environment() -> [String: String] {
        var env = Brain.allowedEnvironment(ProcessInfo.processInfo.environment, bundled: Product.isBundled)
        env["APP_NAME"] = Product.name
        env["APP_PORT"] = String(port)
        env["APP_TOKEN"] = token
        env["APP_LANG"] = Settings.language
        env["APP_VOICE"] = Settings.voice
        env["APP_EAR"] = Brain.earPath
        env["APP_SUPPORT"] = Brain.supportFolder.path
        env["APP_PARENT_PID"] = String(ProcessInfo.processInfo.processIdentifier)
        env["APP_BLOCKED"] = Settings.blockedSites.joined(separator: ",")
        if let key = Keychain.apiKey { env["ANTHROPIC_API_KEY"] = key }
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env.removeValue(forKey: "APP_BRAIN_CMD")
        env.removeValue(forKey: "APP_BRAIN_CWD")
        return env
    }

    // MARK: Lifecycle

    func start() {
        guard !running, !failed else { return }
        restartWork?.cancel()
        guard let (exe, args, cwd) = Brain.command() else {
            Log.info("no brain to start (APP_BRAIN_CMD not set and no embedded Python in Resources/python)")
            return
        }
        stopping = false
        port = Brain.freePort()
        token = Brain.randomToken()
        let p = Process()
        p.executableURL = exe
        p.arguments = args
        p.currentDirectoryURL = cwd
        p.environment = environment()
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err
        p.standardInput = Pipe()            // never inherit the app's stdin
        bufferLock.lock(); splitter = LineSplitter(); bufferLock.unlock()
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            self?.received(d)
        }
        let log = self.log
        err.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            log.write(d)
            if !Product.isBundled { FileHandle.standardError.write(d) }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async { self?.ended(proc) }
        }
        do {
            try p.run()
            process = p
            lastStart = Date()
            Log.info("brain started (pid \(p.processIdentifier), port \(port))")
            onStart?()
        } catch {
            Log.info("brain did not start: \(error)")
            scheduleRestart()
        }
    }

    private func received(_ data: Data) {
        bufferLock.lock()
        let lines = splitter.feed(data)
        let dropped = splitter.takeDropped()
        bufferLock.unlock()
        if dropped > 0 { Log.info("brain stdout: dropped an over-long line (\(dropped) bytes)") }
        for line in lines where !line.isEmpty {
            guard let j = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else {
                Log.info("brain stdout (not JSON): \(String(data: line.prefix(200), encoding: .utf8) ?? "?")")
                continue
            }
            DispatchQueue.main.async { [weak self] in self?.onMessage?(j) }
        }
    }

    private func ended(_ proc: Process) {
        guard proc === process else { return }
        process = nil
        Log.info("brain ended (code \(proc.terminationStatus))")
        textInput.cancel()
        drawing.remove(fast: true)
        controller.brainGone()
        if !stopping {
            let now = Date()
            failures = failures.filter { now.timeIntervalSince($0) < Brain.failureWindow } + [now]
            if failures.count >= Brain.maxFailures {
                failed = true
                Log.info("brain failed \(failures.count)× within \(Int(Brain.failureWindow)) s – not restarting (see brain.log)")
                onFailed?()
                return
            }
            scheduleRestart()
        }
    }

    private func scheduleRestart() {
        restartWork?.cancel()
        let wait = max(0, Brain.restartDelay - Date().timeIntervalSince(lastStart))
        let work = DispatchWorkItem { [weak self] in self?.start() }
        restartWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + wait, execute: work)
        Log.info("brain restart in \(Int(wait.rounded())) s")
    }

    /// Stop (quit) – the brain also exits by itself when APP_PARENT_PID is gone. Waits OFF the main thread;
    /// `done` runs on the main thread once the brain is gone (SIGKILL after `wait` seconds).
    func stop(wait: Double = 3, done: (() -> Void)? = nil) {
        stopping = true
        restartWork?.cancel()
        guard let p = process, p.isRunning else { done?(); return }
        p.terminate()
        DispatchQueue.global(qos: .userInitiated).async {
            let deadline = Date().addingTimeInterval(wait)
            while p.isRunning && Date() < deadline { usleep(50_000) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL); usleep(100_000) }
            if let done = done { DispatchQueue.main.async(execute: done) }
        }
    }

    /// Settings changed (language, voice, key, blocked sites): start a fresh brain right away (also after a
    /// give-up: the user may have fixed the cause).
    func restart() {
        Log.info("brain restart (settings changed)")
        stop { [weak self] in
            guard let self = self else { return }
            self.failed = false
            self.failures = []
            self.lastStart = .distantPast
            self.start()
        }
    }

    // MARK: Requests app -> brain

    func request(_ path: String, _ values: [String: String] = [:], timeout: Double = 3,
                 done: (([String: Any]?) -> Void)? = nil) {
        guard port > 0, var c = URLComponents(string: "http://127.0.0.1:\(port)\(path)") else {
            if let done = done { DispatchQueue.main.async { done(nil) } }
            return
        }
        if !values.isEmpty {
            c.queryItems = values.map { URLQueryItem(name: $0.key, value: $0.value) }
            // "+" would mean space for Python -> encode it
            c.percentEncodedQuery = c.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        guard let url = c.url else { return }
        var r = URLRequest(url: url)
        r.timeoutInterval = timeout
        r.setValue(token, forHTTPHeaderField: "X-App-Token")
        URLSession.shared.dataTask(with: r) { data, _, error in
            if let error = error { Log.info("brain not reachable (\(path)): \(error.localizedDescription)") }
            let j = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            if let done = done { DispatchQueue.main.async { done(j) } }
        }.resume()
    }

    /// Answer to a brain request with an id.
    func result(_ id: Int, _ ok: Bool, _ text: String) {
        request("/app/result", ["id": String(id), "ok": ok ? "1" : "0", "text": text])
    }
}

let brain = Brain()

/// Splits the brain's stdout into lines. A line longer than `limit` bytes is dropped (up to its newline) instead of
/// growing the buffer without bound.
struct LineSplitter {
    var limit = 2 * 1024 * 1024
    private var buffer = Data()
    private var discarding = false
    private var dropped = 0

    mutating func feed(_ data: Data) -> [Data] {
        var lines: [Data] = []
        var rest = data[...]
        while !rest.isEmpty {
            if let nl = rest.firstIndex(of: 0x0A) {
                let piece = rest[rest.startIndex..<nl]
                if discarding {
                    dropped += piece.count
                    discarding = false
                } else if buffer.count + piece.count > limit {
                    dropped += buffer.count + piece.count
                    buffer.removeAll()
                } else {
                    buffer.append(piece)
                    lines.append(buffer)
                    buffer = Data()
                }
                rest = rest[rest.index(after: nl)...]
            } else {
                if discarding {
                    dropped += rest.count
                } else if buffer.count + rest.count > limit {
                    dropped += buffer.count + rest.count
                    buffer.removeAll()
                    discarding = true
                } else {
                    buffer.append(rest)
                }
                rest = rest[rest.endIndex...]
            }
        }
        return lines
    }

    mutating func takeDropped() -> Int { let d = dropped; dropped = 0; return d }
}
