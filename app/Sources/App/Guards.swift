// Hard safety checks shared by the hands and the text input (from the security review):
// word matching (also for languages without spaces), payment/checkout pages, blocked sites (domains vs words),
// control characters in typed text, terminals, and the Return policy.

import AppKit

// MARK: - Words on buttons/links

enum Words {
    /// "Buy now!" -> " buy now " (word-boundary comparison for languages with spaces between words)
    static func spaced(_ s: String) -> String {
        let parts = s.lowercased().split(whereSeparator: { !($0.isLetter || $0.isNumber) })
        return " " + parts.joined(separator: " ") + " "
    }

    /// Chinese, Japanese, Korean … have no spaces between words: there a plain substring comparison is used.
    static func isSpaceless(_ w: String) -> Bool {
        w.unicodeScalars.contains { u in
            let v = u.value
            return (0x3000...0x9FFF).contains(v) || (0xAC00...0xD7AF).contains(v) || (0xF900...0xFAFF).contains(v)
                || (0xFF00...0xFFEF).contains(v)
        }
    }

    /// Does the text contain the word or phrase (case-insensitive, whole words)?
    static func contains(_ text: String, _ word: String) -> Bool {
        let w = word.lowercased().trimmingCharacters(in: .whitespaces)
        guard !w.isEmpty else { return false }
        if isSpaceless(w) { return text.lowercased().contains(w) }
        let needle = spaced(w)
        return needle.count > 2 && spaced(text).contains(needle)
    }
}

// MARK: - Payment / checkout pages: never click, type or press keys there

enum PaymentPages {
    static let hosts = ["paypal.com", "paypal.me", "klarna.com", "checkout.stripe.com", "buy.stripe.com", "pay.google.com",
                        "payments.google.com", "adyen.com", "adyenpayments.com", "sofort.com", "klarna.net", "giropay.de",
                        "paydirekt.de", "pay.amazon.com", "payments.amazon.com", "checkout.shopify.com", "shop.app",
                        "braintreegateway.com", "paddle.com", "checkout.paddle.com", "secure.worldpay.com", "2checkout.com",
                        "skrill.com", "paysafecard.com", "wise.com", "revolut.com", "applepay.apple.com", "pay.apple.com",
                        "pay.ebay.com", "checkout.ebay.com", "unzer.com", "mollie.com", "payone.com", "computop.com"]
    static let path = try! NSRegularExpression(
        pattern: "(^|/)(checkout|check-out|payment|payments|pay|billing|kasse|bezahlen|zahlung|zahlungsart|cart/checkout|"
            + "order/confirm|place-order|purchase|subscribe/confirm)(/|$|\\?|\\.|-)",
        options: [.caseInsensitive])

    static func matches(_ url: String) -> Bool {
        guard !url.isEmpty, let c = URLComponents(string: url), let host = c.host?.lowercased() else { return false }
        if hosts.contains(where: { host == $0 || host.hasSuffix("." + $0) }) { return true }
        let p = c.path
        return path.firstMatch(in: p, range: NSRange(p.startIndex..., in: p)) != nil
    }

    static var refusal: String {
        tr("This is a payment/checkout page. I never click, type or press keys there.",
           "Das ist eine Bezahl-/Kassenseite. Da klicke, tippe und drücke ich nie etwas.")
    }
}

// MARK: - Blocked sites (settings + `blocklist` message from the brain)

final class Blocklist {
    enum Entry: Equatable { case domain(String), word(String) }

    private let lock = NSLock()
    private var fromSettings: [Entry] = []
    private var fromBrain: [Entry] = []

    static func flat(_ s: String) -> String { s.lowercased().filter { $0.isLetter || $0.isNumber } }

