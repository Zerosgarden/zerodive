// Typing and keys inside text fields, field detection via Accessibility, blocked sites.
//
// Text is sent as keyboard events into the field that has the cursor (works in Chromium/Electron too).
// Safety: never while Secure Input is on (macOS sets it in EVERY password field, also in browsers), never into a
// field with the secure-text subrole, never on a blocked site or a payment page, control characters are stripped,
// Return only where it cannot send/confirm (or with the user's consent), never Return – in any form – or line breaks
// in a terminal. Needs Accessibility.

import AppKit
import Carbon.HIToolbox

// MARK: - Text input

final class TextInput {
    let queue = DispatchQueue(label: "app.textinput")
    /// "stop everything" increments the generation -> waiting and running typing/acting is cancelled
    private let lock = NSLock()
    private var generation = 0
    var currentGeneration: Int { lock.lock(); defer { lock.unlock() }; return generation }

    func cancel() { lock.lock(); generation += 1; lock.unlock() }

    /// The app whose field/window the assistant last clicked or focused (only touched on `queue`). Typing and keys go
    /// ONLY there: if the user brings another app to the front in between, we stop instead of typing into their app
    /// (measured: without this, text clicked into one app landed in the app the user switched to).
    var targetPid: pid_t?

    /// A spot in the screenshot (pixels) + the screenshot's size
    struct Spot { let x: Double; let y: Double; let w: Double; let h: Double }

    static func spot(_ any: Any?) -> Spot? {
        guard let k = any as? [Any], k.count == 4 else { return nil }
        let n = k.compactMap { Hands.number($0) }
        return n.count == 4 ? Spot(x: n[0], y: n[1], w: n[2], h: n[3]) : nil
    }

    func type(id: Int, text: String, enter: Bool, click: Spot?, allowSubmit: Bool = false) {
        let gen = currentGeneration
        let go = {
            self.queue.async {
                var (ok, info) = (true, "")
                if gen != self.currentGeneration { (ok, info) = (false, tr("Cancelled.", "Abgebrochen.")) }
                self.targetPid = nil
                if ok, let k = click { (ok, info) = self.clickIntoField(k) }
                if ok { (ok, info) = self.typeNow(text: text, enter: enter, gen: gen, allowSubmit: allowSubmit) }
                Log.info("type_text \(text.count) chars -> \(ok ? "ok" : "NO") · \(info)")
                brain.result(id, ok, info)
            }
        }
        hub.closeThen(go)   // the hub would otherwise keep the keyboard focus
    }

    func keys(id: Int, sequence: String, click: Spot?, allowSubmit: Bool = false) {
        let gen = currentGeneration
        let go = {
            self.queue.async {
                var (ok, info) = (true, "")
                if gen != self.currentGeneration { (ok, info) = (false, tr("Cancelled.", "Abgebrochen.")) }
                self.targetPid = nil
                if ok, let k = click { (ok, info) = self.clickIntoField(k) }
                if ok { (ok, info) = self.pressInField(sequence: sequence, gen: gen, allowSubmit: allowSubmit) }
                Log.info("keys \(sequence.prefix(40)) -> \(ok ? "ok" : "NO") · \(info)")
                brain.result(id, ok, info)
            }
        }
        hub.closeThen(go)
    }

    // MARK: Accessibility helpers

    func attr(_ e: AXUIElement, _ name: String) -> CFTypeRef? {
        var v: CFTypeRef?
        return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
    }

    func parent(_ e: AXUIElement) -> AXUIElement? {
        guard let p = attr(e, kAXParentAttribute), CFGetTypeID(p) == AXUIElementGetTypeID() else { return nil }
        return (p as! AXUIElement)
    }

    /// Address of the web page around the element (browsers report it on the AXWebArea) — empty if none.
    func webAddress(_ element: AXUIElement) -> String {
        var e: AXUIElement? = element
        for _ in 0..<40 {
            guard let x = e else { break }
            if (attr(x, kAXRoleAttribute) as? String) == "AXWebArea", let url = attr(x, kAXURLAttribute) {
                if let u = url as? URL { return u.absoluteString }
                if let u = url as? String { return u }
            }
            e = parent(x)
        }
        return ""
    }

    /// The field with the cursor. isText: true = text field, false = certainly NOT a text field
    /// (button, list, page …), nil = the app does not tell.
    struct Field {
        let element: AXUIElement?
        let role: String
        let description: String
        let isText: Bool?
    }

