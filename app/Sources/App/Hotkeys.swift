// Hotkeys: tap the right ⌥ alone = on/off, ⌥⌥⌥ = hub, ⌃⌥Space = on/off (needs no permission),
// Esc twice while busy = stop everything, real user input while the hands act = stop the hands.

import AppKit
import Carbon.HIToolbox

/// Modifier keys alone cannot be registered as hotkeys -> listen-only event tap (needs Input Monitoring or
/// Accessibility). Counts ONLY: right ⌥ down and up again within 0.5 s with no other key, modifier or click in
/// between. So ⌥ + L (@), ⌥ + E (€), ⌃⌥Space etc. are untouched.
final class RightOptionTap {
    static let keyCode: Int64 = 61                 // kVK_RightOption
    static let rightBit: UInt64 = 0x40             // NX_DEVICERALTKEYMASK
    static let leftBit: UInt64 = 0x20              // NX_DEVICELALTKEYMASK
    static let window: TimeInterval = 0.45
    var tap: CFMachPort?
    var down = false
    var spoiled = false
    var since: TimeInterval = 0
    var taps: [TimeInterval] = []
    var pending: DispatchWorkItem?
    var lastEsc: TimeInterval = 0

    /// A clean tap. 1st = on/off at once (no waiting!) · 2nd waits briefly for a 3rd · 3rd = hub (the brain undoes the
    /// 1st tap's toggle). Hub open: a tap closes it.
    func tapped() {
        let now = ProcessInfo.processInfo.systemUptime
        if hub.isOpen {
            pending?.cancel(); taps = []
            hub.close()
            return
        }
        if let last = taps.last, now - last > RightOptionTap.window { taps = [] }
        taps.append(now)
        switch taps.count {
        case 1:
            Log.info("right ⌥ tapped -> toggle")
            toggleAssistant()
        case 2:
            let work = DispatchWorkItem { [weak self] in
                Log.info("right ⌥ twice -> toggle")
                self?.taps = []
                toggleAssistant()
            }
            pending = work
            DispatchQueue.main.asyncAfter(deadline: .now() + RightOptionTap.window, execute: work)
        default:
            pending?.cancel()
            taps = []
            Log.info("right ⌥ three times -> hub")
            hub.open(undoToggle: true)
        }
    }

    func start() -> Bool {
        let kinds: [CGEventType] = [.flagsChanged, .keyDown, .leftMouseDown, .rightMouseDown, .otherMouseDown]
        let mask = kinds.reduce(CGEventMask(0)) { $0 | (CGEventMask(1) << CGEventMask($1.rawValue)) }
        guard let t = CGEvent.tapCreate(
            tap: .cgSessionEventTap, place: .tailAppendEventTap, options: .listenOnly, eventsOfInterest: mask,
            callback: { _, kind, event, info in
                if let info = info { Unmanaged<RightOptionTap>.fromOpaque(info).takeUnretainedValue().see(kind, event) }
                return Unmanaged.passUnretained(event)
            },
            userInfo: Unmanaged.passUnretained(self).toOpaque()) else { return false }
        tap = t
        CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, t, 0), .commonModes)
        CGEvent.tapEnable(tap: t, enable: true)
        return true
    }

    func see(_ kind: CGEventType, _ e: CGEvent) {
        switch kind {
        case .tapDisabledByTimeout, .tapDisabledByUserInput:
            if let t = tap { CGEvent.tapEnable(tap: t, enable: true) }
        case .flagsChanged:
            let flags = e.flags
            if e.getIntegerValueField(.keyboardEventKeycode) == RightOptionTap.keyCode {
                if flags.rawValue & RightOptionTap.rightBit != 0 {         // right ⌥ down
                    down = true
                    since = ProcessInfo.processInfo.systemUptime
                    // other modifiers already held (⌘ ⌃ ⇧ fn, left ⌥) -> not a solo tap
                    spoiled = !flags.intersection([.maskCommand, .maskControl, .maskShift, .maskSecondaryFn]).isEmpty
                        || flags.rawValue & RightOptionTap.leftBit != 0
                } else if down {                                           // right ⌥ up again
                    down = false
                    let short = ProcessInfo.processInfo.systemUptime - since < 0.5
                    if short && !spoiled && !IsSecureEventInputEnabled() {
                        DispatchQueue.main.async { self.tapped() }
                    }
                }
            } else if down {
                spoiled = true                                             // another modifier joined
            }
        default:
            if down { spoiled = true }                                     // key/click joined = a combo
            let fromUser = e.getIntegerValueField(.eventSourceUserData) != ownEventTag
            // Esc twice within 1 s while the assistant thinks/acts/speaks = stop everything.
            // While idle, Esc does nothing (Esc is needed all the time).
            if kind == .keyDown, fromUser, e.getIntegerValueField(.keyboardEventKeycode) == Int64(kVK_Escape) {
                let now = ProcessInfo.processInfo.systemUptime
                if now - lastEsc < 1.0 {
                    lastEsc = 0
                    DispatchQueue.main.async {
                        guard controller.state.isBusy || hands.active else { return }
                        Log.info("Esc Esc -> stop everything")
                        textInput.cancel()
                        drawing.remove(fast: true)
                        brain.request("/app/stop")
                    }
                } else {
                    lastEsc = now
                }
            }
            // real input from the user (without our tag) while the hands act -> stop at once. With the second mouse the
            // user may keep using their own mouse, so only key presses stop it.
            let userClicked = kind == .leftMouseDown || kind == .rightMouseDown || kind == .otherMouseDown
            if hands.active, fromUser, kind == .keyDown || (userClicked && !secondMouse.enabled) {
                hands.interruptedByUser()
            }
        }
    }
}

let rightOption = RightOptionTap()

/// ⌃⌥ + Space via Carbon RegisterEventHotKey: needs no permission and sees no other keys.
@discardableResult
func registerControlOptionSpace() -> Bool {
    var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
    InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in toggleAssistant(); return noErr }, 1, &kind, nil, nil)
    var ref: EventHotKeyRef?
    let status = RegisterEventHotKey(UInt32(kVK_Space), UInt32(optionKey | controlKey),
                                     EventHotKeyID(signature: OSType(0x4153_5354), id: 1), GetApplicationEventTarget(), 0, &ref)
    Log.info(status == noErr ? "⌃⌥ + Space active" : "⌃⌥ + Space is taken by another app (error \(status))")
    return status == noErr
}

/// Starts the right-⌥ tap if allowed; otherwise asks for Input Monitoring (⌃⌥ + Space keeps working).
@discardableResult
func startRightOptionTap() -> Bool {
    if rightOption.tap != nil { return true }
    if (AXIsProcessTrusted() || CGPreflightListenEventAccess()) && rightOption.start() {
        Log.info("right ⌥ alone = on/off, ⌥⌥⌥ = hub, Esc Esc = stop")
        return true
    }
    Log.info("right ⌥ needs Input Monitoring (System Settings → Privacy & Security). Until then: ⌃⌥ + Space.")
    return false
}
