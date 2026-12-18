// The brain (Python) is a child process of the app. brain -> app: JSON lines on its stdout. app -> brain: HTTP GET
// to 127.0.0.1:APP_PORT with the header X-App-Token. Its stderr is appended to ~/Library/Logs/<name>/brain.log.
// A crashed brain is restarted (at most every 10 s). See docs/ARCHITECTURE.md.

import AppKit
import Security

final class Brain {
    private(set) var process: Process?
    private(set) var port: Int = 0
    private(set) var token = ""
    private var lastStart = Date.distantPast
    private var stopping = false
    private var restartWork: DispatchWorkItem?
    private var lineBuffer = Data()
    private let bufferLock = NSLock()
    private var logHandle: FileHandle?
    var onMessage: (([String: Any]) -> Void)?
    var onStart: (() -> Void)?
    var running: Bool { process?.isRunning == true }

    // MARK: Paths

    static var resources: URL { Bundle.main.resourceURL ?? URL(fileURLWithPath: FileManager.default.currentDirectoryPath) }

    static var supportFolder: URL {
        let f = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(Product.name, isDirectory: true)
        try? FileManager.default.createDirectory(at: f, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return f
    }

    /// The Ear: APP_EAR (development) or next to the app executable (<name>Ear, then Ear).
    static var earPath: String {
        if let e = ProcessInfo.processInfo.environment["APP_EAR"], !e.isEmpty { return e }
        let dir = Bundle.main.executableURL?.deletingLastPathComponent() ?? URL(fileURLWithPath: ".")
        for name in ["\(Product.name)Ear", "Ear"] {
            let p = dir.appendingPathComponent(name).path
            if FileManager.default.isExecutableFile(atPath: p) { return p }
        }
        return dir.appendingPathComponent("\(Product.name)Ear").path
    }

    /// (executable, arguments, working directory) or nil if there is no brain to start.
    static func command() -> (URL, [String], URL)? {
        if let cmd = ProcessInfo.processInfo.environment["APP_BRAIN_CMD"], !cmd.isEmpty {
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

    /// Environment for the brain (docs/ARCHITECTURE.md).
    func environment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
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
        return env
    }

    // MARK: Lifecycle

    func start() {
        guard !running else { return }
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
        bufferLock.lock(); lineBuffer.removeAll(); bufferLock.unlock()
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            self?.received(d)
        }
        let log = openLog()
        err.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            log?.write(d)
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

    private func openLog() -> FileHandle? {
        if let h = logHandle { return h }
        let url = Log.folder.appendingPathComponent("brain.log")
        if !FileManager.default.fileExists(atPath: url.path) { FileManager.default.createFile(atPath: url.path, contents: nil) }
        let h = try? FileHandle(forWritingTo: url)
        _ = try? h?.seekToEnd()
        logHandle = h
        return h
    }

    private func received(_ data: Data) {
        bufferLock.lock()
        lineBuffer.append(data)
        var lines: [Data] = []
        while let nl = lineBuffer.firstIndex(of: 0x0A) {
            lines.append(lineBuffer.subdata(in: lineBuffer.startIndex..<nl))
            lineBuffer.removeSubrange(lineBuffer.startIndex...nl)
        }
        bufferLock.unlock()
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
        if !stopping { scheduleRestart() }
    }

    private func scheduleRestart() {
        restartWork?.cancel()
        let wait = max(0, 10 - Date().timeIntervalSince(lastStart))
        let work = DispatchWorkItem { [weak self] in self?.start() }
        restartWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + wait, execute: work)
        Log.info("brain restart in \(Int(wait.rounded())) s")
    }

    /// Stop (quit) – the brain also exits by itself when APP_PARENT_PID is gone.
    func stop(wait: Double = 3) {
        stopping = true
        restartWork?.cancel()
        guard let p = process, p.isRunning else { return }
        p.terminate()
        let deadline = Date().addingTimeInterval(wait)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }

    /// Settings changed (language, voice, key, blocked sites): start a fresh brain right away.
    func restart() {
        Log.info("brain restart (settings changed)")
        stop()
        lastStart = .distantPast
        start()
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
