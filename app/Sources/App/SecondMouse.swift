// Second mouse: the assistant has its own visible orange pointer and acts WITHOUT the user's real mouse, so the user
// can keep moving and clicking their own mouse while the assistant works.
//
//   * buttons, links, checkboxes, menus …  -> "pressed" through Accessibility (AXPress) – works in Chrome/Electron too
//   * text fields                          -> focused through Accessibility (its app comes to the front), then typed into
//   * right click                          -> AXShowMenu where the element offers it
//   * scrolling                            -> a scroll event on the session tap with a location (the pointer stays)
//
// Measured on macOS 26 (Chrome for Testing, native apps):
//   * per-process events (CGEvent.postToPid, the "background" trick) do NOT reach Chrome – no clicks, keys or scrolls
//   * AXPress works for buttons and links in Chrome; setting AXFocused on a field + typing works
//   * a session-tap scroll event with a location scrolls the window there without moving the pointer
//   * session-tap CLICKS still move the pointer – so clicks that Accessibility cannot do (double click / right click on
//     non-buttons, empty areas, drag, hover) use the real mouse for a moment and put it back right away
// Settings.secondMouse = false restores the classic behaviour (real mouse for every click, pointer returned afterwards).

import AppKit
import ApplicationServices
import QuartzCore

/// Session-level event source carrying our tag (the event tap must not mistake it for the user).
let sessionEventSource: CGEventSource? = {
    let s = CGEventSource(stateID: .combinedSessionState)
    s?.userData = ownEventTag
    return s
}()

/// Roles that may be "pressed" with AXPress (same effect as a click).
let pressableRoles: Set<String> = ["AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton",
                                   "AXPopUpButton", "AXDisclosureTriangle", "AXMenuBarItem", "AXTab", "AXCell",
                                   "AXIncrementor", "AXColorWell", "AXSwitch", "AXToggle"]

final class SecondMouse {
    private var window: NSPanel?
    private var screenRect: CGRect = .zero      // CG rect of the display the overlay covers
    private var pointer = CAShapeLayer()
    private var root = CALayer()
    private var position: CGPoint?              // last position (global CG points)
    private var hideWork: DispatchWorkItem?

    var enabled: Bool { Settings.secondMouse }

    // Like Freefall's companion: while the assistant is awake (listening, thinking, working, speaking) the pointer
    // sits just below-right of the user's pointer and follows it softly; when the assistant acts it flies from there
    // to the target and comes back afterwards. Asleep: hidden. Work happens only on real mouse moves (no frame
    // timer) -> a still mouse costs nothing. Measured: with moving content (game, video) it adds no WindowServer load.
    static let offset = CGSize(width: 24, height: 20)
    private var acting = false                 // the assistant acts: do not follow the user's moves
    private var monitors: [Any] = []
    private var awake = false
    private var following: Bool { enabled && awake && !monitors.isEmpty }

    /// Main thread, once at launch: watch mouse moves (also over the app's own windows, e.g. the hub).
    func startFollowing() {
        guard monitors.isEmpty else { return }
        let kinds: NSEvent.EventTypeMask = [.mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]
        if let g = NSEvent.addGlobalMonitorForEvents(matching: kinds, handler: { [weak self] _ in self?.userMoved() }) {
            monitors.append(g)
        }
        if let l = NSEvent.addLocalMonitorForEvents(matching: kinds, handler: { [weak self] e in self?.userMoved(); return e }) {
            monitors.append(l)
        }
        if following { toUser(duration: 0) }
    }

    /// Main thread: the assistant's state changed.
    func assistantAwake(_ a: Bool) {
        guard a != awake else { return }
        awake = a
        guard !acting else { return }                 // while acting: decided afterwards (hideLater)
        if following { toUser(duration: 0) } else { fadeOut() }
    }

    /// Settings / hub switch.
    func settingChanged() {
        DispatchQueue.main.async {
            self.hideWork?.cancel()
            self.acting = false
            if self.following { self.toUser(duration: 0) } else {
                self.pointer.removeAllAnimations()
                self.pointer.opacity = 0
                self.position = nil
            }
        }
    }

    private func userMoved() {
        guard following, !acting else { return }
        toUser(duration: 0.16)
    }