    static let textRoles: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"]
    /// Roles behind which Electron apps (Slack, Discord …) may hide a field that appears only after
    /// AXManualAccessibility
    static let unclearRoles: Set<String> = ["AXWindow", "AXGroup", "AXWebArea", "AXScrollArea", "AXUnknown"]
    /// Roles that are NEVER a text field – even if they report a "settable" value (Chromium does that for frame
    /// groups: button -> web area -> group "settable" = false hit)
    static let neverText: Set<String> = ["AXGroup", "AXWebArea", "AXScrollArea", "AXWindow", "AXButton", "AXList",
        "AXOutline", "AXRow", "AXCell", "AXTable", "AXSplitGroup", "AXToolbar", "AXTabGroup", "AXImage", "AXLink",
        "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXSlider", "AXApplication", "AXStaticText",
        "AXMenu", "AXMenuItem", "AXMenuBar", "AXScrollBar", "AXSplitter", "AXDisclosureTriangle", "AXHeading"]
    /// Where to stop searching upwards (above there is only window/browser chrome)
    static let boundaries: Set<String> = ["AXWebArea", "AXScrollArea", "AXWindow", "AXApplication"]

    func isTextElement(_ e: AXUIElement) -> Bool {
        let role = attr(e, kAXRoleAttribute) as? String ?? ""
        if TextInput.textRoles.contains(role) { return true }
        if role.isEmpty || TextInput.neverText.contains(role) { return false }
        var settable: DarwinBoolean = false
        AXUIElementIsAttributeSettable(e, kAXValueAttribute as CFString, &settable)
        return settable.boolValue && attr(e, kAXValueAttribute) is String
    }

    private var treeEnabled = Set<pid_t>()            // only used on `queue`
    private var treeEnabledAt: [pid_t: TimeInterval] = [:]

    /// Was the accessibility tree of this app switched on only just now (< 4 s)? Chromium may still build it.
    func treeIsFresh(_ pid: pid_t) -> Bool {
        ProcessInfo.processInfo.systemUptime - (treeEnabledAt[pid] ?? -100) < 4
    }

