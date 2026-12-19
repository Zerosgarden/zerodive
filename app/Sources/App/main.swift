// The native app: menu bar item, hotkeys, edge glow, caption pill, hub, hands, onboarding.
// It is the PARENT of the brain (Python), which in turn starts the Ear. See docs/ARCHITECTURE.md.
//
// Flags: --preview (cycle through all states, no brain) · --state <s> (preview one state) · --hub-preview ·
//        --settings-preview · --share (own windows visible to screenshots) · --no-brain · --no-onboarding ·
//        --selftest (pure safety checks, prints JSON, exits)

import AppKit

final class MenuBar: NSObject {
    var item: NSStatusItem?
    let failure = NSMenuItem(title: "", action: nil, keyEquivalent: "")

    func install() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let b = item.button {
            b.image = NSImage(systemSymbolName: "sparkle", accessibilityDescription: Product.name)
            b.image?.isTemplate = true
        }
        let menu = NSMenu()
        failure.isHidden = true
        failure.isEnabled = false
        menu.addItem(failure)
        menu.addItem(withTitle: tr("Talk / stop  (⌃⌥ Space)", "Reden / stoppen  (⌃⌥ Leertaste)"), action: #selector(talk), keyEquivalent: "")
        menu.addItem(withTitle: tr("Open hub  (⌥⌥⌥)", "Hub öffnen  (⌥⌥⌥)"), action: #selector(openHub), keyEquivalent: "")
        menu.addItem(withTitle: tr("Settings …", "Einstellungen …"), action: #selector(openSettings), keyEquivalent: ",")
        menu.addItem(.separator())
        menu.addItem(withTitle: tr("Show logs", "Protokoll zeigen"), action: #selector(showLogs), keyEquivalent: "")
        menu.addItem(withTitle: tr("Quit \(Product.name)", "\(Product.name) beenden"), action: #selector(quit), keyEquivalent: "q")
        for i in menu.items where i !== failure { i.target = self }
        item.menu = menu
        self.item = item
    }

    /// The brain crashed too often: say so instead of silently looping.
    func showFailure() {
        failure.title = tr("⚠︎ \(Product.name) could not start – see the logs", "⚠︎ \(Product.name) startet nicht – siehe Protokoll")
        failure.isHidden = false
        item?.button?.image = NSImage(systemSymbolName: "exclamationmark.triangle", accessibilityDescription: Product.name)
    }

    func clearFailure() {
        failure.isHidden = true
        item?.button?.image = NSImage(systemSymbolName: "sparkle", accessibilityDescription: Product.name)
        item?.button?.image?.isTemplate = true
    }

    @objc func talk() { toggleAssistant() }
    @objc func openHub() { hub.open(undoToggle: false) }
    @objc func openSettings() { settingsWindow.show(onboarding: false) }
    @objc func showLogs() { NSWorkspace.shared.open(Log.folder) }
    @objc func quit() {
        brain.stop(wait: 2) { NSApp.terminate(nil) }
    }
}

let menuBar = MenuBar()
if CommandLine.arguments.contains("--selftest") { exit(SelfTest.run()) }
let app = NSApplication.shared
app.setActivationPolicy(.accessory)   // no Dock icon (LSUIElement in the built app)

controller.buildGlows()
NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                       object: nil, queue: .main) { _ in controller.buildGlows() }
blocklist.setFromSettings(Settings.blockedSites)
Camera.sweep()                        // screenshots a previous run left behind
brain.onMessage = { controller.handle($0) }
brain.onFailed = { menuBar.showFailure() }
brain.onStart = { menuBar.clearFailure() }

if Args.hubPreview {
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { hub.open(undoToggle: false) }
} else if Args.settingsPreview {
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { settingsWindow.show(onboarding: true) }
} else if Args.preview {
    controller.startPreview()
} else {
    menuBar.install()
    registerControlOptionSpace()
    startRightOptionTap()
    secondMouse.startFollowing()
    if !Args.noBrain { brain.start() }
    if !Settings.onboardingDone && !Args.noOnboarding {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { settingsWindow.show(onboarding: true) }
    }
}

// Quit cleanly on SIGTERM (e.g. from scripts): stop the brain first.
signal(SIGTERM, SIG_IGN)
let termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
termSource.setEventHandler {
    brain.stop(wait: 2) { exit(0) }
}
termSource.resume()

app.run()
