// Onboarding + settings window: language (on-device speech model, downloads itself with progress), voice,
// Anthropic API key (Keychain), permissions with live status, blocked sites, glow sliders.

import AppKit
import AVFoundation
import Speech
import SwiftUI

struct LanguageItem: Identifiable, Equatable {
    let id: String
    let name: String
    var installed: Bool
}

final class SettingsModel: ObservableObject {
    @Published var onboarding = false
    @Published var language = Settings.language
    @Published var languages: [LanguageItem] = []
    @Published var loadingLanguages = true
    @Published var installing = false
    @Published var progress = 0.0
    @Published var installMessage = ""
    @Published var voice = Settings.voice
    @Published var apiKey = ""
    @Published var hasKey = Keychain.apiKey != nil
    @Published var keyMessage = ""
    @Published var mic = false
    @Published var micAsked = false
    @Published var screen = false
    @Published var accessibility = false
    @Published var input = false
    @Published var blockedText = Settings.blockedSites.joined(separator: "\n")
    /// Entries the blocklist cannot use (shown as a warning): no dot and shorter than 3 letters, or not a host name
    var rejectedSites: [String] {
        Blocklist.entries(blockedText.split(whereSeparator: { $0 == "\n" || $0 == "," }).map(String.init)).rejected
    }
    @Published var secondMouse = Settings.secondMouse
    @Published var brightness = Settings.brightness
    @Published var motion = Settings.motion
    @Published var pulse = Settings.pulse

    var selectedInstalled: Bool { languages.first { $0.id == language }?.installed ?? false }

    func refreshPermissions() {
        let m = AVCaptureDevice.authorizationStatus(for: .audio)
        mic = m == .authorized
        micAsked = m != .notDetermined
        screen = CGPreflightScreenCaptureAccess()
        accessibility = AXIsProcessTrusted()
        input = CGPreflightListenEventAccess()
        if accessibility || input { startRightOptionTap() }
    }

    func loadLanguages() {
        loadingLanguages = true
        Task {
            let supported = await SpeechTranscriber.supportedLocales
            let installed = Set(await SpeechTranscriber.installedLocales.map { $0.identifier(.bcp47) })
            let display = Locale(identifier: Settings.language)
            let items = supported.map { l -> LanguageItem in
                let id = l.identifier(.bcp47)
                return LanguageItem(id: id, name: display.localizedString(forIdentifier: id) ?? id, installed: installed.contains(id))
            }.sorted { $0.name < $1.name }
            await MainActor.run {
                self.languages = items
                self.loadingLanguages = false
                if !items.contains(where: { $0.id == self.language }),
                   let match = items.first(where: { $0.id.hasPrefix(Voices.primary(self.language)) }) {
                    self.language = match.id
                }
            }
        }
    }