    private func fadeOut() {
        hideWork?.cancel()
        guard pointer.opacity > 0 else { position = nil; return }
        CATransaction.begin()
        CATransaction.setAnimationDuration(0.35)
        pointer.opacity = 0
        CATransaction.commit()
        position = nil
    }

    /// Main thread: stick to the user's pointer (with the offset); duration 0 = at once. Every new move starts where
    /// the pointer is seen right now -> it trails softly like a spring.
    private func toUser(duration: Double) {
        guard following, let mouse = CGEvent(source: nil)?.location else { return }
        let target = CGPoint(x: mouse.x + Self.offset.width, y: mouse.y + Self.offset.height)
        let before = window.map { _ in screenRect }
        guard ready(for: mouse) else { return }
        let to = local(target)
        let visible = pointer.opacity > 0 && before == screenRect
        let from = visible ? (pointer.presentation()?.position ?? pointer.position) : to
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        pointer.position = to
        pointer.opacity = 1
        CATransaction.commit()
        if visible, duration > 0 {
            let a = CABasicAnimation(keyPath: "position")
            a.fromValue = NSValue(point: from)
            a.toValue = NSValue(point: to)
            a.duration = duration
            a.timingFunction = CAMediaTimingFunction(name: .easeOut)
            pointer.add(a, forKey: "glide")
        } else if !visible {
            let f = CABasicAnimation(keyPath: "opacity"); f.fromValue = 0; f.toValue = 1; f.duration = 0.2
            pointer.add(f, forKey: "in")
        }
        position = target
    }

    /// Main thread: overlay window for the display that contains p.
    private func ready(for p: CGPoint) -> Bool {
        if window != nil, screenRect.contains(p) { return true }
        guard let screen = NSScreen.screens.first(where: {
            CGDisplayBounds(($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? 0).contains(p)
        }) else { return false }
        window?.orderOut(nil)
        let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? 0
        screenRect = CGDisplayBounds(id)
        let w = NSPanel(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        w.setFrame(screen.frame, display: false)
        w.isOpaque = false
        w.backgroundColor = .clear
        w.hasShadow = false
        w.ignoresMouseEvents = true
        w.level = .screenSaver
        w.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        w.sharingType = Args.share ? .readOnly : .none      // never on the assistant's own screenshots
        w.isReleasedWhenClosed = false
        let view = NSView(frame: NSRect(origin: .zero, size: screen.frame.size))
        view.wantsLayer = true
        let base = CALayer()
        base.frame = view.bounds
        view.layer = base
        w.contentView = view
        root = CALayer()
        root.frame = base.bounds
        root.isGeometryFlipped = true                         // y downwards like CG
        base.addSublayer(root)
        // arrow like the macOS pointer, tip at (0,0), a bit larger, orange with a white edge + glow
        let path = CGMutablePath()
        let pts: [(CGFloat, CGFloat)] = [(0, 0), (0, 21), (5.5, 16), (9.5, 24.5), (13, 23), (9.2, 14.8), (16.5, 14.8)]
        path.move(to: CGPoint(x: pts[0].0, y: pts[0].1))
        pts.dropFirst().forEach { path.addLine(to: CGPoint(x: $0.0, y: $0.1)) }
        path.closeSubpath()
        pointer = CAShapeLayer()
        pointer.path = path
        pointer.fillColor = cgColor(0xFF8A1F)
        pointer.strokeColor = cgColor(0xFFFFFF)
        pointer.lineWidth = 1.6
        pointer.lineJoin = .round
        pointer.shadowColor = cgColor(0xFF8A1F)
        pointer.shadowOpacity = 0.9
        pointer.shadowRadius = 7
        pointer.shadowOffset = .zero
        pointer.shadowPath = path                            // fixed shadow shape: cheap while moving
        pointer.bounds = CGRect(x: 0, y: 0, width: 17, height: 25)
        pointer.anchorPoint = .zero                          // tip = position
        pointer.opacity = 0
        root.addSublayer(pointer)
        w.orderFrontRegardless()
        window = w
        position = nil
        return true
    }

    private func local(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x - screenRect.minX, y: p.y - screenRect.minY) }

    /// Glide to p (any thread; waits until the pointer has arrived). Returns the duration.
    @discardableResult
    func glide(to p: CGPoint) -> Double {
        guard enabled else { return 0 }
        var duration = 0.0
        let go = {
            let before = self.window.map { _ in self.screenRect }
            guard self.ready(for: p) else { return }
            self.hideWork?.cancel()
            self.acting = true
            let target = self.local(p)
            var start = self.position.map { self.local($0) } ?? CGPoint(x: target.x + 70, y: target.y + 55)
            if self.position != nil, before == self.screenRect, self.pointer.opacity > 0,
               let now = self.pointer.presentation()?.position {
                start = now
            }
            let distance = hypot(target.x - start.x, target.y - start.y)
            duration = self.position == nil ? 0.22 : min(0.38, max(0.14, Double(distance) / 2600))
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            self.pointer.position = target
            self.pointer.opacity = 1
            CATransaction.commit()
            let a = CABasicAnimation(keyPath: "position")
            a.fromValue = NSValue(point: start)
            a.toValue = NSValue(point: target)
            a.duration = duration
            a.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            self.pointer.add(a, forKey: "glide")
            if self.position == nil {
                let f = CABasicAnimation(keyPath: "opacity"); f.fromValue = 0; f.toValue = 1; f.duration = 0.15
                self.pointer.add(f, forKey: "in")
            }
            self.position = p
        }
        if Thread.isMainThread { go() } else { DispatchQueue.main.sync(execute: go) }
        if !Thread.isMainThread, duration > 0 { usleep(UInt32(duration * 1_000_000)) }
        return duration
    }

    /// Small ring at the pointer tip (makes the click visible).
    func clickRing(double: Bool = false) {
        guard enabled else { return }
        DispatchQueue.main.async {
            guard let o = self.position else { return }
            let m = self.local(o)
            for i in 0..<(double ? 2 : 1) {
                let ring = CAShapeLayer()
                ring.path = CGPath(ellipseIn: CGRect(x: -14, y: -14, width: 28, height: 28), transform: nil)
                ring.position = m
                ring.strokeColor = cgColor(0xFF8A1F)
                ring.fillColor = cgColor(0xFF8A1F, 0.18)
                ring.lineWidth = 2.5
                ring.opacity = 0
                self.root.insertSublayer(ring, below: self.pointer)
                let grow = CABasicAnimation(keyPath: "transform.scale"); grow.fromValue = 0.3; grow.toValue = 1.4
                let fade = CABasicAnimation(keyPath: "opacity"); fade.fromValue = 0.95; fade.toValue = 0
                let g = CAAnimationGroup(); g.animations = [grow, fade]; g.duration = 0.45
                g.beginTime = CACurrentMediaTime() + Double(i) * 0.14
                g.fillMode = .backwards
                ring.add(g, forKey: "ring")
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.7 + Double(i) * 0.14) { ring.removeFromSuperlayer() }
            }
        }
    }

