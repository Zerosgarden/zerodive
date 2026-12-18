// A second, separate test app (for test_hands.py): shows a small window with a text field WITHOUT taking the focus.
// SIGUSR1 -> it comes to the front (like the user clicking into another app). SIGTERM -> prints FIELD:<text>, exits.
import AppKit

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x: 980, y: 120, width: 360, height: 110), styleMask: [.titled],
                      backing: .buffered, defer: false)
window.title = "Other test window"
let field = NSTextField(frame: NSRect(x: 20, y: 35, width: 320, height: 36))
window.contentView?.addSubview(field)
window.orderFront(nil)
signal(SIGUSR1, SIG_IGN)
signal(SIGTERM, SIG_IGN)
let toFront = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
toFront.setEventHandler {
    window.makeKeyAndOrderFront(nil)
    window.makeFirstResponder(field)
    app.activate(ignoringOtherApps: true)
    print("ACTIVE"); fflush(stdout)
}
toFront.resume()
let quit = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
quit.setEventHandler { print("FIELD:" + field.stringValue); fflush(stdout); exit(0) }
quit.resume()
DispatchQueue.main.asyncAfter(deadline: .now() + 90) { print("FIELD:" + field.stringValue); fflush(stdout); exit(0) }
print("READY"); fflush(stdout)
app.run()
