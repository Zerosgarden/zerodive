// Hub (tap the right ⌥ three times): the conversation, type instead of talking, switches (voice, glow, captions,
// hands) and glow sliders. Esc, a click outside or ⌥ closes it.
// Note: @State does not work without Xcode (it is a macro in the SDK) -> small ObservableObjects instead.

import AppKit
import SwiftUI

let orange = Color(red: 1, green: 0.48, blue: 0.10)
let orangeLight = Color(red: 1, green: 0.71, blue: 0.40)
let orangeDeep = Color(red: 0.86, green: 0.27, blue: 0.05)

struct HubEntry: Identifiable, Equatable {
    let id: Int
    let who: String     // "user" | "assistant"
    let text: String
}

final class HubModel: ObservableObject {
    @Published var state = AssistantState.sleeping
    @Published var active = false
    @Published var history: [HubEntry] = []
    @Published var voice = true
    @Published var handsOn = true          // may the assistant see + operate the screen?
    @Published var tempo = ""
    @Published var input = ""
    @Published var glow = Settings.glowOn
    @Published var brightness = Settings.brightness
    @Published var motion = Settings.motion
    @Published var pulse = Settings.pulse
    @Published var caption = Settings.captionOn
    @Published var secondMouse = Settings.secondMouse
    @Published var reachable = true
}

/// Small state for single views (@State does not work without Xcode).
final class Flag: ObservableObject {
    @Published var on = false
}

struct HubActions {
    let send: () -> Void
    let listen: () -> Void
    let toggle: (String, Bool) -> Void
    let slider: (String, Double) -> Void
    let close: () -> Void
}

struct FrostedGlass: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = .hudWindow
        v.blendingMode = .behindWindow
        v.state = .active
        v.appearance = NSAppearance(named: .darkAqua)   // always dark, also in front of bright windows
        return v
    }
    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {}
}

/// The assistant's orb: glows and breathes while awake (in the rhythm of its state).
struct Orb: View {
    let state: AssistantState
    @StateObject private var breath = Flag()
    var body: some View {
        let awake = state != .sleeping
        let pulse = breath.on
        ZStack {
            Circle()
                .fill(orange.opacity(awake ? 0.7 : 0.2))
                .frame(width: 46, height: 46)
                .blur(radius: 12)
                .scaleEffect(pulse && awake ? 1.3 : 1.0)
            Circle()
                .fill(RadialGradient(colors: [Color(red: 1, green: 0.94, blue: 0.82), orangeLight, orange, orangeDeep],
                                     center: UnitPoint(x: 0.36, y: 0.30), startRadius: 1, endRadius: 28))
                .frame(width: 42, height: 42)
                .saturation(awake ? 1 : 0.3)
                .opacity(awake ? 1 : 0.75)
                .scaleEffect(pulse && awake ? 1.05 : 1)
        }
        .frame(width: 60, height: 60)
        .onAppear {
            guard awake else { return }
            withAnimation(.easeInOut(duration: state.style.breath).repeatForever(autoreverses: true)) { breath.on = true }
        }
    }
}

/// A slider row (glow: brightness, motion, pulse)
struct SliderRow: View {
    let title: String
    let symbol: String
    let value: Double
    let range: ClosedRange<Double>
    let enabled: Bool
    let change: (Double) -> Void
    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(orangeLight)
                .frame(width: 18)
            Text(title)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(Color.white.opacity(0.78))
                .frame(width: 86, alignment: .leading)
            Slider(value: Binding(get: { value }, set: { change($0) }), in: range)
                .controlSize(.small)
            Text("\(Int((value * 100).rounded())) %")
                .font(.system(size: 11.5).monospacedDigit())
                .foregroundStyle(Color.white.opacity(0.5))
                .frame(width: 44, alignment: .trailing)
        }
        .opacity(enabled ? 1 : 0.35)
        .disabled(!enabled)
    }
}

