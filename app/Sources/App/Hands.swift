// Hands: screenshot, act (click/move/drag/scroll/keys/type/wait) and the guide overlay — only on request.
//
// Coordinates are pixels in the last screenshot (w × h). With the second mouse (default, SecondMouse.swift) clicks go
// through Accessibility and never move the user's pointer; only what Accessibility cannot do uses the real mouse for a
// moment. Classic mode: real mouse clicks, the mouse jumps back afterwards. Safety: the brain sends word lists (rules.never = never click,
// rules.needs_consent = only if the user said so in their own sentence, rules.consented = what the user allowed,
// rules.blocked = blocked sites); the app reads via Accessibility what is under the click point (and under the drop
// point of a drag) and refuses BEFORE clicking, re-checks right before the click, never acts on payment/checkout
// pages, and marks a result " [consent:<group>]" when an action needed the user's consent (the brain then treats
// that consent as used up). Without the Accessibility permission nothing is clicked (nothing could be checked).

import AppKit
import Carbon.HIToolbox
import ImageIO
import ScreenCaptureKit

/// Where the last screenshot came from (global points, origin top left) and how large it was.
final class Captures {
    private let lock = NSLock()
    private var last: (area: CGRect, w: Double, h: Double)?

    func remember(_ area: CGRect, _ w: Double, _ h: Double) {
        lock.lock(); last = (area, w, h); lock.unlock()
    }

    /// Area of the last screenshot (else the main display)
    var area: CGRect {
        lock.lock(); defer { lock.unlock() }
        return last?.area ?? CGDisplayBounds(CGMainDisplayID())
    }

    /// Screenshot pixel -> screen point. nil if the spot is outside the picture.
    func point(x: Double, y: Double, w: Double, h: Double) -> CGPoint? {
        guard w > 0, h > 0, x >= -1, y >= -1, x <= w + 1, y <= h + 1 else { return nil }
        lock.lock(); let l = last; lock.unlock()
        var r = CGDisplayBounds(CGMainDisplayID())
        if let l = l, abs(l.w - w) < 2, abs(l.h - h) < 2 { r = l.area }
        let px = min(max(x, 0), w - 1), py = min(max(y, 0), h - 1)
        return CGPoint(x: r.minX + (px + 0.5) * r.width / w, y: r.minY + (py + 0.5) * r.height / h)
    }

    /// Screen point -> pixel in the last screenshot (for "where is the mouse")
    func pixel(_ p: CGPoint) -> (Int, Int)? {
        lock.lock(); let l = last; lock.unlock()
        guard let l = l, l.area.contains(p) else { return nil }
        return (Int((p.x - l.area.minX) * l.w / l.area.width), Int((p.y - l.area.minY) * l.h / l.area.height))
    }
}

let captures = Captures()

// MARK: - Screenshot (ScreenCaptureKit, only on request)