    /// Entries with a dot are domains (whole host names, subdomains included), others are words (≥ 3 letters/digits).
    /// Returns the usable entries and the rejected ones (shown as a warning in the settings).
    static func entries(_ list: [String]) -> (ok: [Entry], rejected: [String]) {
        var ok: [Entry] = [], rejected: [String] = []
        for raw in list {
            var e = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if e.isEmpty { continue }
            if let r = e.range(of: "://") { e = String(e[r.upperBound...]) }
            e = String(e.split(separator: "/", omittingEmptySubsequences: false).first ?? "")
            e = e.trimmingCharacters(in: CharacterSet(charactersIn: "."))
            let validDomain = e.contains(".") && e.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "." || $0 == "-") })
            if validDomain {
                ok.append(.domain(e))
            } else if !e.contains("."), flat(e).count >= 3 {
                ok.append(.word(flat(e)))
            } else {
                rejected.append(raw)
            }
        }
        return (ok, rejected)
    }

    func setFromSettings(_ list: [String]) { let e = Blocklist.entries(list).ok; lock.lock(); fromSettings = e; lock.unlock() }
    func setFromBrain(_ list: [String]) { let e = Blocklist.entries(list).ok; lock.lock(); fromBrain = e; lock.unlock() }

    /// Does `domain` occur in `text` as a whole host name (not inside a longer name)?
    static func containsDomain(_ text: String, _ domain: String) -> Bool {
        let t = text.lowercased()
        var from = t.startIndex
        while let r = t.range(of: domain, range: from..<t.endIndex) {
            let before = r.lowerBound > t.startIndex ? t[t.index(before: r.lowerBound)] : " "
            let after = r.upperBound < t.endIndex ? t[r.upperBound] : " "
            let edge: (Character) -> Bool = { !($0.isLetter || $0.isNumber || $0 == "-") }
            if edge(before) && edge(after) { return true }
            from = r.upperBound
        }
        return false
    }

    /// Is this page/window/app blocked? `url` = page address (may be empty), `title`/`app` = window title, app name.
    func matches(url: String, title: String, app: String, extra: [String] = []) -> Bool {
        lock.lock(); let all = fromSettings + fromBrain; lock.unlock()
        let host = URLComponents(string: url)?.host?.lowercased() ?? ""
        let flatAll = Blocklist.flat(title + " " + app + " " + url)
        for e in all + Blocklist.entries(extra).ok {
            switch e {
            case .domain(let d):
                if !host.isEmpty && (host == d || host.hasSuffix("." + d)) { return true }
                if Blocklist.containsDomain(title, d) || Blocklist.containsDomain(url, d) { return true }
            case .word(let w):
                if flatAll.contains(w) { return true }
            }
        }
        return false
    }
}

let blocklist = Blocklist()

// MARK: - Typed text: control characters never reach the keyboard

enum TypedText {
    /// Keeps \n and \t, drops every other control character: a lone \r would act as Return, U+2028/2029/0085 as
    /// line breaks, bidi overrides could disguise text.
    static func clean(_ s: String) -> String {
        var out = String.UnicodeScalarView()
        for u in s.replacingOccurrences(of: "\r\n", with: "\n").unicodeScalars {
            let v = u.value
            if v == 0x0A || v == 0x09 { out.append(u); continue }
            if v < 0x20 || v == 0x7F || v == 0x85 || v == 0x2028 || v == 0x2029 || v == 0x200E || v == 0x200F
                || (0x202A...0x202E).contains(v) || (0x2066...0x2069).contains(v) { continue }
            out.append(u)
        }
        return String(out)
    }
}

// MARK: - Terminals: Return (in any form) would run a command

enum Terminals {
    static let bundles: Set<String> = ["com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable", "dev.warp.Warp",
                                       "net.kovidgoyal.kitty", "org.alacritty", "io.alacritty", "com.mitchellh.ghostty",
                                       "com.github.wez.wezterm", "co.zeit.hyper", "org.tabby", "com.raphaelamorim.rio"]
    /// Chords that run the line in a shell (Return in disguise)
    static let runChords: Set<String> = ["ctrl+m", "ctrl+j", "ctrl+o"]

    /// A terminal app, or a terminal inside another app (VS Code, Cursor, JetBrains: the focused element is labelled
    /// "Terminal …").
    static func isTerminal(bundle: String, fieldLabel: String) -> Bool {
        bundles.contains(bundle) || fieldLabel.lowercased().contains("terminal")
    }
}

// MARK: - Return policy

enum ReturnPolicy {
    /// May Return be pressed in this focus? Without the user's consent (`allowSubmit`) only in a single-line text or
    /// search field that is not inside a sheet/dialog (search boxes, address bars). Everything else – text areas
    /// (chats, mails), buttons, dialogs with a default button – would send or confirm something.
    static func allowed(role: String, inDialog: Bool, terminal: Bool, allowSubmit: Bool) -> (ok: Bool, usedConsent: Bool) {
        if terminal { return (false, false) }
        let singleLine = ["AXTextField", "AXSearchField", "AXComboBox"].contains(role)
        if singleLine && !inDialog { return (true, false) }
        return allowSubmit ? (true, true) : (false, false)
    }

    static var refusal: String {
        tr("NOT pressed. Return would send or confirm something here – only when the user says send/submit.",
           "NICHT gedrückt. Die Eingabetaste würde hier etwas abschicken oder bestätigen – nur, wenn du abschicken/senden sagst.")
    }
    static var terminalRefusal: String {
        tr("I don't press Return (or anything that acts like it) in a terminal – that would run a command.",
           "Im Terminal drücke ich keine Eingabetaste (und nichts, was wie sie wirkt) – das würde einen Befehl ausführen.")
    }
}