struct RoundSwitch: View {
    let title: String
    let symbol: String
    let on: Bool
    var enabled = true
    let action: () -> Void
    @StateObject private var hover = Flag()
    var body: some View {
        let over = hover.on
        Button(action: action) {
            VStack(spacing: 7) {
                ZStack {
                    Circle().fill(on ? AnyShapeStyle(LinearGradient(colors: [orangeLight, orange], startPoint: .top, endPoint: .bottom))
                                     : AnyShapeStyle(Color.white.opacity(over && enabled ? 0.15 : 0.08)))
                    Image(systemName: symbol)
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(on ? Color.black.opacity(0.75) : Color.white.opacity(0.65))
                }
                .frame(width: 40, height: 40)
                .shadow(color: on ? orange.opacity(0.5) : .clear, radius: 9)
                Text(title)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(Color.white.opacity(on ? 0.9 : 0.5))
            }
            .frame(maxWidth: .infinity)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .onHover { hover.on = $0 }
    }
}

func hubStatusText(_ s: AssistantState) -> String {
    switch s {
    case .sleeping: return tr("Asleep · tap the right ⌥ to talk", "Schläft · rechte ⌥ antippen zum Reden")
    default: return s.caption
    }
}

struct HubView: View {
    @ObservedObject var m: HubModel
    let actions: HubActions
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // ---- head: orb, name, state, listen button
            HStack(spacing: 10) {
                Orb(state: m.state).id(m.state)
                VStack(alignment: .leading, spacing: 2) {
                    Text(Product.name)
                        .font(.system(size: 22, weight: .semibold, design: .rounded))
                        .foregroundStyle(Color.white)
                    Text(m.reachable ? hubStatusText(m.state)
                         : brain.failed ? tr("\(Product.name) could not start – see the logs (menu bar)",
                                             "\(Product.name) startet nicht – siehe Protokoll (Menüleiste)")
                         : tr("\(Product.name) is not responding right now", "\(Product.name) antwortet gerade nicht"))
                        .font(.system(size: 13))
                        .foregroundStyle(Color.white.opacity(0.58))
                }
                Spacer()
                Button(action: actions.listen) {
                    HStack(spacing: 7) {
                        Image(systemName: m.active ? "waveform" : "mic.fill").font(.system(size: 13, weight: .semibold))
                        Text(m.active ? tr("Listening", "Hört zu") : tr("Listen", "Zuhören")).font(.system(size: 13.5, weight: .semibold))
                    }
                    .padding(.horizontal, 16)
                    .frame(height: 36)
                    .foregroundStyle(m.active ? Color.black.opacity(0.78) : Color.white)
                    .background(Capsule().fill(m.active
                        ? AnyShapeStyle(LinearGradient(colors: [orangeLight, orange], startPoint: .top, endPoint: .bottom))
                        : AnyShapeStyle(Color.white.opacity(0.10))))
                    .shadow(color: m.active ? orange.opacity(0.45) : .clear, radius: 10)
                }
                .buttonStyle(.plain)
            }
            .padding(.leading, 12)
            .padding(.trailing, 20)
            .padding(.top, 12)
            .padding(.bottom, 10)