actor Camera {
    private var displays: [SCDisplay] = []
    private var ownApp: SCRunningApplication?
    private var fetched = Date.distantPast

    private func content(fresh: Bool) async throws {
        if !fresh, !displays.isEmpty, Date().timeIntervalSince(fetched) < 60 { return }
        let c = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        displays = c.displays
        let me = ProcessInfo.processInfo.processIdentifier
        ownApp = c.applications.first { $0.processID == me }
        fetched = Date()
    }

    /// ~/Library/Caches/<name>/screenshots (0700); the brain reads each file once and deletes it.
    static var folder: URL {
        let f = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(Product.name, isDirectory: true).appendingPathComponent("screenshots", isDirectory: true)
        try? FileManager.default.createDirectory(at: f, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        chmod(f.path, 0o700)
        return f
    }

    /// Unique per launch: a random number prefix + the request id (screen-<digits>.jpg – the only names the brain accepts).
    static let launchPrefix = UInt32.random(in: 100_000...999_999)
    static func fileName(id: Int) -> String { "screen-\(launchPrefix)\(String(format: "%06d", id % 1_000_000)).jpg" }

    /// At start: remove screenshots a previous run left behind.
    static func sweep() {
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: folder.path)) ?? [] where name.hasPrefix("screen-") && name.hasSuffix(".jpg") {
            try? fm.removeItem(at: folder.appendingPathComponent(name))
        }
    }

    /// Screenshot of the display under the mouse (longest edge at most `maxEdge` pixels, never upscaled).
    /// The app's own windows (glow, caption, hub, drawings) are never on it.
    func capture(id: Int, maxEdge: Int, quality: Double) async -> (Bool, String) {
        guard CGPreflightScreenCaptureAccess() else {
            _ = CGRequestScreenCaptureAccess()
            return (false, tr("I am missing the macOS permission “Screen Recording”. System Settings → Privacy & Security → "
                              + "Screen & System Audio Recording: switch on \(Product.name).",
                              "Mir fehlt die Mac-Erlaubnis „Bildschirmaufnahme“. Systemeinstellungen → Datenschutz & Sicherheit → "
                              + "Bildschirm- und Systemaudioaufnahme: \(Product.name) einschalten."))
        }
        let t0 = Date()
        for attempt in 0..<2 {
            do {
                try await content(fresh: attempt > 0)
                let mouse = CGEvent(source: nil)?.location ?? .zero
                guard let display = displays.first(where: { CGDisplayBounds($0.displayID).contains(mouse) })
                        ?? displays.first(where: { $0.displayID == CGMainDisplayID() }) ?? displays.first else {
                    continue
                }
                let area = CGDisplayBounds(display.displayID)
                let mode = CGDisplayCopyDisplayMode(display.displayID)
                let pw = Double(mode?.pixelWidth ?? Int(area.width)), ph = Double(mode?.pixelHeight ?? Int(area.height))
                let factor = min(1.0, Double(maxEdge) / max(pw, ph))
                let w = max(64, Int((pw * factor).rounded())), h = max(64, Int((ph * factor).rounded()))
                let filter = SCContentFilter(display: display, excludingApplications: ownApp.map { [$0] } ?? [],
                                             exceptingWindows: [])
                let config = SCStreamConfiguration()
                config.width = w
                config.height = h
                config.showsCursor = false
                let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
                let file = Camera.folder.appendingPathComponent(Camera.fileName(id: id))
                guard let dest = CGImageDestinationCreateWithURL(file as CFURL, "public.jpeg" as CFString, 1, nil) else {
                    return (false, tr("The screenshot could not be saved.", "Das Bildschirmfoto ließ sich nicht speichern."))
                }
                CGImageDestinationAddImage(dest, image, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
                guard CGImageDestinationFinalize(dest) else {
                    return (false, tr("The screenshot could not be saved.", "Das Bildschirmfoto ließ sich nicht speichern."))
                }
                chmod(file.path, 0o600)
                // nobody picked it up (the request timed out)? -> gone after 30 s
                DispatchQueue.global().asyncAfter(deadline: .now() + 30) { try? FileManager.default.removeItem(at: file) }
                captures.remember(area, Double(image.width), Double(image.height))
                var info: [String: Any] = ["path": file.path, "w": image.width, "h": image.height,
                                           "ms": Int(Date().timeIntervalSince(t0) * 1000)]
                let front = await MainActor.run { () -> (String, pid_t) in
                    let a = NSWorkspace.shared.frontmostApplication
                    return (a?.localizedName ?? "", a?.processIdentifier ?? 0)
                }
                info["app"] = front.0
                if front.1 > 0 {
                    // Chromium/Electron: switch the accessibility tree on now, so the first click already sees which
                    // button is there (safety check "buy/send")
                    let pid = front.1
                    textInput.queue.async { textInput.enableTree(AXUIElementCreateApplication(pid), pid: pid) }
                    let app = AXUIElementCreateApplication(pid)
                    AXUIElementSetMessagingTimeout(app, 0.3)
                    if let win = textInput.attr(app, kAXFocusedWindowAttribute), CFGetTypeID(win) == AXUIElementGetTypeID() {
                        info["window"] = textInput.attr(win as! AXUIElement, kAXTitleAttribute) as? String ?? ""
                    }
                }
                if let (mx, my) = captures.pixel(mouse) { info["mouse"] = [mx, my] }
                let data = (try? JSONSerialization.data(withJSONObject: info)) ?? Data()
                return (true, String(data: data, encoding: .utf8) ?? "{}")
            } catch {
                if attempt == 1 { return (false, tr("Screenshot failed: ", "Bildschirmfoto ging nicht: ") + error.localizedDescription) }
            }
        }
        return (false, tr("I can't find a display.", "Ich finde keinen Bildschirm."))
    }
}

let camera = Camera()

// MARK: - Acting

final class Hands {
    private let lock = NSLock()
    private var _active = false
    private var _byUser = false
    var active: Bool { lock.lock(); defer { lock.unlock() }; return _active }

    /// Event tap: the user typed (classic mode: also clicked) while the assistant acts -> stop at once.
    func interruptedByUser() {
        lock.lock(); let was = _active; if was { _byUser = true }; lock.unlock()
        if was { textInput.cancel() }
    }

    private func setActive(_ a: Bool) {
        lock.lock(); _active = a; if a { _byUser = false }; lock.unlock()
    }
    private var byUser: Bool { lock.lock(); defer { lock.unlock() }; return _byUser }
    var cancelReason: String {
        byUser ? tr("cancelled – the user clicked or typed.", "abgebrochen – du hast selbst geklickt oder getippt.")
               : tr("cancelled (the assistant was stopped).", "abgebrochen (wurde gestoppt).")
    }