    /// Electron/Chromium: switch the accessibility tree on (once per app). true = just switched on.
    /// Electron knows AXManualAccessibility; Chrome does not (-25205) and builds its tree after
    /// AXEnhancedUserInterface (reports -25208, but buttons become visible after ~1.5–2 s).
    @discardableResult
    func enableTree(_ app: AXUIElement, pid: pid_t) -> Bool {
        guard !treeEnabled.contains(pid) else { return false }
        treeEnabled.insert(pid)
        treeEnabledAt[pid] = ProcessInfo.processInfo.systemUptime
        let electron = AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, kCFBooleanTrue) == .success
        if !electron { _ = AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue) }
        usleep(250_000)
        return true
    }

    func readField(_ app: AXUIElement, pid: pid_t) -> Field {
        func read() -> Field {
            guard let raw = attr(app, kAXFocusedUIElementAttribute), CFGetTypeID(raw) == AXUIElementGetTypeID() else {
                return Field(element: nil, role: "", description: "", isText: nil)
            }
            let e = raw as! AXUIElement
            AXUIElementSetMessagingTimeout(e, 0.5)
            let role = attr(e, kAXRoleAttribute) as? String ?? ""
            let description = attr(e, kAXRoleDescriptionAttribute) as? String ?? role
            return Field(element: e, role: role, description: description, isText: role.isEmpty ? nil : isTextElement(e))
        }
        var field = read()
        if field.isText != true, field.role.isEmpty || TextInput.unclearRoles.contains(field.role),
           enableTree(app, pid: pid) {
            field = read()
        }
        return field
    }

    struct Focus {
        let secure: Bool
        let title: String
        let app: String
        let bundle: String
        let address: String
        let field: Field
        /// description/title/help of the focused element (VS Code's terminal says "Terminal 1, zsh" here)
        let label: String
        /// the focused element sits in a sheet or dialog (Return would press its default button)
        let inDialog: Bool
        var siteText: String { title + " " + app + " " + address }
        var terminal: Bool { Terminals.isTerminal(bundle: bundle, fieldLabel: label) }
        var blocked: Bool { blocklist.matches(url: address, title: title, app: app) }
        var payment: Bool { PaymentPages.matches(address) }
    }

    /// Is the element inside a sheet or a dialog window?
    func inDialog(_ element: AXUIElement) -> Bool {
        var e: AXUIElement? = element
        for _ in 0..<40 {
            guard let x = e else { return false }
            let role = attr(x, kAXRoleAttribute) as? String ?? ""
            if role == "AXSheet" { return true }
            if role == "AXWindow" {
                let sub = attr(x, kAXSubroleAttribute) as? String ?? ""
                return sub == "AXDialog" || sub == "AXSystemDialog"
            }
            e = parent(x)
        }
        return false
    }

    /// The default button of the front window or of a sheet on it (Return presses it) – nil if there is none.
    func defaultButton() -> AXUIElement? {
        guard let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier else { return nil }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.5)
        guard let w = attr(app, kAXFocusedWindowAttribute), CFGetTypeID(w) == AXUIElementGetTypeID() else { return nil }
        let window = w as! AXUIElement
        var candidates = [window]
        if let kids = attr(window, kAXChildrenAttribute) as? [AXUIElement] {
            candidates += kids.filter { (attr($0, kAXRoleAttribute) as? String) == "AXSheet" }
        }
        for x in candidates.reversed() {
            if let b = attr(x, kAXDefaultButtonAttribute), CFGetTypeID(b) == AXUIElementGetTypeID() { return (b as! AXUIElement) }
        }
        return nil
    }

    /// Text that names an element (for word checks and terminal detection).
    func names(of e: AXUIElement) -> String {
        [kAXDescriptionAttribute, kAXTitleAttribute, kAXHelpAttribute, kAXRoleDescriptionAttribute, "AXPlaceholderValue"]
            .compactMap { attr(e, $0) as? String }.filter { !$0.isEmpty && $0.count < 200 }.joined(separator: " ")
    }

    /// Focused app/window/field — nil without Accessibility permission.
    func focus() -> Focus? {
        guard AXIsProcessTrusted() else { return nil }
        var pid: pid_t = 0
        let system = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(system, 0.5)
        if let raw = attr(system, kAXFocusedApplicationAttribute), CFGetTypeID(raw) == AXUIElementGetTypeID() {
            AXUIElementGetPid(raw as! AXUIElement, &pid)
        }
        // the system-wide query sometimes fails -> then the frontmost app
        if pid <= 0 { pid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0 }
        guard pid > 0 else { return nil }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.5)
        var title = "", address = "", secure = false, label = "", dialog = false
        let running = NSRunningApplication(processIdentifier: pid)
        let name = running?.localizedName ?? "", bundle = running?.bundleIdentifier ?? ""
        if let w = attr(app, kAXFocusedWindowAttribute), CFGetTypeID(w) == AXUIElementGetTypeID() {
            title = attr(w as! AXUIElement, kAXTitleAttribute) as? String ?? ""
        }
        let field = readField(app, pid: pid)
        if let e = field.element {
            secure = (attr(e, kAXSubroleAttribute) as? String) == (kAXSecureTextFieldSubrole as String)
            address = webAddress(e)
            label = names(of: e)
            dialog = inDialog(e)
        }
        return Focus(secure: secure, title: title, app: name, bundle: bundle, address: address, field: field,
                     label: label, inDialog: dialog)
    }

    static func flat(_ s: String) -> String { String(s.lowercased().filter { $0.isLetter || $0.isNumber }) }
    static func count(_ piece: String, in s: String) -> Int { s.components(separatedBy: piece).count - 1 }

    /// Is the text in the field now? true/false, nil = cannot be checked (the app does not expose the value).
    func arrived(_ field: Field, before: String?, text: String) -> Bool? {
        guard let e = field.element, field.isText == true, let before = before else { return nil }
        let piece = String(TextInput.flat(text).suffix(40))
        guard !piece.isEmpty else { return nil }
        let earlier = TextInput.count(piece, in: TextInput.flat(before))
        var now: String? = nil
        for _ in 0..<6 {   // Chromium/Electron apply keys with a small delay
            usleep(100_000)
            now = attr(e, kAXValueAttribute) as? String
            guard let n = now else { return nil }
            if TextInput.count(piece, in: TextInput.flat(n)) > earlier { return true }
        }
        return now == before ? false : nil   // unchanged = not arrived; changed differently = unclear
    }

    /// Topmost normal window at a point (CG coordinates): its owner's pid. Overlays (glow, drawings, caption,
    /// Dock …) live on higher levels and are skipped, and so are our own windows.
    func windowOwner(at p: CGPoint) -> pid_t? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] else { return nil }
        let own = ProcessInfo.processInfo.processIdentifier
        for w in list {
            guard let layer = w[kCGWindowLayer as String] as? Int, layer == 0,
                  let pid = w[kCGWindowOwnerPID as String] as? pid_t, pid != own,
                  let b = w[kCGWindowBounds as String] as? [String: Any],
                  let r = CGRect(dictionaryRepresentation: b as CFDictionary), r.contains(p) else { continue }
            if (w[kCGWindowAlpha as String] as? Double ?? 1) < 0.05 { continue }
            return pid
        }
        return nil
    }

    /// Is the element (or one of its nearest ancestors) a text field? Returns the field.
    func textField(from start: AXUIElement) -> AXUIElement? {
        var e: AXUIElement? = start
        for _ in 0..<4 {
            guard let x = e else { return nil }
            if isTextElement(x) { return x }
            if TextInput.boundaries.contains(attr(x, kAXRoleAttribute) as? String ?? "") { return nil }
            e = parent(x)
        }
        return nil
    }

    /// Real mouse click into the text field at the spot from the screenshot (sets keyboard focus like a user).
    /// Clicks ONLY if Accessibility says there is a text field — never on buttons.
    func clickIntoField(_ k: Spot) -> (Bool, String) {
        guard AXIsProcessTrusted() else {
            return (false, tr("I am missing the macOS permission “Accessibility”.", "Mir fehlt die Mac-Erlaubnis „Bedienungshilfen“."))
        }
        guard k.w > 0, k.h > 0 else {
            return (false, tr("I don't know the screenshot size – take a screenshot first.",
                              "Ich kenne die Bildgröße nicht – schau einmal auf den Bildschirm."))
        }
        guard let p = captures.point(x: k.x, y: k.y, w: k.w, h: k.h) else {
            return (false, tr("That spot is outside the screenshot.", "Die Stelle liegt außerhalb des Bildschirmfotos."))
        }
        guard let pid = windowOwner(at: p) else { return (false, tr("There is no window at that spot.", "An der Stelle ist kein Fenster.")) }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.6)
        let name = NSRunningApplication(processIdentifier: pid)?.localizedName ?? "?"
        func fieldAtSpot() -> AXUIElement? {
            var raw: AXUIElement?
            guard AXUIElementCopyElementAtPosition(app, Float(p.x), Float(p.y), &raw) == .success, let e = raw else { return nil }
            return textField(from: e)
        }
        var field = fieldAtSpot()
        if field == nil, enableTree(app, pid: pid) || treeIsFresh(pid) {
            // Electron/Chromium show their fields only after enabling the tree (Chrome builds it for ~2 s)
            for _ in 0..<16 {
                field = fieldAtSpot()
                if field != nil { break }
                usleep(150_000)
            }
        }
        guard let target = field else {
            var raw: AXUIElement?
            var what = tr("something else", "etwas anderes")
            if AXUIElementCopyElementAtPosition(app, Float(p.x), Float(p.y), &raw) == .success, let e = raw {
                what = attr(e, kAXRoleDescriptionAttribute) as? String ?? what
            }
            return (false, tr("Nothing typed: at (\(Int(k.x)), \(Int(k.y))) in “\(name)” there is no text field but: \(what). "
                              + "Use the centre of the text field.",
                              "Nichts getippt: An der Stelle (\(Int(k.x)), \(Int(k.y))) ist in „\(name)“ kein Eingabefeld, "
                              + "sondern: \(what). Nimm die Mitte des Eingabefelds."))
        }
        if (attr(target, kAXSubroleAttribute) as? String) == (kAXSecureTextFieldSubrole as String) {
            return (false, tr("That is a password field. I don't type there.", "Das ist ein Passwortfeld. Da tippe ich nichts."))
        }
        let address = webAddress(target)
        if blocklist.matches(url: address, title: "", app: name) {
            return (false, tr("This site is blocked for me.", "Diese Seite ist für mich gesperrt."))
        }
        if PaymentPages.matches(address) { return (false, PaymentPages.refusal) }
        // The cursor is already in exactly this field (window in front): do not click again (the cursor would
        // otherwise land in the middle of existing text)
        if let f = focus(), let e = f.field.element, CFEqual(e, target),
           NSWorkspace.shared.frontmostApplication?.processIdentifier == pid {
            targetPid = pid
            return (true, "")
        }
        // second mouse: focus the field through Accessibility (the pointer stays with the user); real click as fallback
        secondMouse.glide(to: p)
        secondMouse.clickRing()
        if secondMouse.enabled, hands.focusWithoutMouse(target, pid: pid) {
            moveCaretToEnd(target)
            targetPid = pid
            Log.info("focused a field in “\(name)” (without the mouse)")
            return (true, "")
        }
        let mouse = CGEvent(source: nil)?.location ?? p
        for kind in [CGEventType.mouseMoved, .leftMouseDown, .leftMouseUp] {
            let e = CGEvent(mouseEventSource: ownEventSource, mouseType: kind, mouseCursorPosition: p, mouseButton: .left)
            e?.setIntegerValueField(.mouseEventClickState, value: 1)
            e?.post(tap: .cghidEventTap)
            usleep(kind == .mouseMoved ? 15_000 : 35_000)
        }
        usleep(60_000)
        CGWarpMouseCursorPosition(mouse)            // mouse back where it was
        CGAssociateMouseAndMouseCursorPosition(1)
        usleep(150_000)
        moveCaretToEnd(target)       // the click puts the cursor somewhere in the middle
        targetPid = pid
        Log.info("clicked into a field in “\(name)” at \(Int(p.x)),\(Int(p.y))")
        return (true, "")
    }

    /// Cursor to the end of the existing text.
    func moveCaretToEnd(_ field: AXUIElement) {
        if let v = attr(field, kAXValueAttribute) as? String, !v.isEmpty {
            var range = CFRange(location: (v as NSString).length, length: 0)
            if let value = AXValueCreate(.cfRange, &range) {
                AXUIElementSetAttributeValue(field, kAXSelectedTextRangeAttribute as CFString, value)
            }
        }
    }

    /// The app that receives keystrokes right now. NSWorkspace.frontmostApplication lags behind an app switch
    /// (measured: one more 12-character chunk reached the new app) – the system-wide Accessibility answer is
    /// immediate; NSWorkspace only as fallback.
    static func frontPid() -> pid_t? {
        let system = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(system, 0.2)
        var raw: CFTypeRef?
        if AXUIElementCopyAttributeValue(system, kAXFocusedApplicationAttribute as CFString, &raw) == .success,
           let r = raw, CFGetTypeID(r) == AXUIElementGetTypeID() {
            var pid: pid_t = 0
            if AXUIElementGetPid(r as! AXUIElement, &pid) == .success, pid > 0 { return pid }
        }
        return NSWorkspace.shared.frontmostApplication?.processIdentifier
    }

    /// The user brought another app to the front while the assistant typed/pressed keys (they can use their mouse
    /// meanwhile) -> stop, so nothing lands in the wrong app.
    static var otherAppInFront: String {
        tr("cancelled – another app came to the front (the user clicked somewhere else). Nothing more typed.",
           "abgebrochen – eine andere App ist nach vorne gekommen (du hast woanders hingeklickt). Nichts mehr getippt.")
    }

    static let noAccessibility = { tr("I am missing the macOS permission “Accessibility” to type. System Settings → Privacy "
                                      + "& Security → Accessibility: switch on \(Product.name).",
                                      "Mir fehlt die Mac-Erlaubnis „Bedienungshilfen“ zum Tippen. Systemeinstellungen → "
                                      + "Datenschutz & Sicherheit → Bedienungshilfen: \(Product.name) einschalten.") }

    func typeNow(text rawText: String, enter: Bool, gen: Int, allowSubmit: Bool = false) -> (Bool, String) {
        let text = TypedText.clean(rawText)
        if text.isEmpty && !enter { return (false, tr("There was no text to type.", "Es gab keinen Text zum Tippen.")) }
        if IsSecureEventInputEnabled() {
            return (false, tr("A password field is active right now. For safety I don't type.",
                              "Gerade ist ein Passwortfeld aktiv. Da tippe ich aus Sicherheit nichts."))
        }
        // without Accessibility the field cannot be checked (password? blocked site?) -> do not type at all
        guard AXIsProcessTrusted(), let f = focus() else {
            _ = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
            return (false, TextInput.noAccessibility())
        }
        if f.secure { return (false, tr("That is a password field. I don't type there.", "Das ist ein Passwortfeld. Da tippe ich nichts.")) }
        if f.blocked { return (false, tr("This site is blocked for me.", "Diese Seite ist für mich gesperrt.")) }
        if f.payment { return (false, PaymentPages.refusal) }
        if f.terminal && (enter || text.contains("\n")) {
            return (false, tr("In a terminal I never submit and never type line breaks (that would run commands). I can "
                              + "type one line, you press Return.",
                              "Im Terminal schicke ich nichts ab und tippe keine Zeilenumbrüche (das würde Befehle ausführen). "
                              + "Ich kann eine Zeile tippen, Enter drückst du."))
        }
        // Return after the text: only where it cannot send/confirm, or with the user's consent (checked BEFORE typing)
        var usedConsent = false
        if enter {
            let rule = ReturnPolicy.allowed(role: f.field.role, inDialog: f.inDialog, terminal: f.terminal, allowSubmit: allowSubmit)
            if !rule.ok { return (false, ReturnPolicy.refusal) }
            usedConsent = rule.usedConsent
        }
        let where_ = tr("“\(f.app)”", "„\(f.app)“") + (f.field.description.isEmpty ? "" : " (\(f.field.description))")
        // cursor is certainly not in a text field -> type nothing (letters would be shortcuts there)
        if f.field.isText == false {
            return (false, tr("Nothing typed: in “\(f.app)” no text field is active (focus is on: \(f.field.description)). "
                              + "Click into the right field first, then type again.",
                              "Nichts getippt: In „\(f.app)“ ist gerade kein Eingabefeld aktiv (Fokus liegt auf: "
                              + "\(f.field.description)). Erst ins richtige Feld klicken, dann nochmal tippen."))
        }
        // remember the value to check afterwards whether the text arrived (terminals: huge history -> no)
        var before: String? = nil
        if f.field.isText == true, !f.terminal, let e = f.field.element,
           let v = attr(e, kAXValueAttribute) as? String, v.utf16.count < 300_000 {
            before = v
        }
        func key(_ code: CGKeyCode, _ flags: CGEventFlags = []) {
            for down in [true, false] {
                let e = CGEvent(keyboardEventSource: ownEventSource, virtualKey: code, keyDown: down)
                e?.flags = flags
                e?.post(tap: .cghidEventTap)
            }
            usleep(8000)
        }
        let targetApp = targetPid ?? TextInput.frontPid()
        if TextInput.frontPid() != targetApp { return (false, TextInput.otherAppInFront) }
        keyRoute.begin(targetApp)
        defer { keyRoute.end() }
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
        for (i, line) in lines.enumerated() {
            if i > 0 {   // line break without submitting chats
                if keyRoute.dropped || TextInput.frontPid() != targetApp { return (false, TextInput.otherAppInFront) }
                key(CGKeyCode(kVK_Return), .maskShift)
            }
            var units = Array(line.utf16)
            while !units.isEmpty {
                // at most 12 UTF-16 units per event; never split a surrogate pair (emoji)
                var n = min(12, units.count)
                if n < units.count, UTF16.isLeadSurrogate(units[n - 1]) { n -= 1 }
                let chunk = Array(units[0..<n])
                units.removeFirst(n)
                if IsSecureEventInputEnabled() {
                    return (false, tr("A password field opened while typing – cancelled.", "Mitten im Tippen ging ein Passwortfeld auf – abgebrochen."))
                }
                if gen != currentGeneration { return (false, hands.cancelReason) }
                if keyRoute.dropped || TextInput.frontPid() != targetApp { return (false, TextInput.otherAppInFront) }
                for down in [true, false] {
                    let e = CGEvent(keyboardEventSource: ownEventSource, virtualKey: 0, keyDown: down)
                    e?.flags = []
                    chunk.withUnsafeBufferPointer { e?.keyboardSetUnicodeString(stringLength: n, unicodeString: $0.baseAddress) }
                    e?.post(tap: .cghidEventTap)
                }
                usleep(3000)
            }
        }
        let check = text.isEmpty ? nil : arrived(f.field, before: before, text: text)
        if keyRoute.dropped { return (false, TextInput.otherAppInFront) }   // the last chunk tried to go elsewhere
        if check == false {
            return (false, tr("Typed, but nothing arrived in the active field of \(where_)" + (enter ? " (so nothing was submitted)" : "")
                              + ". Click into the right field and try again.",
                              "Getippt, aber im aktiven Feld von \(where_) ist nichts angekommen" + (enter ? " (deshalb nicht abgeschickt)" : "")
                              + ". Ins richtige Feld klicken und nochmal versuchen."))
        }
        if gen != currentGeneration { return (false, hands.cancelReason) }
        if enter {
            usleep(30000)
            // the user may have switched apps right after the last letter: Return there could send THEIR message
            if keyRoute.dropped || TextInput.frontPid() != targetApp {
                return (false, tr("Typed, but NOT submitted: another app came to the front.",
                                  "Getippt, aber NICHT abgeschickt: Eine andere App ist nach vorne gekommen."))
            }
            key(CGKeyCode(kVK_Return))
            usleep(20000)
            if keyRoute.dropped {
                return (false, tr("Typed, but NOT submitted: another app came to the front.",
                                  "Getippt, aber NICHT abgeschickt: Eine andere App ist nach vorne gekommen."))
            }
        }
        let mark = usedConsent ? consentMark("submit") : ""
        if check == true {
            return (true, tr("Typed into \(where_) – now in the field." + (enter ? " Submitted." : ""),
                             "Getippt in \(where_) – steht jetzt im Feld." + (enter ? " Abgeschickt." : "")) + mark)
        }
        return (true, tr("Typed into \(where_)" + (enter ? " and submitted" : "") + ". The app does not tell whether it is in "
                         + "the field – check the screenshot.",
                         "Getippt in \(where_)" + (enter ? " und abgeschickt" : "") + ". Ob es im Feld steht, verrät die App "
                         + "nicht – schau aufs Bild.") + mark)
    }
}