    /// Downloads the on-device speech model for the selected language (Apple, a few hundred MB, once).
    func installLanguage() {
        guard !installing else { return }
        installing = true
        progress = 0
        installMessage = tr("Downloading the speech model …", "Sprachpaket wird geladen …")
        let id = language
        Task {
            do {
                guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: id)) else {
                    throw NSError(domain: "Language", code: 1, userInfo: [NSLocalizedDescriptionKey: "unsupported: \(id)"])
                }
                let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [], attributeOptions: [])
                if await AssetInventory.status(forModules: [transcriber]) != .installed {
                    _ = try? await AssetInventory.reserve(locale: locale)
                    if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                        let p = request.progress
                        let poll = Task { @MainActor in
                            while !Task.isCancelled {
                                self.progress = p.fractionCompleted
                                try? await Task.sleep(nanoseconds: 200_000_000)
                            }
                        }
                        defer { poll.cancel() }
                        try await request.downloadAndInstall()
                    }
                }
                await MainActor.run {
                    self.installing = false
                    self.progress = 1
                    self.installMessage = tr("Speech model installed.", "Sprachpaket ist installiert.")
                    if let i = self.languages.firstIndex(where: { $0.id == id }) { self.languages[i].installed = true }
                }
            } catch {
                await MainActor.run {
                    self.installing = false
                    self.installMessage = tr("Download failed: ", "Laden ging nicht: ") + error.localizedDescription
                }
            }
        }
    }

    func saveKey() {
        if Keychain.save(apiKey) {
            hasKey = Keychain.apiKey != nil
            keyMessage = apiKey.trimmingCharacters(in: .whitespaces).isEmpty ? tr("Key removed.", "Schlüssel entfernt.")
                : tr("Saved in your Keychain.", "Im Schlüsselbund gespeichert.")
            apiKey = ""
        } else {
            keyMessage = tr("Could not save the key.", "Schlüssel ließ sich nicht speichern.")
        }
    }

    /// Writes everything; restarts the brain if something it uses changed.
    func apply() {
        var restart = false
        if language != Settings.language { Settings.language = language; restart = true }
        if !Voices.choices(for: language).contains(where: { $0.id == voice }) && voice != Voices.system {
            voice = Voices.defaultVoice(for: language)
        }
        if voice != Settings.voice { Settings.voice = voice; restart = true }
        let sites = blockedText.split(whereSeparator: { $0 == "\n" || $0 == "," }).map {
            $0.trimmingCharacters(in: .whitespaces).lowercased() }.filter { !$0.isEmpty }
        if sites != Settings.blockedSites { Settings.blockedSites = sites; blocklist.setFromSettings(sites); restart = true }
        if !apiKey.trimmingCharacters(in: .whitespaces).isEmpty { saveKey(); restart = true }
        if keyChanged { keyChanged = false; restart = true }
        Settings.onboardingDone = true
        onboarding = false
        if restart && !Args.noBrain { brain.restart() }
    }
    var keyChanged = false
}

struct NumberedSection<Content: View>: View {
    let number: String
    let title: String
    let content: Content
    init(_ number: String, _ title: String, @ViewBuilder content: () -> Content) {
        self.number = number; self.title = title; self.content = content()
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Text(number)
                    .font(.system(size: 12, weight: .bold, design: .rounded))
                    .foregroundStyle(Color.black.opacity(0.8))
                    .frame(width: 22, height: 22)
                    .background(Circle().fill(LinearGradient(colors: [orangeLight, orange], startPoint: .top, endPoint: .bottom)))
                Text(title).font(.system(size: 15, weight: .semibold))
            }
            content.padding(.leading, 32)
        }
        .padding(.vertical, 6)
    }
}

struct PermissionRow: View {
    let title: String
    let why: String
    let granted: Bool
    let request: () -> Void
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: granted ? "checkmark.circle.fill" : "circle.dashed")
                .foregroundStyle(granted ? Color.green : Color.secondary)
                .font(.system(size: 15))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 13, weight: .medium))
                Text(why).font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
            if !granted {
                Button(tr("Allow …", "Erlauben …"), action: request).controlSize(.small)
            }
        }
    }
}

struct SettingsView: View {
    @ObservedObject var m: SettingsModel
    let done: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if m.onboarding {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(tr("Welcome to \(Product.name)", "Willkommen bei \(Product.name)"))
                                .font(.system(size: 24, weight: .semibold, design: .rounded))
                            Text(tr("A voice assistant that sees your screen and can click and type for you. Four short steps, then "
                                    + "tap the right ⌥ key and talk.",
                                    "Ein Sprachassistent, der deinen Bildschirm sieht und für dich klicken und tippen kann. Vier kurze "
                                    + "Schritte, dann die rechte ⌥-Taste antippen und sprechen."))
                                .font(.system(size: 13)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                            Text(tr("What leaves your Mac: what you say is recognized on your Mac and sent as text to Anthropic's "
                                    + "Claude API. A screenshot is sent along only when a request needs the screen. Spoken answers "
                                    + "are sent as text to Microsoft's online voice – choose “System voice” to keep them on your Mac.",
                                    "Was deinen Mac verlässt: Was du sagst, wird auf deinem Mac erkannt und als Text an Anthropics "
                                    + "Claude-API geschickt. Ein Bildschirmfoto geht nur mit, wenn eine Bitte den Bildschirm braucht. "
                                    + "Gesprochene Antworten gehen als Text an Microsofts Online-Stimme – mit „Mac-Stimme“ bleiben "
                                    + "sie auf deinem Mac."))
                                .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                                .padding(.top, 4)
                        }
                        .padding(.bottom, 4)
                    }

