// The native app: menu bar item, hotkeys, edge glow, caption pill, hub, hands, onboarding.
// It is the PARENT of the brain (Python), which in turn starts the Ear. See docs/ARCHITECTURE.md.
//
// Flags: --preview (cycle through all states, no brain) · --state <s> (preview one state) · --hub-preview ·
//        --settings-preview · --share (own windows visible to screenshots) · --no-brain · --no-onboarding

import AppKit

final class MenuBar: NSObject {
    var item: NSStatusItem?

    func install() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let b = item.button {
            b.image = NSImage(systemSymbolName: "sparkle", accessibilityDescription: Product.name)
            b.image?.isTemplate = true
        }
        let menu = NSMenu()
        menu.addItem(withTitle: tr("Talk / stop  (⌃⌥ Space)", "Reden / stoppen  (⌃⌥ Leertaste)"), action: #selector(talk), keyEquivalent: "")
        menu.addItem(withTitle: tr("Open hub  (⌥⌥⌥)", "Hub öffnen  (⌥⌥⌥)"), action: #selector(openHub), keyEquivalent: "")
        menu.addItem(withTitle: tr("Settings …", "Einstellungen …"), action: #selector(openSettings), keyEquivalent: ",")
        menu.addItem(.separator())
        menu.addItem(withTitle: tr("Show logs", "Protokoll zeigen"), action: #selector(showLogs), keyEquivalent: "")
        menu.addItem(withTitle: tr("Quit \(Product.name)", "\(Product.name) beenden"), action: #selector(quit), keyEquivalent: "q")
        for i in menu.items { i.target = self }
        item.menu = menu
        self.item = item
    }

    @objc func talk() { toggleAssistant() }
    @objc func openHub() { hub.open(undoToggle: false) }
    @objc func openSettings() { settingsWindow.show(onboarding: false) }
    @objc func showLogs() { NSWorkspace.shared.open(Log.folder) }
    @objc func quit() {
        brain.stop(wait: 2)
        NSApp.terminate(nil)
    }
}

let menuBar = MenuBar()
let app = NSApplication.shared
app.setActivationPolicy(.accessory)   // no Dock icon (LSUIElement in the built app)

controller.buildGlows()
NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                       object: nil, queue: .main) { _ in controller.buildGlows() }
blocklist.setFromSettings(Settings.blockedSites)
brain.onMessage = { controller.handle($0) }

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
    if !Args.noBrain { brain.start() }
    if !Settings.onboardingDone && !Args.noOnboarding {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { settingsWindow.show(onboarding: true) }
    }
}

// Quit cleanly on SIGTERM (e.g. from scripts): stop the brain first.
signal(SIGTERM, SIG_IGN)
let termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
termSource.setEventHandler {
    brain.stop(wait: 2)
    exit(0)
}
termSource.resume()

app.run()