// MARK: - Keys in text fields (delete, select, undo …) — only a fixed, harmless list

extension TextInput {
    static let specialKeys: [String: Int] = [
        "delete": kVK_Delete, "backspace": kVK_Delete, "forwarddelete": kVK_ForwardDelete, "return": kVK_Return,
        "enter": kVK_Return, "tab": kVK_Tab, "escape": kVK_Escape, "esc": kVK_Escape, "left": kVK_LeftArrow,
        "right": kVK_RightArrow, "up": kVK_UpArrow, "down": kVK_DownArrow, "home": kVK_Home, "end": kVK_End,
        "space": kVK_Space, "pageup": kVK_PageUp, "pagedown": kVK_PageDown, "f1": kVK_F1, "f2": kVK_F2,
        "f3": kVK_F3, "f4": kVK_F4, "f5": kVK_F5, "f6": kVK_F6, "f7": kVK_F7, "f8": kVK_F8, "f9": kVK_F9,
        "f10": kVK_F10, "f11": kVK_F11, "f12": kVK_F12]
    /// Named character keys (the "+" separates combos otherwise): the first character the layout has
    static let characterNames: [String: [Character]] = [
        "plus": ["+", "="], "minus": ["-"], "equal": ["="], "comma": [","], "period": ["."], "slash": ["/"],
        "semicolon": [";"], "quote": ["'"], "backslash": ["\\"], "grave": ["`", "<"],
        "leftbracket": ["[", "ü"], "rightbracket": ["]", "+"]]
    /// Allowed combos inside text fields (modifiers sorted: alt, cmd, ctrl, shift). Nothing that closes windows/apps.
    static let fieldKeys: Set<String> = [
        "delete", "backspace", "forwarddelete", "return", "enter", "tab", "escape", "esc", "left", "right", "up",
        "down", "home", "end", "space",
        "shift+left", "shift+right", "shift+up", "shift+down", "shift+home", "shift+end", "shift+return", "shift+tab",
        "alt+delete", "alt+forwarddelete", "alt+left", "alt+right", "alt+shift+left", "alt+shift+right",
        "cmd+a", "cmd+z", "cmd+c", "cmd+x", "cmd+v", "cmd+delete", "cmd+left", "cmd+right", "cmd+up", "cmd+down",
        "cmd+shift+z", "cmd+shift+left", "cmd+shift+right", "cmd+shift+up", "cmd+shift+down"]