    func act(id: Int, steps: [[String: Any]], w: Double, h: Double, rules: [String: Any]) {
        let gen = textInput.currentGeneration
        drawing.remove(fast: true)
        let go = {
            textInput.queue.async {
                let (ok, text) = self.run(steps: steps, w: w, h: h, rules: rules, gen: gen)
                Log.info("act \(steps.count) step(s) -> \(ok ? "ok" : "NO") · \(text.replacingOccurrences(of: "\n", with: " | "))")
                brain.result(id, ok, text)
            }
        }
        hub.closeThen(go)   // the hub would cover the target and keep the focus
    }

    private func run(steps: [[String: Any]], w: Double, h: Double, rules: [String: Any], gen: Int) -> (Bool, String) {
        setActive(true)
        defer { setActive(false) }
        textInput.targetPid = nil
        let mouseBefore = CGEvent(source: nil)?.location
        var lines: [String] = []
        var ok = true
        var mouseBack = true
        for (i, s) in steps.enumerated() {
            if gen != textInput.currentGeneration {
                lines.append(tr("Rest ", "Rest ") + cancelReason)
                ok = false
                break
            }
            let (good, text) = step(s, w: w, h: h, rules: rules, gen: gen)
            lines.append(text)
            mouseBack = (s["op"] as? String) != "move"
            if !good {
                ok = false
                let rest = steps.count - i - 1
                if rest > 0 { lines.append(tr("I did not run the \(rest) step(s) after it.", "Die \(rest) Schritt(e) danach habe ich nicht ausgeführt.")) }
                break
            }
        }
        // classic mode only: with the second mouse the user may be moving their own mouse right now – never yank it
        if mouseBack, !secondMouse.enabled, let m = mouseBefore {
            usleep(60_000)
            CGWarpMouseCursorPosition(m)               // mouse back where the user had it
            CGAssociateMouseAndMouseCursorPosition(1)
        }
        secondMouse.hideLater()
        return (ok, lines.joined(separator: "\n"))
    }

    static func number(_ v: Any?) -> Double? {
        if let d = v as? Double { return d }
        if let i = v as? Int { return Double(i) }
        if let n = v as? NSNumber { return n.doubleValue }
        if let s = v as? String { return Double(s) }
        return nil
    }

    // --- What is at the spot? (safety + feedback) ---
    struct Target {
        var app = "", role = "", name = "", address = "", window = ""
        var words = ""            // all names, for the word check
        var isField = false
        var resolved = false      // Accessibility told us what is there
        var short: String {
            let shown = name.count > 50 ? String(name.prefix(50)) + "…" : name
            let n = name.isEmpty ? role : role + tr(" “\(shown)”", " „\(shown)“")
            let a = tr("“\(app)”", "„\(app)“")
            return n.isEmpty ? "in \(a)" : "\(n) in \(a)"
        }
    }

