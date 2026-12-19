// The controller: applies the brain's state to glow, caption and hub, and dispatches the brain's requests.

import AppKit

final class Controller: NSObject {
    var glows: [EdgeGlow] = []
    let caption = Caption()
    var state = AssistantState.sleeping
    var active = false
    var lastSeq = -1

    func buildGlows() {
        glows.forEach { $0.remove() }
        glows = NSScreen.screens.map { EdgeGlow(screen: $0) }
        let s = state
        state = .sleeping
        apply(s, you: "", assistant: "", newSeq: false)
    }

    func apply(_ new: AssistantState, you: String, assistant: String, newSeq: Bool) {
        let changed = new != state
        state = new
        glows.forEach { $0.set(Settings.glowOn ? new : .sleeping) }
        secondMouse.assistantAwake(new != .sleeping)
        if changed || newSeq { caption.show(state: new, you: you, assistant: assistant) }
        hub.stateChanged(new)
    }

    /// Hub slider: show at once. Asleep -> the edge lights up briefly as a preview.
    var previewEnd: DispatchWorkItem?
    func glowPreview() {
        guard Settings.glowOn else { return }
        previewEnd?.cancel()
        if state == .sleeping {
            glows.forEach { $0.set(.listening); $0.settingsChanged() }
            let end = DispatchWorkItem { [weak self] in
                guard let self = self else { return }
                self.glows.forEach { $0.set(Settings.glowOn ? self.state : .sleeping) }
            }
            previewEnd = end
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.5, execute: end)
        } else {
            glows.forEach { $0.settingsChanged() }
        }
    }

    /// Glow/caption switched in the hub -> apply at once.
    func displaySettingsChanged() {
        glows.forEach { $0.set(Settings.glowOn ? state : .sleeping) }
        if Settings.captionOn { caption.show(state: state, you: "", assistant: "") }
        else { caption.hide(after: 0, fast: true) }
    }

    /// The brain process ended: nothing may keep glowing as if it were alive.
    func brainGone() {
        hub.activeChanged(false)
        apply(.sleeping, you: "", assistant: "", newSeq: false)
    }

    // MARK: Messages from the brain (stdout JSON lines, docs/ARCHITECTURE.md)

    func handle(_ m: [String: Any]) {
        let id = m["id"] as? Int ?? 0
        switch m["type"] as? String {
        case "state":
            let seq = m["seq"] as? Int ?? lastSeq
            let newSeq = seq != lastSeq && lastSeq != -1
            lastSeq = seq
            active = m["active"] as? Bool ?? false
            hub.activeChanged(active)
            apply(AssistantState(status: m["status"] as? String ?? ""), you: m["you"] as? String ?? "",
                  assistant: m["assistant"] as? String ?? "", newSeq: newSeq)
        case "type_text":
            textInput.type(id: id, text: m["text"] as? String ?? "", enter: m["enter"] as? Bool ?? false,
                           click: TextInput.spot(m["click"]), allowSubmit: m["allow_submit"] as? Bool ?? false)
        case "keys":
            textInput.keys(id: id, sequence: m["sequence"] as? String ?? "", click: TextInput.spot(m["click"]),
                           allowSubmit: m["allow_submit"] as? Bool ?? false)
        case "screenshot":
            let edge = Int(Hands.number(m["max_edge"]) ?? 1280)
            let quality = Hands.number(m["quality"]) ?? 0.7
            Task {
                let (ok, text) = await camera.capture(id: id, maxEdge: edge, quality: quality)
                if !ok { Log.info("screenshot -> NO · \(text)") }
                brain.result(id, ok, text)
            }
        case "act":
            hands.act(id: id, steps: m["steps"] as? [[String: Any]] ?? [], w: Hands.number(m["w"]) ?? 0,
                      h: Hands.number(m["h"]) ?? 0, rules: m["rules"] as? [String: Any] ?? [:])
        case "draw":
            let shapes = m["shapes"] as? [[String: Any]] ?? []
            if shapes.isEmpty {
                drawing.remove(fast: false)
                brain.result(id, true, tr("Drawings removed.", "Zeichnungen weggeräumt."))
            } else {
                let (ok, text) = drawing.show(shapes, w: Hands.number(m["w"]) ?? 0, h: Hands.number(m["h"]) ?? 0)
                Log.info("draw \(shapes.count) -> \(ok ? "ok" : "NO")")
                brain.result(id, ok, text)
            }
        case "blocklist":
            blocklist.setFromBrain(m["sites"] as? [String] ?? [])
        case "cancel":
            textInput.cancel()
            drawing.remove(fast: false)
            secondMouse.hideNow()
        default:
            Log.info("unknown message from the brain: \(m["type"] ?? "?")")
        }
    }

    // MARK: Previews (no brain): cycle through all states

    func startPreview() {
        if let s = Args.fixedState {
            Log.info("preview fixed: \(s.rawValue)")
            apply(s, you: tr("open YouTube and search for lo-fi", "öffne YouTube und such nach Lofi"), assistant: "", newSeq: true)
            return
        }
        let you = tr("open YouTube and search for lo-fi", "öffne YouTube und such nach Lofi")
        let steps: [(AssistantState, String, String)] = [
            (.listening, "", ""), (.listening, you, ""), (.thinking, you, ""), (.working, you, ""),
            (.speaking, you, tr("YouTube is open, the lo-fi search is running.", "YouTube ist offen, die Lofi-Suche läuft.")),
            (.sleeping, "", ""),
        ]
        var i = 0
        func next() {
            let (s, y, a) = steps[i % steps.count]
            Log.info("preview \(s.rawValue)")
            apply(s, you: y, assistant: a, newSeq: true)
            i += 1
            DispatchQueue.main.asyncAfter(deadline: .now() + 3.5) { next() }
        }
        next()
    }
}

let controller = Controller()

/// Hotkey / menu: wake up, or stop everything and sleep (the brain decides).
func toggleAssistant(done: (() -> Void)? = nil) {
    brain.request("/toggle") { _ in done?() }
}
