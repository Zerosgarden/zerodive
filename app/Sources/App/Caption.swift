// Caption pill (bottom centre): what the assistant understood and what it answers. Draggable like a window
// (position is remembered), double-click = back to the bottom centre. Long answers are always shown in full.

import AppKit

/// Transparent area over the whole pill: catches the mouse so the pill can be dragged like a window.
final class DragHandle: NSView {
    var pressed: (() -> Void)?
    var dragged: ((NSPoint) -> Void)?      // new bottom-left window origin
    var released: (() -> Void)?
    var doubleClicked: (() -> Void)?
    var hover: ((Bool) -> Void)?
    private(set) var dragging = false
    private var start = NSPoint.zero, startOrigin = NSPoint.zero

    private func location(_ e: NSEvent) -> NSPoint {
        if let w = e.window { return w.convertPoint(toScreen: e.locationInWindow) }
        return NSEvent.mouseLocation
    }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach { removeTrackingArea($0) }
        addTrackingArea(NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
                                       owner: self, userInfo: nil))
    }
    override func mouseEntered(with event: NSEvent) { NSCursor.openHand.set(); hover?(true) }
    override func mouseExited(with event: NSEvent) { if !dragging { NSCursor.arrow.set() }; hover?(false) }

    override func mouseDown(with event: NSEvent) {
        if event.clickCount >= 2 { doubleClicked?(); return }
        dragging = true
        start = location(event)
        startOrigin = window?.frame.origin ?? .zero
        NSCursor.closedHand.set()
        pressed?()
    }
    override func mouseDragged(with event: NSEvent) {
        guard dragging else { return }
        let now = location(event)
        dragged?(NSPoint(x: startOrigin.x + now.x - start.x, y: startOrigin.y + now.y - start.y))
    }
    override func mouseUp(with event: NSEvent) {
        guard dragging else { return }
        dragging = false
        NSCursor.openHand.set()
        released?()
    }
}

final class Caption {
    let window: NSPanel
    let backdrop = NSVisualEffectView()
    let dot = CALayer()
    let top = NSTextField(labelWithString: "")
    let main = NSTextField(labelWithString: "")
    let handle = DragHandle()
    var hideWork: DispatchWorkItem?
    var state = AssistantState.sleeping
    var hovered = false

    /// Place chosen by the user (centre x, bottom, top); nil = default bottom centre.
    var place: (centre: CGFloat, bottom: CGFloat, top: CGFloat)?

    init() {
        window = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 420, height: 60),
                         styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.ignoresMouseEvents = false        // can be grabbed (the glow stays click-through)
        window.becomesKeyOnlyIfNeeded = true     // dragging does not steal focus
        window.level = .screenSaver
        window.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        window.sharingType = Args.share ? .readOnly : .none
        window.appearance = NSAppearance(named: .darkAqua)
        window.alphaValue = 0

        backdrop.material = .hudWindow
        backdrop.blendingMode = .behindWindow
        backdrop.state = .active
        backdrop.wantsLayer = true
        backdrop.layer?.cornerRadius = 22
        backdrop.layer?.cornerCurve = .continuous
        backdrop.layer?.masksToBounds = true
        backdrop.layer?.borderWidth = 1
        backdrop.layer?.borderColor = cgColor(0xFF8A2A, 0.35)
        window.contentView = backdrop

        dot.bounds = CGRect(x: 0, y: 0, width: 10, height: 10)
        dot.cornerRadius = 5
        dot.backgroundColor = cgColor(0xFF7A1A)
        dot.shadowColor = cgColor(0xFF7A1A)
        dot.shadowRadius = 6
        dot.shadowOpacity = 0.9
        dot.shadowOffset = .zero
        backdrop.layer?.addSublayer(dot)

        top.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
        top.textColor = NSColor(white: 1, alpha: 0.55)
        main.font = NSFont.systemFont(ofSize: 15.5, weight: .regular)
        main.textColor = NSColor(white: 1, alpha: 0.96)
        top.lineBreakMode = .byTruncatingTail
        top.maximumNumberOfLines = 3
        top.cell?.truncatesLastVisibleLine = true
        // the assistant's text is always shown in full, never cut with "…"
        main.lineBreakMode = .byWordWrapping
        main.maximumNumberOfLines = 0
        main.cell?.truncatesLastVisibleLine = false
        for t in [top, main] {
            t.cell?.wraps = true
            backdrop.addSubview(t)
        }