                    NumberedSection("1", tr("Language and voice", "Sprache und Stimme")) {
                        HStack {
                            Picker(tr("Language", "Sprache"), selection: $m.language) {
                                ForEach(m.languages) { l in
                                    Text(l.name + (l.installed ? "" : tr("  (download)", "  (laden)"))).tag(l.id)
                                }
                                if m.languages.isEmpty { Text(m.language).tag(m.language) }
                            }
                            .frame(maxWidth: 320)
                            if m.loadingLanguages { ProgressView().controlSize(.small) }
                        }
                        if !m.loadingLanguages && !m.selectedInstalled {
                            HStack(spacing: 10) {
                                Button(tr("Download speech model", "Sprachpaket laden")) { m.installLanguage() }
                                    .disabled(m.installing)
                                if m.installing { ProgressView(value: m.progress).frame(width: 160) }
                            }
                            Text(tr("Speech recognition runs on your Mac. Apple's model for this language is downloaded once.",
                                    "Die Spracherkennung läuft auf deinem Mac. Apples Sprachpaket wird dafür einmal geladen."))
                                .font(.system(size: 11.5)).foregroundStyle(.secondary)
                        }
                        if !m.installMessage.isEmpty { Text(m.installMessage).font(.system(size: 11.5)).foregroundStyle(.secondary) }
                        Picker(tr("Voice", "Stimme"), selection: $m.voice) {
                            ForEach(Voices.choices(for: m.language), id: \.id) { v in Text(v.name).tag(v.id) }
                            Text(tr("System voice (offline)", "Mac-Stimme (offline)")).tag(Voices.system)
                        }
                        .frame(maxWidth: 320)
                        Text(m.voice == Voices.system
                             ? tr("The Mac's own voice: answers never leave your Mac.", "Die Mac-eigene Stimme: Antworten verlassen deinen Mac nicht.")
                             : tr("Online voice: each answer is sent as text to Microsoft's speech service.",
                                  "Online-Stimme: jede Antwort geht als Text an Microsofts Sprachdienst."))
                            .font(.system(size: 11)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
                    }

                    NumberedSection("2", tr("Anthropic API key", "Anthropic-API-Schlüssel")) {
                        HStack {
                            SecureField(m.hasKey ? tr("A key is saved – paste a new one to replace it", "Schlüssel ist gespeichert – neuen einfügen zum Ersetzen")
                                                 : "sk-ant-…", text: $m.apiKey)
                                .textFieldStyle(.roundedBorder)
                            Button(tr("Save", "Speichern")) { m.saveKey(); m.keyChanged = true }
                                .disabled(m.apiKey.trimmingCharacters(in: .whitespaces).isEmpty)
                        }
                        Text(tr("Create a key at console.anthropic.com → API Keys. It is stored only in your Mac's Keychain.",
                                "Einen Schlüssel bekommst du auf console.anthropic.com → API Keys. Er liegt nur im Schlüsselbund deines Macs."))
                            .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        Text(tr("Amazon Bedrock or Google Vertex AI instead? Start the app with CLAUDE_CODE_USE_BEDROCK=1 or CLAUDE_CODE_USE_VERTEX=1 and your cloud credentials.",
                                "Lieber Amazon Bedrock oder Google Vertex AI? App mit CLAUDE_CODE_USE_BEDROCK=1 bzw. CLAUDE_CODE_USE_VERTEX=1 und deinen Cloud-Zugangsdaten starten."))
                            .font(.system(size: 11)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
                        if !m.keyMessage.isEmpty { Text(m.keyMessage).font(.system(size: 11.5)).foregroundStyle(.secondary) }
                    }

                    NumberedSection("3", tr("Permissions", "Erlaubnisse")) {
                        PermissionRow(title: tr("Microphone", "Mikrofon"),
                                      why: tr("To hear you. Speech is recognized on your Mac.", "Damit er dich hört. Erkannt wird auf deinem Mac."),
                                      granted: m.mic) { Permissions.requestMicrophone { m.refreshPermissions() } }
                        PermissionRow(title: tr("Screen Recording", "Bildschirmaufnahme"),
                                      why: tr("A screenshot only when you ask for something on the screen – never continuously.",
                                              "Ein Bildschirmfoto nur, wenn du etwas am Bildschirm willst – nie dauernd."),
                                      granted: m.screen) { Permissions.requestScreen() }
                        PermissionRow(title: tr("Accessibility", "Bedienungshilfen"),
                                      why: tr("To click and type, and to check what is under a click (never buy/pay buttons, never password fields).",
                                              "Zum Klicken und Tippen, und um zu prüfen, was unter einem Klick liegt (nie Kaufen-Knöpfe, nie Passwortfelder)."),
                                      granted: m.accessibility) { Permissions.requestAccessibility() }
                        PermissionRow(title: tr("Input Monitoring", "Eingabeüberwachung"),
                                      why: tr("For the right ⌥ key and Esc Esc. Without it: ⌃⌥ + Space.",
                                              "Für die rechte ⌥-Taste und Esc Esc. Ohne: ⌃⌥ + Leertaste."),
                                      granted: m.input) { Permissions.requestInputMonitoring() }
                    }

                    NumberedSection("4", tr("Blocked sites", "Gesperrte Seiten")) {
                        Text(tr("One per line. \(Product.name) never clicks or types on these sites (e.g. your bank or broker).",
                                "Eine pro Zeile. Auf diesen Seiten klickt und tippt \(Product.name) nie (z. B. deine Bank oder dein Broker)."))
                            .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        TextEditor(text: $m.blockedText)
                            .font(.system(size: 12.5, design: .monospaced))
                            .frame(height: 70)
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.3)))
                        if !m.rejectedSites.isEmpty {
                            Text(tr("Ignored (use a domain like bank.example, or a word with at least 3 letters): ",
                                    "Wird ignoriert (eine Domain wie bank.example oder ein Wort mit mindestens 3 Buchstaben): ")
                                 + m.rejectedSites.joined(separator: ", "))
                                .font(.system(size: 11.5)).foregroundStyle(Color.orange).fixedSize(horizontal: false, vertical: true)
                        }
                        Text(tr("Always on: never presses buy/pay buttons; sends, deletes or signs in only when you say so yourself.",
                                "Immer an: drückt nie Kaufen-/Bezahlen-Knöpfe; sendet, löscht oder meldet an nur, wenn du es selbst sagst."))
                            .font(.system(size: 11)).foregroundStyle(.tertiary).fixedSize(horizontal: false, vertical: true)
                    }

                    NumberedSection("5", tr("Second mouse", "Zweite Maus")) {
                        Toggle(isOn: Binding(get: { m.secondMouse }, set: { v in m.secondMouse = v; Settings.secondMouse = v; secondMouse.settingChanged() })) {
                            Text(tr("Act with its own orange pointer – your mouse stays yours",
                                    "Mit eigenem orangem Zeiger arbeiten – deine Maus bleibt deine"))
                        }
                        Text(tr("Buttons, links and text fields are operated through Accessibility, so you can keep using your mouse. "
                                + "Only dragging, hovering and double clicks on non-buttons borrow your real mouse for a moment and put it back. "
                                + "Off: every click uses your real mouse.",
                                "Knöpfe, Links und Textfelder bedient er über die Bedienungshilfen, du kannst deine Maus weiter benutzen. "
                                + "Nur Ziehen, Darüberfahren und Doppelklicks auf Nicht-Knöpfe leihen sich kurz deine echte Maus und geben sie sofort zurück. "
                                + "Aus: jeder Klick mit deiner echten Maus."))
                            .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }

                    NumberedSection("6", tr("Glow", "Leuchtrand")) {
                        SettingsSlider(title: tr("Brightness", "Helligkeit"), value: $m.brightness, range: 0.1...1.5) { Settings.brightness = $0 }
                        SettingsSlider(title: tr("Motion", "Bewegung"), value: $m.motion, range: 0...2) { Settings.motion = $0 }
                        SettingsSlider(title: tr("Pulse", "Pulsen"), value: $m.pulse, range: 0...2) { Settings.pulse = $0 }
                    }
                }
                .padding(.horizontal, 26)
                .padding(.vertical, 20)
            }
            Divider()
            HStack {
                Text(tr("⌥ talk · ⌥⌥⌥ hub · Esc Esc stops", "⌥ reden · ⌥⌥⌥ Hub · Esc Esc stoppt"))
                    .font(.system(size: 11.5)).foregroundStyle(.secondary)
                Spacer()
                Button(m.onboarding ? tr("Start", "Los geht's") : tr("Done", "Fertig")) { m.apply(); done() }
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 12)
        }
        .frame(width: 600, height: 700)
        .tint(orange)
    }
}