    /// After the work: stays a moment (the user sees where it acted), then back to the user's pointer while the
    /// assistant is awake, otherwise it fades out.
    func hideLater(after s: Double = 1.6) {
        DispatchQueue.main.async {
            self.hideWork?.cancel()
            let w = DispatchWorkItem {
                self.acting = false
                if self.following { self.toUser(duration: 0.35); return }
                CATransaction.begin()
                CATransaction.setAnimationDuration(0.35)
                self.pointer.opacity = 0
                CATransaction.commit()
                self.position = nil
            }
            self.hideWork = w
            DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: w)
        }
    }

    func hideNow() {
        DispatchQueue.main.async {
            self.hideWork?.cancel()
            self.acting = false
            if self.following { self.toUser(duration: 0.25); return }   // stop: back to the user while awake
            self.pointer.removeAllAnimations()
            self.pointer.opacity = 0
            self.position = nil
        }
    }
}

let secondMouse = SecondMouse()

extension Hands {
    /// AX action names of an element.
    func actionNames(_ e: AXUIElement) -> [String] {
        var names: CFArray?
        AXUIElementCopyActionNames(e, &names)
        return (names as? [String]) ?? []
    }

    /// The nearest "pressable" element at/above the hit (e.g. text inside a link -> the link). The safety check already
    /// read the names of these ancestors (Hands.target looks 5 levels up), so pressing one is covered by it.
    func pressable(from start: AXUIElement) -> AXUIElement? {
        var e: AXUIElement? = start
        for _ in 0..<5 {
            guard let x = e else { return nil }
            let role = textInput.attr(x, kAXRoleAttribute) as? String ?? ""
            if TextInput.boundaries.contains(role) { return nil }
            let can = actionNames(x).contains(kAXPressAction as String)
            if can && pressableRoles.contains(role) { return x }
            // clickable <div>s (React & co.) appear in Chrome as AXGroup with AXPress – only small ones
            if can && role == "AXGroup", let r = frame(of: x), r.width < 420, r.height < 160 { return x }
            e = textInput.parent(x)
        }
        return nil
    }