/// Marker the brain reads: this action was only allowed because the user consented (the consent is then used up).
func consentMark(_ group: String) -> String { " [consent:\(group)]" }

// MARK: - Key route guard (typing never lands in another app)

/// Last line of defence for typing and key presses. The checks before every chunk ask macOS which app is in front,
/// but between that check and the moment macOS delivers the key there are a few milliseconds – measured: in 2 of 4
/// runs one 12-character chunk reached the app the user had just switched to. This tap sits where macOS has already
/// decided which app gets a key event: while the assistant types for app X, every key-down of OURS that would go to
/// another app is dropped right there, and the typing stops. The user's own keys always pass.
/// The tap runs on an own thread (an active tap makes macOS wait for it – it must never wait for a busy main thread)
/// and is switched on only while the assistant types.
final class KeyRouteGuard {
    private let lock = NSLock()
    private var tap: CFMachPort?
    private var allowed: pid_t = 0      // 0 = not typing: everything passes
    private var droppedTo: pid_t = 0    // != 0: an event of ours was dropped (it would have gone to this app)

    /// Switch on for keys meant for `pid`. Returns false if the tap is missing (no permission) – the checks before
    /// every chunk still apply then.
    @discardableResult
    func begin(_ pid: pid_t?) -> Bool {
        guard let pid = pid, pid > 0, let t = makeTap() else { return false }
        lock.lock(); allowed = pid; droppedTo = 0; lock.unlock()
        CGEvent.tapEnable(tap: t, enable: true)
        return true
    }

    func end() {
        lock.lock(); allowed = 0; let t = tap; let to = droppedTo; lock.unlock()
        if let t = t { CGEvent.tapEnable(tap: t, enable: false) }
        if to != 0 { Log.info("key route guard: dropped a key that would have gone to another app (pid \(to))") }
    }

    /// Did one of our key presses try to go to another app since `begin`?
    var dropped: Bool { lock.lock(); defer { lock.unlock() }; return droppedTo != 0 }

    fileprivate func filter(_ kind: CGEventType, _ e: CGEvent) -> Unmanaged<CGEvent>? {
        if kind == .tapDisabledByTimeout || kind == .tapDisabledByUserInput {
            lock.lock(); let on = allowed != 0; let t = tap; lock.unlock()
            if on, let t = t { CGEvent.tapEnable(tap: t, enable: true) }
            return Unmanaged.passUnretained(e)
        }
        guard kind == .keyDown, e.getIntegerValueField(.eventSourceUserData) == ownEventTag else { return Unmanaged.passUnretained(e) }
        let target = pid_t(truncatingIfNeeded: e.getIntegerValueField(.eventTargetUnixProcessID))
        lock.lock(); defer { lock.unlock() }
        guard allowed != 0, target > 0, target != allowed else { return Unmanaged.passUnretained(e) }
        droppedTo = target
        return nil   // dropped: the key never reaches the other app (key-ups pass: they type nothing)
    }

    /// Creates the tap once, on its own thread with its own run loop.
    private func makeTap() -> CFMachPort? {
        lock.lock(); if let t = tap { lock.unlock(); return t }; lock.unlock()
        let ready = DispatchSemaphore(value: 0)
        let thread = Thread { [self] in
            let mask = CGEventMask(1) << CGEventMask(CGEventType.keyDown.rawValue)
            let t = CGEvent.tapCreate(
                tap: .cgAnnotatedSessionEventTap, place: .headInsertEventTap, options: .defaultTap, eventsOfInterest: mask,
                callback: { _, kind, event, info in
                    guard let info = info else { return Unmanaged.passUnretained(event) }
                    return Unmanaged<KeyRouteGuard>.fromOpaque(info).takeUnretainedValue().filter(kind, event)
                },
                userInfo: Unmanaged.passUnretained(self).toOpaque())
            guard let t = t else { ready.signal(); return }
            CGEvent.tapEnable(tap: t, enable: false)
            CFRunLoopAddSource(CFRunLoopGetCurrent(), CFMachPortCreateRunLoopSource(nil, t, 0), .commonModes)
            lock.lock(); tap = t; lock.unlock()
            ready.signal()
            CFRunLoopRun()
        }
        thread.name = "app.keyroute"
        thread.start()
        _ = ready.wait(timeout: .now() + 1)
        lock.lock(); defer { lock.unlock() }
        if tap == nil { Log.info("key route guard: no event tap (Accessibility missing?) – chunk checks only") }
        return tap
    }
}

let keyRoute = KeyRouteGuard()