            // ---- type instead of talking
            HStack(spacing: 10) {
                Image(systemName: "keyboard")
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(orangeLight)
                TextField("", text: $m.input, prompt: Text(tr("Type to \(Product.name) …", "Schreib \(Product.name) etwas …"))
                    .foregroundColor(Color.white.opacity(0.36)))
                    .textFieldStyle(.plain)
                    .font(.system(size: 15.5))
                    .foregroundStyle(Color.white)
                    .focused($focused)
                    .onSubmit { actions.send() }
                if !m.input.isEmpty {
                    Image(systemName: "return")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(Color.white.opacity(0.45))
                }
            }
            .padding(.horizontal, 15)
            .frame(height: 48)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.white.opacity(0.07)))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(focused ? orange.opacity(0.7) : Color.white.opacity(0.07), lineWidth: 1))
            .padding(.horizontal, 18)

            // ---- conversation
            ScrollViewReader { proxy in
                ScrollView {
                    if m.history.isEmpty {
                        Text(tr("Your conversation appears here.\nType above – or tap the right ⌥ and talk.",
                                "Hier steht euer Gespräch.\nOben etwas eintippen – oder rechte ⌥ antippen und sprechen."))
                            .multilineTextAlignment(.center)
                            .font(.system(size: 13))
                            .foregroundStyle(Color.white.opacity(0.36))
                            .frame(maxWidth: .infinity)
                            .padding(.top, 92)
                    } else {
                        LazyVStack(alignment: .leading, spacing: 15) {
                            ForEach(m.history) { e in
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(e.who == "user" ? tr("You", "Du") : Product.name)
                                        .font(.system(size: 11, weight: .semibold))
                                        .foregroundStyle(e.who == "user" ? Color.white.opacity(0.42) : orangeLight)
                                    Text(e.text)
                                        .font(.system(size: 14))
                                        .foregroundStyle(Color.white.opacity(e.who == "user" ? 0.75 : 0.95))
                                        .fixedSize(horizontal: false, vertical: true)
                                        .textSelection(.enabled)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .id(e.id)
                            }
                            Color.clear.frame(height: 8).id(Hub.end)   // anchor: newest stays above the fade
                        }
                        .padding(.horizontal, 24)
                        .padding(.top, 16)
                    }
                }
                .scrollIndicators(.never)
                .frame(height: 270)
                .mask(LinearGradient(stops: [.init(color: .clear, location: 0), .init(color: .black, location: 0.09),
                                             .init(color: .black, location: 0.93), .init(color: .clear, location: 1)],
                                     startPoint: .top, endPoint: .bottom))
                .padding(.top, 6)
                .onAppear { if !m.history.isEmpty { proxy.scrollTo(Hub.end, anchor: .bottom) } }
                .onChange(of: m.history.last?.id) {
                    if !m.history.isEmpty { withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(Hub.end, anchor: .bottom) } }
                }
            }

            Rectangle().fill(Color.white.opacity(0.06)).frame(height: 1).padding(.horizontal, 20)

            // ---- switches
            HStack(spacing: 0) {
                RoundSwitch(title: m.voice ? tr("Voice on", "Stimme an") : tr("Voice off", "Stimme aus"),
                            symbol: m.voice ? "speaker.wave.2.fill" : "speaker.slash.fill", on: m.voice) {
                    actions.toggle("voice", !m.voice)
                }
                RoundSwitch(title: tr("Glow", "Leuchtrand"), symbol: "sparkles", on: m.glow) {
                    actions.toggle("glow", !m.glow)
                }
                RoundSwitch(title: tr("Captions", "Untertitel"), symbol: "captions.bubble.fill", on: m.caption) {
                    actions.toggle("caption", !m.caption)
                }
                RoundSwitch(title: m.handsOn ? tr("Hands on", "Hände an") : tr("Hands off", "Hände aus"),
                            symbol: "hand.point.up.left.fill", on: m.handsOn) {
                    actions.toggle("hands", !m.handsOn)
                }
                RoundSwitch(title: tr("Second mouse", "Zweite Maus"), symbol: "cursorarrow.rays", on: m.secondMouse,
                            enabled: m.handsOn) {
                    actions.toggle("secondMouse", !m.secondMouse)
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 16)

            // ---- glow sliders
            VStack(spacing: 7) {
                SliderRow(title: tr("Brightness", "Helligkeit"), symbol: "sun.max.fill", value: m.brightness, range: 0.1...1.5,
                          enabled: m.glow) { actions.slider("brightness", $0) }
                SliderRow(title: tr("Motion", "Bewegung"), symbol: "arrow.triangle.2.circlepath", value: m.motion, range: 0...2,
                          enabled: m.glow) { actions.slider("motion", $0) }
                SliderRow(title: tr("Pulse", "Pulsen"), symbol: "waveform.path.ecg", value: m.pulse, range: 0...2,
                          enabled: m.glow) { actions.slider("pulse", $0) }
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 12)

            // ---- footer
            HStack {
                Text(m.tempo)
                Spacer()
                Text(tr("⌥ on/off    ⌥⌥⌥ hub    esc closes", "⌥ an/aus    ⌥⌥⌥ Hub    esc schließt"))
            }
            .font(.system(size: 11))
            .foregroundStyle(Color.white.opacity(0.36))
            .padding(.horizontal, 22)
            .padding(.bottom, 14)
        }
        .frame(width: 600)
        .background(ZStack {
            FrostedGlass()
            Color.black.opacity(0.42)                      // contrast: white text readable on bright pages too
            RadialGradient(colors: [orange.opacity(0.22), .clear], center: UnitPoint(x: 0.08, y: 0.0),
                           startRadius: 0, endRadius: 340)
        })
        .tint(orange)
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 24, style: .continuous).stroke(orange.opacity(0.30), lineWidth: 1))
        .onExitCommand { actions.close() }
        .onAppear { DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { focused = true } }
    }
}