    func target(at p: CGPoint) -> Target {
        var t = Target()
        guard AXIsProcessTrusted() else { return t }
        let pid = textInput.windowOwner(at: p) ?? NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
        guard pid > 0 else { return t }
        t.app = NSRunningApplication(processIdentifier: pid)?.localizedName ?? ""
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.5)
        if let w = textInput.attr(app, kAXFocusedWindowAttribute), CFGetTypeID(w) == AXUIElementGetTypeID() {
            t.window = textInput.attr(w as! AXUIElement, kAXTitleAttribute) as? String ?? ""
        }
        var raw: AXUIElement?
        var hit = AXUIElementCopyElementAtPosition(app, Float(p.x), Float(p.y), &raw) == .success
        if hit, let e = raw, TextInput.unclearRoles.contains(textInput.attr(e, kAXRoleAttribute) as? String ?? "AXUnknown") {
            // Chromium/Electron show details (button names!) only after enabling the tree – and build it for a moment
            if textInput.enableTree(app, pid: pid) || textInput.treeIsFresh(pid) {
                for _ in 0..<16 {
                    hit = AXUIElementCopyElementAtPosition(app, Float(p.x), Float(p.y), &raw) == .success
                    if hit, let e2 = raw,
                       !TextInput.unclearRoles.contains(textInput.attr(e2, kAXRoleAttribute) as? String ?? "AXUnknown") { break }
                    usleep(150_000)
                }
            }
        }
        guard hit, let start = raw else { return t }
        t.resolved = !(textInput.attr(start, kAXRoleAttribute) as? String ?? "").isEmpty
        t.address = textInput.webAddress(start)
        t.isField = textInput.textField(from: start) != nil
        var names: [String] = []
        var e: AXUIElement? = start
        for level in 0..<5 {
            guard let x = e else { break }
            let role = textInput.attr(x, kAXRoleAttribute) as? String ?? ""
            if level == 0 { t.role = textInput.attr(x, kAXRoleDescriptionAttribute) as? String ?? role }
            if TextInput.boundaries.contains(role) { break }
            for a in [kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute, "AXIdentifier"] {
                if let s = textInput.attr(x, a) as? String, !s.isEmpty, s.count < 200 { names.append(s) }
            }
            if ["AXButton", "AXLink", "AXMenuItem", "AXStaticText", "AXMenuButton", "AXPopUpButton"].contains(role),
               let s = textInput.attr(x, kAXValueAttribute) as? String, !s.isEmpty, s.count < 200 { names.append(s) }
            if t.name.isEmpty, let first = names.first { t.name = first }
            e = textInput.parent(x)
        }
        t.words = names.joined(separator: " ")
        return t
    }

    static func list(_ rules: [String: Any], _ name: String) -> [String] { (rules[name] as? [String]) ?? [] }

    /// Why this target is off limits (refusal) – or which consent group it needs that the user gave (consent).
    func check(_ t: Target, _ rules: [String: Any]) -> (refusal: String?, consent: String?) {
        if blocklist.matches(url: t.address, title: t.window, app: t.app, extra: Hands.list(rules, "blocked")) {
            return (tr("This site is blocked for me.", "Diese Seite ist für mich gesperrt."), nil)
        }
        if PaymentPages.matches(t.address) { return (PaymentPages.refusal, nil) }
        for word in Hands.list(rules, "never") where Words.contains(t.words, word) {
            return (tr("That is a buy/pay button (“\(word)”). I never press those.",
                       "Das ist ein Kaufen-/Bezahlen-Knopf („\(word)“). Den drücke ich nie."), nil)
        }
        for word in Hands.list(rules, "needs_consent") where Words.contains(t.words, word) {
            return (tr("That would be “\(word)”. I only do that when the user explicitly says so in their own sentence.",
                       "Das wäre „\(word)“. Das mache ich nur, wenn du es ausdrücklich in deinem Satz sagst."), nil)
        }
        let consented = rules["consented"] as? [String: [String]] ?? [:]
        for group in consented.keys.sorted() {
            if consented[group, default: []].contains(where: { Words.contains(t.words, $0) }) { return (nil, group) }
        }
        return (nil, nil)
    }

    /// Target built from an element (focused button, a dialog's default button) – for the Return/Space checks.
    func target(of element: AXUIElement, focus f: TextInput.Focus) -> Target {
        var t = Target()
        t.app = f.app; t.window = f.title; t.address = f.address
        t.role = textInput.attr(element, kAXRoleDescriptionAttribute) as? String ?? ""
        t.resolved = true
        var names = [textInput.names(of: element)]
        if let v = textInput.attr(element, kAXValueAttribute) as? String, v.count < 200 { names.append(v) }
        t.words = names.joined(separator: " ")
        t.name = t.words
        return t
    }

    // --- Mouse ---
    func post(_ kind: CGEventType, _ p: CGPoint, _ button: CGMouseButton = .left, clicks: Int64 = 1) {
        let e = CGEvent(mouseEventSource: ownEventSource, mouseType: kind, mouseCursorPosition: p, mouseButton: button)
        e?.setIntegerValueField(.mouseEventClickState, value: clicks)
        e?.post(tap: .cghidEventTap)
    }

    func click(_ p: CGPoint, button: String, count: Int) {
        let (b, down, up): (CGMouseButton, CGEventType, CGEventType) =
            button == "right" ? (.right, .rightMouseDown, .rightMouseUp)
            : button == "middle" ? (.center, .otherMouseDown, .otherMouseUp)
            : (.left, .leftMouseDown, .leftMouseUp)
        post(.mouseMoved, p)
        usleep(20_000)
        let n = max(1, min(count, 3))
        for i in 1...n {
            post(down, p, b, clicks: Int64(i)); usleep(25_000)
            post(up, p, b, clicks: Int64(i)); usleep(i < n ? 60_000 : 30_000)
        }
    }

    /// Where to scroll without x/y: the mouse if it is in the picture, otherwise the centre of the front window.
    func scrollSpot() -> CGPoint {
        let r = captures.area
        if let m = CGEvent(source: nil)?.location, r.contains(m) { return m }
        if let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier,
           let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] {
            for w in list where (w[kCGWindowOwnerPID as String] as? pid_t) == pid && (w[kCGWindowLayer as String] as? Int) == 0 {
                if let b = w[kCGWindowBounds as String] as? [String: Any],
                   let f = CGRect(dictionaryRepresentation: b as CFDictionary), f.width > 50 {
                    return CGPoint(x: f.midX, y: f.midY)
                }
            }
        }
        return CGPoint(x: r.midX, y: r.midY)
    }

    // --- One step ---
    func step(_ s: [String: Any], w: Double, h: Double, rules: [String: Any], gen: Int) -> (Bool, String) {
        let op = s["op"] as? String ?? ""
        let line = s["line"] as? String ?? op
        func spot(_ xs: String = "x", _ ys: String = "y") -> CGPoint? {
            guard let x = Hands.number(s[xs]), let y = Hands.number(s[ys]) else { return nil }
            return captures.point(x: x, y: y, w: w, h: h)
        }
        let notInPicture = tr("The spot is not in the picture (\(Int(w))×\(Int(h))).", "Die Stelle liegt nicht im Bild (\(Int(w))×\(Int(h))).")
        switch op {
        case "click", "drag":
            guard let p = spot() else { return (false, "\(line): \(notInPicture)") }
            guard AXIsProcessTrusted() else { return (false, "\(line): " + TextInput.noAccessibility()) }
            let t = target(at: p)
            let first = check(t, rules)
            if let reason = first.refusal { return (false, "\(line): " + tr("NOT done. ", "NICHT ausgeführt. ") + reason) }
            var consent = first.consent
            if !t.resolved { Log.info("\(op) at \(Int(p.x)),\(Int(p.y)): element unresolved (canvas/game?) – allowed") }
            // second mouse: a step that needed the real mouse puts it back at once (where the user had it just now)
            let realBefore = CGEvent(source: nil)?.location
            func realMouseBack() {
                guard secondMouse.enabled, let m = realBefore else { return }
                usleep(40_000)
                CGWarpMouseCursorPosition(m)
                CGAssociateMouseAndMouseCursorPosition(1)
            }
            if op == "drag" {
                guard let p2 = spot("x2", "y2") else { return (false, "\(line): " + tr("The end point is not in the picture.", "Das Ziel liegt nicht im Bild.")) }
                // the drop target counts too (dragging onto “Trash”, “Delete”, a pay button …)
                let drop = check(target(at: p2), rules)
                if let reason = drop.refusal { return (false, "\(line): " + tr("NOT done (drop target). ", "NICHT ausgeführt (Ziel). ") + reason) }
                consent = consent ?? drop.consent
                secondMouse.glide(to: p)
                post(.mouseMoved, p); usleep(20_000)
                post(.leftMouseDown, p); usleep(60_000)
                for i in 1...8 {
                    let k = Double(i) / 8
                    post(.leftMouseDragged, CGPoint(x: p.x + (p2.x - p.x) * k, y: p.y + (p2.y - p.y) * k)); usleep(14_000)
                }
                post(.leftMouseUp, p2); usleep(80_000)
                realMouseBack()
                secondMouse.glide(to: p2)
                return (true, "\(line): ok, " + tr("dragged from ", "gezogen von ") + t.short
                        + (secondMouse.enabled ? Hands.realMouseNote : "") + (consent.map(consentMark) ?? ""))
            }
            // re-check right before the click: the page may have changed since the look-up
            if secondMouse.enabled { secondMouse.glide(to: p) } else { post(.mouseMoved, p); usleep(20_000) }
            if t.resolved {
                let again = check(target(at: p), rules)
                if let reason = again.refusal { return (false, "\(line): " + tr("NOT done. ", "NICHT ausgeführt. ") + reason) }
                consent = consent ?? again.consent
            }
            let count = Int(Hands.number(s["count"]) ?? 1)
            let button = s["button"] as? String ?? "left"
            textInput.targetPid = textInput.windowOwner(at: p)   // later type/key steps go only into this app
            if secondMouse.enabled {
                secondMouse.clickRing(double: count > 1)
                if let how = clickWithoutMouse(p, button: button, count: count) {
                    usleep(150_000)
                    return (true, "\(line): ok, \(t.short) – \(how)" + (consent.map(consentMark) ?? ""))
                }
            }
            click(p, button: button, count: count)
            usleep(120_000)
            realMouseBack()
            return (true, "\(line): ok, \(t.short)" + (secondMouse.enabled ? Hands.realMouseNote : "") + (consent.map(consentMark) ?? ""))
        case "move":
            guard let p = spot() else { return (false, "\(line): \(notInPicture)") }
            secondMouse.glide(to: p)
            post(.mouseMoved, p); usleep(150_000)      // hovering needs the real pointer
            return (true, "\(line): ok" + (secondMouse.enabled ? tr(" (hovering needs your real mouse)", " (Darüberfahren geht nur mit deiner echten Maus)") : ""))
        case "scroll":
            let p = spot() ?? scrollSpot()
            let dy = Hands.number(s["dy"]) ?? 0, dx = Hands.number(s["dx"]) ?? 0
            func lines(_ d: Double) -> Int32 {   // 40 screenshot pixels = one line
                guard abs(d) >= 1 else { return 0 }
                return Int32(max(1, min(100, (abs(d) / 40).rounded())) * (d > 0 ? 1 : -1))
            }
            let ly = lines(dy), lx = lines(dx)
            guard ly != 0 || lx != 0 else { return (true, "\(line): " + tr("nothing to scroll", "nichts zu scrollen")) }
            if secondMouse.enabled {
                secondMouse.glide(to: p)
                scrollWithoutMouse(p, lines: ly, columns: lx)
                usleep(150_000)
                return (true, "\(line): ok")
            }
            post(.mouseMoved, p); usleep(30_000)
            let e = CGEvent(scrollWheelEvent2Source: ownEventSource, units: .line, wheelCount: 2, wheel1: -ly, wheel2: -lx, wheel3: 0)
            e?.location = p
            e?.post(tap: .cghidEventTap)
            usleep(150_000)
            return (true, "\(line): ok")
        case "key":
            return key(s["keys"] as? String ?? "", line: line, rules: rules, gen: gen)
        case "type":
            if secondMouse.enabled, let f = textInput.focus(), let e = f.field.element, let r = frame(of: e) {
                secondMouse.glide(to: CGPoint(x: r.minX + min(24, r.width / 2), y: r.midY))   // pointer to the field
            }
            if let f = textInput.focus(), blocklist.matches(url: f.address, title: f.title, app: f.app, extra: Hands.list(rules, "blocked")) {
                return (false, "\(line): " + tr("NOT typed. This site is blocked for me.", "NICHT getippt. Diese Seite ist für mich gesperrt."))
            }
            let (ok, info) = textInput.typeNow(text: s["text"] as? String ?? "", enter: false, gen: gen)
            return (ok, "\(line): " + (ok || gen == textInput.currentGeneration ? info : cancelReason))
        case "wait":
            let ms = min(10_000, max(0, Hands.number(s["ms"]) ?? 500))
            var rest = ms
            while rest > 0 {
                if gen != textInput.currentGeneration { return (false, "\(line): \(cancelReason)") }
                usleep(UInt32(min(rest, 100) * 1000)); rest -= 100
            }
            return (true, "\(line): ok")
        default:
            return (false, "\(line): " + tr("Unknown step.", "Unbekannter Schritt."))
        }
    }

    /// App shortcut (the brain already checked the sequence: nothing that locks/logs out etc.).
    func key(_ sequence: String, line: String, rules: [String: Any], gen: Int) -> (Bool, String) {
        let (steps, error) = TextInput.parse(sequence, allowed: nil)
        if let e = error { return (false, "\(line): \(e)") }
        if IsSecureEventInputEnabled() {
            return (false, "\(line): " + tr("A password field is active. I don't press anything.", "Gerade ist ein Passwortfeld aktiv. Da drücke ich nichts."))
        }
        guard AXIsProcessTrusted(), let f = textInput.focus() else { return (false, "\(line): " + TextInput.noAccessibility()) }
        var consent: String? = nil
        if f.secure { return (false, "\(line): " + tr("That is a password field. I don't press anything there.", "Das ist ein Passwortfeld. Da drücke ich nichts.")) }
        if blocklist.matches(url: f.address, title: f.title, app: f.app, extra: Hands.list(rules, "blocked")) {
            return (false, "\(line): " + tr("NOT pressed. This site is blocked for me.", "NICHT gedrückt. Diese Seite ist für mich gesperrt."))
        }
        if f.payment { return (false, "\(line): " + PaymentPages.refusal) }
        let returnKey = steps.contains { TextInput.isReturn($0.0, $0.1, terminal: f.terminal) }
        if f.terminal && (returnKey || steps.contains { Terminals.runChords.contains($0.3) }) {
            return (false, "\(line): " + ReturnPolicy.terminalRefusal)
        }
        if returnKey {
            let rule = ReturnPolicy.allowed(role: f.field.role, inDialog: f.inDialog, terminal: f.terminal,
                                            allowSubmit: (rules["allow_submit"] as? Bool) == true)
            if !rule.ok { return (false, "\(line): " + ReturnPolicy.refusal) }
            if rule.usedConsent { consent = "submit" }
        }
        // Return/Space on a focused button presses it; Return in a window presses its default button -> same word
        // checks as a click (never buy/pay, send/delete only with consent)
        let pressesButton = steps.contains { Int($0.0) == kVK_Return || Int($0.0) == kVK_ANSI_KeypadEnter || Int($0.0) == kVK_Space }
        let buttonRoles: Set<String> = ["AXButton", "AXLink", "AXMenuItem", "AXCheckBox", "AXRadioButton", "AXPopUpButton",
                                        "AXMenuButton", "AXDisclosureTriangle"]
        if pressesButton, let e = f.field.element, buttonRoles.contains(f.field.role) {
            let c = check(target(of: e, focus: f), rules)
            if let reason = c.refusal { return (false, "\(line): " + tr("NOT pressed. ", "NICHT gedrückt. ") + reason) }
            consent = consent ?? c.consent
        }
        if returnKey, let def = textInput.defaultButton() {
            let c = check(target(of: def, focus: f), rules)
            if let reason = c.refusal { return (false, "\(line): " + tr("NOT pressed (default button). ", "NICHT gedrückt (Standardknopf). ") + reason) }
            consent = consent ?? c.consent
        }
        let targetApp = textInput.targetPid ?? TextInput.frontPid()
        if TextInput.frontPid() != targetApp { return (false, "\(line): " + TextInput.otherAppInFront) }
        keyRoute.begin(targetApp)
        defer { keyRoute.end() }
        for (code, flags, times, _) in steps {
            for _ in 0..<times {
                if IsSecureEventInputEnabled() { return (false, "\(line): " + tr("A password field opened – cancelled.", "Ein Passwortfeld ging auf – abgebrochen.")) }
                if gen != textInput.currentGeneration { return (false, "\(line): \(cancelReason)") }
                if keyRoute.dropped || TextInput.frontPid() != targetApp {
                    return (false, "\(line): " + TextInput.otherAppInFront)
                }
                for down in [true, false] {
                    let e = CGEvent(keyboardEventSource: ownEventSource, virtualKey: code, keyDown: down)
                    e?.flags = flags
                    e?.post(tap: .cghidEventTap)
                }
                usleep(8000)
            }
            usleep(30_000)
        }
        usleep(120_000)
        if keyRoute.dropped { return (false, "\(line): " + TextInput.otherAppInFront) }
        return (true, "\(line): ok" + tr(" (in “\(f.app)”)", " (in „\(f.app)“)") + (consent.map(consentMark) ?? ""))
    }
}