    /// Key code that produces the character in the CURRENT layout (German: z and y swapped).
    /// TIS calls only on the main thread (crashes otherwise since macOS 14).
    static func keyCode(for character: Character) -> CGKeyCode? {
        let search = { () -> CGKeyCode? in
            guard let source = TISCopyCurrentKeyboardLayoutInputSource()?.takeRetainedValue(),
                  let pointer = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) else { return nil }
            let data = Unmanaged<CFData>.fromOpaque(pointer).takeUnretainedValue() as Data
            return data.withUnsafeBytes { raw -> CGKeyCode? in
                guard let layout = raw.baseAddress?.assumingMemoryBound(to: UCKeyboardLayout.self) else { return nil }
                for code in 0..<128 {
                    var dead: UInt32 = 0, length = 0
                    var buffer = [UniChar](repeating: 0, count: 4)
                    let st = UCKeyTranslate(layout, UInt16(code), UInt16(kUCKeyActionDisplay), 0, UInt32(LMGetKbdType()),
                                            OptionBits(kUCKeyTranslateNoDeadKeysBit), &dead, 4, &length, &buffer)
                    if st == noErr, length == 1, let s = UnicodeScalar(buffer[0]), Character(s) == character {
                        return CGKeyCode(code)
                    }
                }
                return nil
            }
        }
        let code = Thread.isMainThread ? search() : DispatchQueue.main.sync { search() }
        if let c = code { return c }
        let ansi: [Character: Int] = ["a": kVK_ANSI_A, "z": kVK_ANSI_Z, "c": kVK_ANSI_C, "x": kVK_ANSI_X, "v": kVK_ANSI_V]
        return ansi[character].map { CGKeyCode($0) }
    }

    /// "cmd+a delete*3" -> [(code, flags, repeat, name)] or an error text. `allowed` nil = no allow list (the brain
    /// checks app shortcuts itself).
    static func parse(_ sequence: String, allowed: Set<String>? = TextInput.fieldKeys)
        -> ([(CGKeyCode, CGEventFlags, Int, String)], String?) {
        var steps: [(CGKeyCode, CGEventFlags, Int, String)] = []
        for raw in sequence.lowercased().split(whereSeparator: { $0 == " " || $0 == "," || $0 == "\n" }) {
            var part = String(raw), times = 1
            if let star = part.firstIndex(of: "*") {
                times = Int(part[part.index(after: star)...]) ?? 0
                part = String(part[..<star])
            }
            guard (1...300).contains(times) else { return ([], tr("Repeat only 1 to 300: \(raw)", "Wiederholung nur 1 bis 300: \(raw)")) }
            var pieces = part.split(separator: "+").map(String.init)
            guard let key = pieces.popLast() else { return ([], tr("Empty key", "Leere Taste")) }
            let mods = Set(pieces.map { ["command": "cmd", "option": "alt", "opt": "alt", "control": "ctrl"][$0] ?? $0 })
            let name = (mods.sorted() + [key]).joined(separator: "+")
            if let allowed = allowed, !allowed.contains(name) {
                return ([], tr("This key is blocked for me: \(part)", "Diese Taste ist für mich gesperrt: \(part)"))
            }
            var flags: CGEventFlags = []
            if mods.contains("cmd") { flags.insert(.maskCommand) }
            if mods.contains("shift") { flags.insert(.maskShift) }
            if mods.contains("alt") { flags.insert(.maskAlternate) }
            if mods.contains("ctrl") { flags.insert(.maskControl) }
            var code: CGKeyCode
            if let s = specialKeys[key] {
                code = CGKeyCode(s)
            } else if key.count == 1, let c = keyCode(for: Character(key)) {
                code = c
            } else if let chars = characterNames[key], let c = chars.lazy.compactMap({ keyCode(for: $0) }).first {
                code = c
            } else {
                return ([], tr("Unknown key: \(key)", "Unbekannte Taste: \(key)"))
            }
            // arrows/home/end need the function flag, some apps ignore them otherwise
            if [kVK_LeftArrow, kVK_RightArrow, kVK_UpArrow, kVK_DownArrow, kVK_Home, kVK_End, kVK_ForwardDelete]
                .contains(Int(code)) { flags.insert(.maskSecondaryFn) }
            steps.append((code, flags, times, name))
        }
        return steps.isEmpty ? ([], tr("No key given.", "Keine Taste angegeben.")) : (steps, nil)
    }

    /// Is this parsed key step Return/Enter (any modifiers)? shift+Return in a normal text area is a line break.
    static func isReturn(_ code: CGKeyCode, _ flags: CGEventFlags, terminal: Bool) -> Bool {
        guard Int(code) == kVK_Return || Int(code) == kVK_ANSI_KeypadEnter else { return false }
        let mods = flags.intersection([.maskCommand, .maskControl, .maskAlternate, .maskShift])
        if mods == .maskShift && !terminal { return false }
        return true
    }

    func pressInField(sequence: String, gen: Int, allowSubmit: Bool = false) -> (Bool, String) {
        let (steps, error) = TextInput.parse(sequence)
        if let e = error { return (false, e) }
        if IsSecureEventInputEnabled() {
            return (false, tr("A password field is active right now. I don't press anything.", "Gerade ist ein Passwortfeld aktiv. Da drücke ich nichts."))
        }
        guard AXIsProcessTrusted(), let f = focus() else { return (false, TextInput.noAccessibility()) }
        if f.secure { return (false, tr("That is a password field. I don't press anything there.", "Das ist ein Passwortfeld. Da drücke ich nichts.")) }
        if f.blocked { return (false, tr("This site is blocked for me.", "Diese Seite ist für mich gesperrt.")) }
        if f.payment { return (false, PaymentPages.refusal) }
        // only in real text fields (otherwise Delete/⌘ keys are app commands, e.g. Finder: ⌘⌫ = move to trash)
        guard f.field.isText == true else {
            return (false, tr("Nothing pressed: in “\(f.app)” no text field is active"
                              + (f.field.description.isEmpty ? "" : " (focus is on: \(f.field.description))") + ". Click into the field first.",
                              "Nichts gedrückt: In „\(f.app)“ ist gerade kein Eingabefeld aktiv"
                              + (f.field.description.isEmpty ? "" : " (Fokus liegt auf: \(f.field.description))") + ". Erst ins Feld klicken."))
        }
        var usedConsent = false
        if f.terminal, steps.contains(where: { TextInput.isReturn($0.0, $0.1, terminal: true) || Terminals.runChords.contains($0.3) }) {
            return (false, ReturnPolicy.terminalRefusal)
        }
        if steps.contains(where: { TextInput.isReturn($0.0, $0.1, terminal: false) }) {
            let rule = ReturnPolicy.allowed(role: f.field.role, inDialog: f.inDialog, terminal: f.terminal, allowSubmit: allowSubmit)
            if !rule.ok { return (false, ReturnPolicy.refusal) }
            usedConsent = rule.usedConsent
        }
        let targetApp = targetPid ?? TextInput.frontPid()
        if TextInput.frontPid() != targetApp { return (false, TextInput.otherAppInFront) }
        keyRoute.begin(targetApp)
        defer { keyRoute.end() }
        for (code, flags, times, _) in steps {
            for _ in 0..<times {
                if IsSecureEventInputEnabled() { return (false, tr("A password field opened – cancelled.", "Ein Passwortfeld ging auf – abgebrochen.")) }
                if gen != currentGeneration { return (false, hands.cancelReason) }
                if keyRoute.dropped || TextInput.frontPid() != targetApp { return (false, TextInput.otherAppInFront) }
                for down in [true, false] {
                    let e = CGEvent(keyboardEventSource: ownEventSource, virtualKey: code, keyDown: down)
                    e?.flags = flags
                    e?.post(tap: .cghidEventTap)
                }
                usleep(6000)
            }
            usleep(25000)
        }
        // report what is in the field now (so the brain can check whether e.g. deleting worked)
        usleep(150_000)
        if keyRoute.dropped { return (false, TextInput.otherAppInFront) }
        let name = steps.map { $0.3 + ($0.2 > 1 ? "×\($0.2)" : "") }.joined(separator: " ")
        let mark = usedConsent ? consentMark("submit") : ""
        if !f.terminal, let e = f.field.element, let v = attr(e, kAXValueAttribute) as? String {
            let n = v.count
            let shown = n <= 80 ? v : "…" + String(v.suffix(70))
            let state = n == 0 ? tr("The field is empty now.", "Das Feld ist jetzt leer.")
                : tr("The field now contains \(n) characters: “\(shown)”.", "Im Feld stehen jetzt \(n) Zeichen: „\(shown)“.")
            return (true, tr("Pressed: \(name). ", "Gedrückt: \(name). ") + state + mark)
        }
        return (true, tr("Pressed: \(name). The app does not tell what is in the field now – check the screenshot.",
                         "Gedrückt: \(name). Was jetzt im Feld steht, verrät die App nicht – schau aufs Bild.") + mark)
    }
}

let textInput = TextInput()