/// Panel that gets keyboard focus without switching the front app (like Spotlight).
final class HubPanel: NSPanel {
    var onEsc: (() -> Void)?
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func cancelOperation(_ sender: Any?) { onEsc?() }
}

final class Hub: NSObject, NSWindowDelegate {
    static let end = Int.min   // scroll anchor at the end of the conversation
    let m = HubModel()
    var panel: HubPanel?
    var timer: Timer?
    var voiceSwitched = Date.distantPast
    var handsSwitched = Date.distantPast
    var isOpen: Bool { panel != nil }

    func stateChanged(_ s: AssistantState) {
        if m.state != s { m.state = s }
        // the assistant is about to operate the screen: get out of the way (it would click on the hub otherwise)
        if s == .working && isOpen { close() }
    }

    func activeChanged(_ a: Bool) {
        if m.active != a { m.active = a }
    }

    /// Run `work` – after closing the hub first if it is open (it would keep the focus / cover the target).
    func closeThen(_ work: @escaping () -> Void) {
        if isOpen {
            DispatchQueue.main.async {
                self.close()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { work() }
            }
        } else {
            work()
        }
    }

    func open(undoToggle: Bool) {
        if let p = panel { p.makeKeyAndOrderFront(nil); return }
        m.glow = Settings.glowOn
        m.caption = Settings.captionOn
        m.secondMouse = Settings.secondMouse
        m.brightness = Settings.brightness
        m.motion = Settings.motion
        m.pulse = Settings.pulse
        m.state = controller.state
        if Args.hubPreview {
            m.reachable = true
            m.active = true
            m.state = .listening
            m.tempo = tr("Last answer: first sentence after 1.3 s", "Letzte Antwort: erster Satz nach 1,3 s")
            m.history = [HubEntry(id: 1, who: "user", text: tr("Open YouTube and search for lo-fi.", "Öffne YouTube und such nach Lofi.")),
                         HubEntry(id: 2, who: "assistant", text: tr("YouTube is open, the lo-fi search is running.",
                                                                     "YouTube ist offen, die Lofi-Suche läuft.")),
                         HubEntry(id: 3, who: "user", text: tr("What time is it in Tokyo?", "Wie spät ist es in Tokio?")),
                         HubEntry(id: 4, who: "assistant", text: tr("In Tokyo it is 5:42 in the morning.", "In Tokio ist es 5:42 Uhr morgens."))]
        } else {
            load(undoToggle ? "/hub/open" : "/hub")
        }

        let p = HubPanel(contentRect: NSRect(x: 0, y: 0, width: 600, height: 500),
                         styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.level = .floating
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        p.sharingType = Args.share ? .readOnly : .none
        p.appearance = NSAppearance(named: .darkAqua)
        p.isReleasedWhenClosed = false
        p.hidesOnDeactivate = false
        p.isMovableByWindowBackground = true
        p.delegate = self
        p.onEsc = { [weak self] in self?.close() }

        let actions = HubActions(
            send: { [weak self] in self?.send() },
            listen: { [weak self] in toggleAssistant { self?.load("/hub") } },
            toggle: { [weak self] name, value in self?.toggle(name, value) },
            slider: { [weak self] name, value in self?.slider(name, value) },
            close: { [weak self] in self?.close() })
        let view = NSHostingView(rootView: HubView(m: m, actions: actions))
        let size = view.fittingSize
        view.frame = NSRect(origin: .zero, size: size)
        p.contentView = view
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main ?? NSScreen.screens[0]
        let v = screen.visibleFrame
        p.setFrame(NSRect(x: (v.midX - size.width / 2).rounded(), y: (v.minY + v.height * 0.56 - size.height / 2).rounded(),
                          width: size.width, height: size.height), display: true)
        p.alphaValue = 0
        panel = p
        p.makeKeyAndOrderFront(nil)
        NSAnimationContext.runAnimationGroup { $0.duration = 0.14; p.animator().alphaValue = 1 }
        // while the hub is open: reload the conversation (only then – closed it costs nothing)
        if !Args.hubPreview {
            let t = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in self?.load("/hub") }
            RunLoop.main.add(t, forMode: .common)
            timer = t
        }
        Log.info("hub open")
    }