        backdrop.addSubview(handle)           // on top, catches all clicks
        if let p = Settings.captionPlace, p.count == 3 { place = (CGFloat(p[0]), CGFloat(p[1]), CGFloat(p[2])) }
        handle.pressed = { [weak self] in
            guard let self = self else { return }
            self.hideWork?.cancel()
            NSAnimationContext.runAnimationGroup { $0.duration = 0.1; self.window.animator().alphaValue = 1 }
        }
        handle.dragged = { [weak self] origin in self?.window.setFrameOrigin(origin) }
        handle.released = { [weak self] in
            guard let self = self else { return }
            let r = self.window.frame
            self.place = (r.midX, r.minY, r.maxY)
            Settings.captionPlace = [Double(r.midX), Double(r.minY), Double(r.maxY)]
            self.layout()                     // pull back into the visible area if half outside
            self.scheduleHide()
        }
        handle.doubleClicked = { [weak self] in
            guard let self = self else { return }
            self.place = nil
            Settings.captionPlace = nil
            self.layout(animated: true)
            self.scheduleHide()
        }
        handle.hover = { [weak self] over in
            guard let self = self else { return }
            self.hovered = over
            if over { self.hideWork?.cancel() } else if !self.handle.dragging { self.scheduleHide() }
        }
    }

    /// After dragging / mouse leaving: fade out as usual, unless the assistant is thinking or working.
    func scheduleHide() {
        switch state {
        case .thinking, .working: hideWork?.cancel()
        case .speaking: hide(after: 8)
        case .listening, .sleeping: hide(after: 3)
        }
    }

    func show(state new: AssistantState, you: String, assistant: String) {
        state = new
        dot.removeAllAnimations()
        if new != .sleeping {
            let p = CABasicAnimation(keyPath: "opacity")
            p.fromValue = 1; p.toValue = 0.35
            p.duration = new.style.breath; p.autoreverses = true; p.repeatCount = .infinity
            dot.add(p, forKey: "pulse")
        }
        var topLine = you.isEmpty ? "" : "“\(you)”"
        var mainLine = !assistant.isEmpty ? assistant : new.caption
        if new == .listening && assistant.isEmpty && !you.isEmpty {
            // live text: what the user is saying right now, large; above it small "Listening …"
            topLine = new.caption
            mainLine = you
        }
        // asleep: nothing on the screen any more — gone at once
        if new == .sleeping || !Settings.captionOn { hide(after: 0, fast: true); return }
        top.stringValue = topLine
        top.isHidden = topLine.isEmpty
        main.stringValue = mainLine
        layout()
        if window.alphaValue < 1 {
            window.orderFrontRegardless()
            NSAnimationContext.runAnimationGroup { $0.duration = 0.25; window.animator().alphaValue = 1 }
        }
        switch new {
        case .thinking, .working: hideWork?.cancel()
        case .speaking: hide(after: max(12, Double(mainLine.count) / 13))   // long answers stay longer
        case .listening: hide(after: assistant.isEmpty && you.isEmpty ? 2.5 : max(7, Double(mainLine.count) / 15))
        case .sleeping: hide(after: 4)
        }
    }

    func hide(after seconds: Double, fast: Bool = false) {
        hideWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            // never pull it away from under the mouse — unless asleep (then nothing should be visible)
            guard let self = self, fast || (!self.hovered && !self.handle.dragging) else { return }
            NSAnimationContext.runAnimationGroup({ $0.duration = fast ? 0.15 : 0.4; self.window.animator().alphaValue = 0 },
                                                 completionHandler: { if self.window.alphaValue == 0 { self.window.orderOut(nil) } })
        }
        hideWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: work)
    }

    func layout(animated: Bool = false) {
        let r = window.frame
        let place = handle.dragging ? (centre: r.midX, bottom: r.minY, top: r.maxY) : self.place
        let screen = place.flatMap { p in
            NSScreen.screens.first { $0.frame.contains(NSPoint(x: p.centre, y: (p.bottom + p.top) / 2)) }
        } ?? NSScreen.main ?? NSScreen.screens[0]
        let long = main.stringValue.count > 220
        let maxText: CGFloat = min(long ? 720 : 560, screen.visibleFrame.width - 120)
        let left: CGFloat = 38, right: CGFloat = 22, vertical: CGFloat = 13, gap: CGFloat = 3
        for t in [top, main] { t.preferredMaxLayoutWidth = maxText }
        let topRaw = top.isHidden ? .zero : top.fittingSize
        // very long answers: slightly smaller font instead of cutting
        main.font = NSFont.systemFont(ofSize: 15.5, weight: .regular)
        var mainRaw = main.fittingSize
        if mainRaw.height > screen.visibleFrame.height * 0.45 {
            main.font = NSFont.systemFont(ofSize: 13, weight: .regular)
            mainRaw = main.fittingSize
        }
        let topSize = NSSize(width: min(topRaw.width, maxText), height: topRaw.height)
        let mainSize = NSSize(width: min(mainRaw.width, maxText), height: mainRaw.height)
        let width = max(topSize.width, mainSize.width) + left + right
        let contentHeight = mainSize.height + (top.isHidden ? 0 : topSize.height + gap) + vertical * 2
        let h = max(contentHeight, 44)
        let v = screen.visibleFrame
        var x = v.midX - width / 2
        var y = v.minY + 28
        if let p = place {
            x = p.centre - width / 2
            // upper half of the screen: the top edge stays (grows downwards), otherwise the bottom edge
            y = (p.bottom + p.top) / 2 > v.midY ? p.top - h : p.bottom
        }
        x = min(max(x, v.minX + 8), v.maxX - width - 8)
        y = min(max(y, v.minY + 8), v.maxY - h - 8)
        let target = NSRect(x: x, y: y, width: width, height: h)
        if animated {
            NSAnimationContext.runAnimationGroup { $0.duration = 0.3; window.animator().setFrame(target, display: true) }
        } else {
            window.setFrame(target, display: true)
        }
        backdrop.frame = NSRect(x: 0, y: 0, width: width, height: h)
        handle.frame = backdrop.bounds
        var edge = h - vertical
        if !top.isHidden {
            top.frame = NSRect(x: left, y: edge - topSize.height, width: topSize.width, height: topSize.height)
            edge -= topSize.height + gap
        }
        main.frame = NSRect(x: left, y: edge - mainSize.height, width: mainSize.width, height: mainSize.height)
        let dotY = top.isHidden ? h / 2 : main.frame.midY
        CATransaction.begin(); CATransaction.setDisableActions(true)
        dot.position = CGPoint(x: 20, y: dotY)
        CATransaction.commit()
    }
}