    func frame(of e: AXUIElement) -> CGRect? {
        guard let pv = textInput.attr(e, kAXPositionAttribute), let sv = textInput.attr(e, kAXSizeAttribute) else { return nil }
        var o = CGPoint.zero, s = CGSize.zero
        AXValueGetValue(pv as! AXValue, .cgPoint, &o)
        AXValueGetValue(sv as! AXValue, .cgSize, &s)
        return CGRect(origin: o, size: s)
    }

    /// Bring the app to the front without touching the mouse (needed to type: macOS has ONE keyboard focus).
    func bringToFront(_ pid: pid_t) {
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier != pid else { return }
        DispatchQueue.main.sync { _ = NSRunningApplication(processIdentifier: pid)?.activate() }
        for _ in 0..<15 {
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid { break }
            usleep(40_000)
        }
    }

    /// Does the field have the keyboard focus? Chrome does not always report AXFocused on text areas right away ->
    /// also compare the app's focused element, waiting up to 0.4 s.
    func fieldHasFocus(_ field: AXUIElement, _ pid: pid_t) -> Bool {
        let app = AXUIElementCreateApplication(pid)
        for _ in 0..<8 {
            usleep(50_000)
            if (textInput.attr(field, kAXFocusedAttribute) as? Bool) == true { return true }
            if let f = textInput.attr(app, kAXFocusedUIElementAttribute), CFGetTypeID(f) == AXUIElementGetTypeID(),
               CFEqual(f, field) { return true }
        }
        return false
    }

    /// Focus a text field through Accessibility (its app comes to the front). true = it has the focus now.
    func focusWithoutMouse(_ field: AXUIElement, pid: pid_t) -> Bool {
        bringToFront(pid)
        AXUIElementSetAttributeValue(field, kAXFocusedAttribute as CFString, kCFBooleanTrue)
        return fieldHasFocus(field, pid)
    }

    /// Click without the user's mouse. Returns how it was done (for the result line) – nil = needs the real mouse.
    func clickWithoutMouse(_ p: CGPoint, button: String, count: Int) -> String? {
        guard AXIsProcessTrusted(), let pid = textInput.windowOwner(at: p) else { return nil }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.6)
        var raw: AXUIElement?
        guard AXUIElementCopyElementAtPosition(app, Float(p.x), Float(p.y), &raw) == .success, let start = raw else { return nil }
        if button == "left" && count == 1 {
            if let field = textInput.textField(from: start) {
                return focusWithoutMouse(field, pid: pid) ? tr("field focused, without your mouse", "Feld fokussiert, ohne deine Maus") : nil
            }
            if let target = pressable(from: start), AXUIElementPerformAction(target, kAXPressAction as CFString) == .success {
                return tr("pressed, without your mouse", "gedrückt, ohne deine Maus")
            }
            return nil
        }
        if button == "right" && count == 1 {
            var e: AXUIElement? = start
            for _ in 0..<3 {
                guard let x = e else { break }
                if actionNames(x).contains(kAXShowMenuAction as String),
                   AXUIElementPerformAction(x, kAXShowMenuAction as CFString) == .success {
                    return tr("context menu, without your mouse", "Kontextmenü, ohne deine Maus")
                }
                e = textInput.parent(x)
            }
        }
        return nil
    }

    /// Scroll without moving the pointer (session tap + location; measured: the pointer stays, the window scrolls).
    func scrollWithoutMouse(_ p: CGPoint, lines ly: Int32, columns lx: Int32) {
        let e = CGEvent(scrollWheelEvent2Source: sessionEventSource, units: .line, wheelCount: 2, wheel1: -ly, wheel2: -lx, wheel3: 0)
        e?.location = p
        e?.post(tap: .cgSessionEventTap)
    }

    /// Note added to a result line when a step had to use the real mouse.
    static var realMouseNote: String {
        tr(" – used your real mouse for a moment", " – dafür kurz deine echte Maus")
    }
}