    func close() {
        guard let p = panel else { return }
        panel = nil
        timer?.invalidate()
        timer = nil
        p.delegate = nil
        NSAnimationContext.runAnimationGroup({ $0.duration = 0.12; p.animator().alphaValue = 0 },
                                             completionHandler: { p.orderOut(nil); p.contentView = nil })
        Log.info("hub closed")
    }

    /// click next to the hub (another window becomes active) -> close
    func windowDidResignKey(_ notification: Notification) {
        if !Args.hubPreview { close() }
    }

    func load(_ path: String) {
        brain.request(path, timeout: 2) { [weak self] j in self?.apply(j) }
    }

    func apply(_ j: [String: Any]?) {
        guard let j = j, j["error"] == nil else { m.reachable = false; return }
        m.reachable = true
        activeChanged(j["active"] as? Bool ?? false)
        let s = AssistantState(status: j["status"] as? String ?? "")
        if m.state != s { m.state = s }
        if let v = j["voice"] as? Bool, v != m.voice, Date().timeIntervalSince(voiceSwitched) > 1.5 { m.voice = v }
        if let h = j["hands"] as? Bool, h != m.handsOn, Date().timeIntervalSince(handsSwitched) > 1.5 { m.handsOn = h }
        if let t = j["tempo"] as? String, t != m.tempo { m.tempo = t }
        if let list = j["history"] as? [[String: Any]] {
            let new = list.compactMap { e -> HubEntry? in
                guard let nr = e["nr"] as? Int, let who = e["who"] as? String, let t = e["text"] as? String else { return nil }
                return HubEntry(id: nr, who: who, text: t)
            }
            // keep just-typed entries (no number yet) until the brain lists them itself
            let waiting = m.history.filter { e in e.id < 0 && !new.contains(where: { n in n.who == "user" && n.text == e.text }) }
            let all = new + waiting
            if all != m.history { m.history = all }
        }
    }

    func send() {
        let text = m.input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        m.input = ""
        m.history.append(HubEntry(id: -(m.history.count + 1), who: "user", text: text))
        brain.request("/hub/say", ["text": text]) { [weak self] j in self?.apply(j) }
    }

    func slider(_ name: String, _ raw: Double) {
        let value = (raw * 20).rounded() / 20          // in 5 % steps
        switch name {
        case "brightness": Settings.brightness = value; m.brightness = value
        case "motion": Settings.motion = value; m.motion = value
        case "pulse": Settings.pulse = value; m.pulse = value
        default: return
        }
        controller.glowPreview()
    }

    func toggle(_ name: String, _ value: Bool) {
        switch name {
        case "glow":
            Settings.glowOn = value
            m.glow = value
            controller.displaySettingsChanged()
        case "caption":
            Settings.captionOn = value
            m.caption = value
            controller.displaySettingsChanged()
        case "secondMouse":
            Settings.secondMouse = value
            m.secondMouse = value
            if !value { secondMouse.hideNow() }
        default:   // voice, hands live in the brain
            if name == "voice" { m.voice = value; voiceSwitched = Date() }
            if name == "hands" { m.handsOn = value; handsSwitched = Date() }
            brain.request("/hub/setting", ["name": name, "value": value ? "1" : "0"]) { [weak self] j in self?.apply(j) }
        }
    }
}

let hub = Hub()