let hands = Hands()

// MARK: - Guide overlay (point, circle, arrow, box) — only draws, never clicks

final class Drawing {
    var window: NSPanel?
    var end: DispatchWorkItem?
    var monitors: [Any] = []
    static let orange = cgColor(0xFF8A1F)

    /// Main thread. Draws the shapes over the display of the last screenshot (old ones disappear first).
    func show(_ shapes: [[String: Any]], w: Double, h: Double) -> (Bool, String) {
        remove(fast: true)
        let area = captures.area
        guard let screen = NSScreen.screens.first(where: {
            CGDisplayBounds(($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? 0) == area
        }) ?? NSScreen.main else { return (false, tr("I can't find the display.", "Ich finde den Bildschirm nicht.")) }
        let p = NSPanel(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.setFrame(screen.frame, display: false)
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.ignoresMouseEvents = true
        p.level = NSWindow.Level(rawValue: NSWindow.Level.screenSaver.rawValue - 1)
        p.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        p.sharingType = Args.share ? .readOnly : .none
        p.isReleasedWhenClosed = false
        let view = NSView(frame: NSRect(origin: .zero, size: screen.frame.size))
        view.wantsLayer = true
        let base = CALayer()
        base.frame = CGRect(origin: .zero, size: screen.frame.size)
        view.layer = base
        p.contentView = view
        // AppKit manages the root layer of a layer-hosting view (flipping it has no effect) -> own sublayer,
        // y downwards like in the screenshot
        let root = CALayer()
        root.frame = base.bounds
        root.isGeometryFlipped = true
        base.addSublayer(root)
        let scale = screen.backingScaleFactor

        func local(_ x: Double, _ y: Double) -> CGPoint? {
            guard let g = captures.point(x: x, y: y, w: w, h: h) else { return nil }
            return CGPoint(x: g.x - area.minX, y: g.y - area.minY)
        }
        func stroke(_ path: CGPath, fill: Bool = false) {
            let l = CAShapeLayer()
            l.path = path
            l.strokeColor = Drawing.orange
            l.fillColor = fill ? cgColor(0xFF8A1F, 0.10) : nil
            l.lineWidth = 4
            l.lineCap = .round
            l.lineJoin = .round
            l.shadowColor = Drawing.orange
            l.shadowRadius = 8
            l.shadowOpacity = 0.9
            l.shadowOffset = .zero
            root.addSublayer(l)
        }
        func label(_ text: String, at q: CGPoint) {
            let font = NSFont.systemFont(ofSize: 15, weight: .semibold)
            let size = (text as NSString).size(withAttributes: [.font: font])
            let width = min(size.width, 360), height = ceil(size.height) * (size.width > 360 ? 2 : 1)
            let box = CGSize(width: width + 24, height: height + 14)
            // below right of the point, but always fully on the screen
            var o = CGPoint(x: q.x + 18, y: q.y + 16)
            if o.x + box.width > screen.frame.width - 8 { o.x = q.x - 18 - box.width }
            if o.y + box.height > screen.frame.height - 8 { o.y = q.y - 16 - box.height }
            o.x = max(8, o.x); o.y = max(8, o.y)
            let bubble = CALayer()
            bubble.frame = CGRect(origin: o, size: box)
            bubble.backgroundColor = cgColor(0x1C1C1E, 0.94)
            bubble.cornerRadius = 11
            bubble.borderWidth = 1.5
            bubble.borderColor = Drawing.orange
            bubble.zPosition = 100                 // labels always above circles/arrows
            let t = CATextLayer()
            t.string = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: NSColor.white])
            t.isWrapped = true
            t.contentsScale = scale
            t.frame = CGRect(x: 12, y: 7, width: width, height: height)
            bubble.addSublayer(t)
            root.addSublayer(bubble)
        }

        var drawn: [String] = []
        for s in shapes {
            let n = Hands.number
            switch s["shape"] as? String ?? "" {
            case "circle":
                guard let x = n(s["x"]), let y = n(s["y"]), let m = local(x, y) else { continue }
                let r = max(10, (n(s["r"]) ?? 40) * area.width / w)
                stroke(CGPath(ellipseIn: CGRect(x: m.x - r, y: m.y - r, width: 2 * r, height: 2 * r), transform: nil))
                drawn.append(tr("circle", "Kreis"))
            case "box":
                guard let x = n(s["x"]), let y = n(s["y"]), let bw = n(s["w"]), let bh = n(s["h"]),
                      let a = local(x, y), let c = local(x + bw, y + bh) else { continue }
                stroke(CGPath(roundedRect: CGRect(x: a.x, y: a.y, width: c.x - a.x, height: c.y - a.y).insetBy(dx: -4, dy: -4),
                              cornerWidth: 10, cornerHeight: 10, transform: nil), fill: true)
                drawn.append(tr("box", "Rahmen"))
            case "arrow":
                guard let x = n(s["x"]), let y = n(s["y"]), let x2 = n(s["x2"]), let y2 = n(s["y2"]),
                      let a = local(x, y), let c = local(x2, y2) else { continue }
                let angle = atan2(c.y - a.y, c.x - a.x)
                let path = CGMutablePath()
                path.move(to: a); path.addLine(to: c)
                for d in [-0.5, 0.5] {
                    path.move(to: c)
                    path.addLine(to: CGPoint(x: c.x - 20 * cos(angle + d), y: c.y - 20 * sin(angle + d)))
                }
                stroke(path)
                drawn.append(tr("arrow", "Pfeil"))
            case "point":
                guard let x = n(s["x"]), let y = n(s["y"]), let m = local(x, y) else { continue }
                let core = CAShapeLayer()
                core.path = CGPath(ellipseIn: CGRect(x: m.x - 9, y: m.y - 9, width: 18, height: 18), transform: nil)
                core.fillColor = Drawing.orange
                core.shadowColor = Drawing.orange; core.shadowRadius = 10; core.shadowOpacity = 1; core.shadowOffset = .zero
                root.addSublayer(core)
                let ring = CAShapeLayer()
                ring.frame = CGRect(x: m.x - 22, y: m.y - 22, width: 44, height: 44)
                ring.path = CGPath(ellipseIn: CGRect(x: 0, y: 0, width: 44, height: 44), transform: nil)
                ring.strokeColor = Drawing.orange; ring.fillColor = nil; ring.lineWidth = 3
                let grow = CABasicAnimation(keyPath: "transform.scale"); grow.fromValue = 0.5; grow.toValue = 1.5
                let fade = CABasicAnimation(keyPath: "opacity"); fade.fromValue = 1; fade.toValue = 0
                let pulse = CAAnimationGroup(); pulse.animations = [grow, fade]; pulse.duration = 1.1; pulse.repeatCount = 4
                ring.opacity = 0
                ring.add(pulse, forKey: "pulse")
                root.addSublayer(ring)
                if let t = s["label"] as? String, !t.isEmpty { label(t, at: m) }
                drawn.append(tr("point", "Punkt"))
            default:
                continue
            }
        }
        guard !drawn.isEmpty else {
            return (false, tr("Nothing drawn – the spots were not in the picture.", "Nichts gezeichnet – die Stellen lagen nicht im Bild."))
        }
        p.alphaValue = 0
        p.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { c in c.duration = 0.15; p.animator().alphaValue = 1 }
        window = p
        // gone after 15 s, on Esc, or as soon as the user clicks anywhere (usually exactly where the arrow points)
        let e = DispatchWorkItem { [weak self] in self?.remove(fast: false) }
        end = e
        DispatchQueue.main.asyncAfter(deadline: .now() + 15, execute: e)
        if let m = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown], handler: { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self?.remove(fast: false) }
        }) { monitors.append(m) }
        if let m = NSEvent.addGlobalMonitorForEvents(matching: .keyDown, handler: { [weak self] ev in
            if ev.keyCode == UInt16(kVK_Escape) { self?.remove(fast: false) }
        }) { monitors.append(m) }
        return (true, tr("Drawn: ", "Gezeichnet: ") + drawn.joined(separator: ", ")
                + tr(". Disappears after 15 s or as soon as the user clicks.", ". Verschwindet nach 15 s oder sobald du klickst."))
    }

    /// Remove the drawings (any thread).
    func remove(fast: Bool) {
        if !Thread.isMainThread { DispatchQueue.main.async { self.remove(fast: fast) }; return }
        end?.cancel(); end = nil
        monitors.forEach { NSEvent.removeMonitor($0) }
        monitors = []
        guard let p = window else { return }
        window = nil
        if fast {
            p.orderOut(nil)
        } else {
            NSAnimationContext.runAnimationGroup({ c in c.duration = 0.4; p.animator().alphaValue = 0 },
                                                 completionHandler: { p.orderOut(nil) })
        }
    }
}

let drawing = Drawing()