struct SettingsSlider: View {
    let title: String
    @Binding var value: Double
    let range: ClosedRange<Double>
    let save: (Double) -> Void
    var body: some View {
        HStack {
            Text(title).frame(width: 90, alignment: .leading)
            Slider(value: Binding(get: { value }, set: { v in
                let r = (v * 20).rounded() / 20
                value = r
                save(r)
                controller.glowPreview()
            }), in: range)
            Text("\(Int((value * 100).rounded())) %").font(.system(size: 11.5).monospacedDigit()).frame(width: 44, alignment: .trailing)
        }
    }
}

enum Permissions {
    static func requestMicrophone(_ done: @escaping () -> Void) {
        if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { _ in DispatchQueue.main.async { done() } }
        } else {
            openPane("Privacy_Microphone")
        }
    }
    static func requestScreen() {
        if !CGRequestScreenCaptureAccess() { openPane("Privacy_ScreenCapture") }
    }
    static func requestAccessibility() {
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        if !AXIsProcessTrustedWithOptions(opts) { openPane("Privacy_Accessibility") }
    }
    static func requestInputMonitoring() {
        if !CGRequestListenEventAccess() { openPane("Privacy_ListenEvent") }
    }
    static func openPane(_ anchor: String) {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(anchor)") {
            NSWorkspace.shared.open(url)
        }
    }
    static var allGranted: Bool {
        AVCaptureDevice.authorizationStatus(for: .audio) == .authorized && CGPreflightScreenCaptureAccess()
            && AXIsProcessTrusted()
    }
}

final class SettingsWindow: NSObject, NSWindowDelegate {
    let m = SettingsModel()
    var window: NSWindow?
    var timer: Timer?

    func show(onboarding: Bool) {
        m.onboarding = onboarding
        m.language = Settings.language
        m.voice = Settings.voice
        m.hasKey = Keychain.apiKey != nil
        m.blockedText = Settings.blockedSites.joined(separator: "\n")
        m.refreshPermissions()
        m.loadLanguages()
        if let w = window {
            w.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 700),
                         styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        w.title = onboarding ? tr("Welcome to \(Product.name)", "Willkommen bei \(Product.name)")
                             : tr("\(Product.name) Settings", "\(Product.name) – Einstellungen")
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.contentView = NSHostingView(rootView: SettingsView(m: m, done: { [weak self] in self?.window?.close() }))
        w.center()
        window = w
        w.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        // live permission status while the window is open
        let t = Timer(timeInterval: 1.0, repeats: true) { [weak self] _ in self?.m.refreshPermissions() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    func windowWillClose(_ notification: Notification) {
        timer?.invalidate()
        timer = nil
        window = nil
        if m.onboarding { m.apply() }   // closed with the red button during onboarding: keep what was chosen
    }
}

let settingsWindow = SettingsWindow()
