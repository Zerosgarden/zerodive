// Shared basics: product name, launch flags, colors, assistant state, logging.

import AppKit
import Carbon.HIToolbox

enum Product {
    /// Product name: from the bundle (built app) or APP_NAME (development). Nothing else hard-codes it.
    static let name: String = {
        if let n = Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String, Bundle.main.bundleIdentifier != nil {
            return n
        }
        return ProcessInfo.processInfo.environment["APP_NAME"] ?? "Assistent"
    }()
    static let bundleID: String = Bundle.main.bundleIdentifier
        ?? ProcessInfo.processInfo.environment["APP_BUNDLE_ID"] ?? "io.github.zerosgarden.assistent"
    static let isBundled = Bundle.main.bundleIdentifier != nil
}

enum Args {
    static let all = CommandLine.arguments
    static let preview = all.contains("--preview")            // cycle through all states (no brain)
    static let hubPreview = all.contains("--hub-preview")     // open the hub with sample data (no brain)
    static let settingsPreview = all.contains("--settings-preview")
    static let share = all.contains("--share")                // own windows visible to screenshots (previews/tests)
    static let noBrain = all.contains("--no-brain") || preview || hubPreview || settingsPreview
    static let noOnboarding = all.contains("--no-onboarding")
        || ProcessInfo.processInfo.environment["APP_SKIP_ONBOARDING"] == "1"
    /// --state listening|thinking|working|speaking: preview stays in one state (measure GPU load)
    static let fixedState: AssistantState? = all.firstIndex(of: "--state").flatMap {
        $0 + 1 < all.count ? AssistantState(rawValue: all[$0 + 1]) : nil }
}

func cgColor(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}

/// The assistant's state as the brain reports it (`status` of the `state` message).
enum AssistantState: String {
    case sleeping, listening, thinking, working, speaking

    init(status: String) { self = AssistantState(rawValue: status) ?? .sleeping }

    var caption: String {
        switch self {
        case .sleeping: return ""
        case .listening: return tr("Listening …", "Hört zu …")
        case .thinking: return tr("Thinking …", "Denkt nach …")
        case .working: return tr("Working on the screen …", "Arbeitet am Bildschirm …")
        case .speaking: return tr("Speaking …", "Spricht …")
        }
    }

    var isBusy: Bool { self == .thinking || self == .working || self == .speaking }

    /// (soft glow, sharp edge, wide aura, rotation speed, breathe from, breathe to, breath duration)
    var style: (soft: Float, edge: Float, aura: Float, speed: Float, from: Float, to: Float, breath: Double) {
        switch self {
        case .sleeping:  return (0, 0, 0, 0.5, 0, 0, 1)
        case .listening: return (0.80, 0.30, 0.00, 1.0, 0.62, 1.00, 1.6)
        case .thinking:  return (0.70, 0.55, 0.30, 3.2, 0.55, 0.95, 0.75)
        case .working:   return (1.00, 0.95, 0.80, 4.5, 0.85, 1.00, 0.45)
        case .speaking:  return (0.88, 0.40, 0.15, 1.6, 0.70, 1.00, 0.42)
        }
    }

    /// Color stops along the edge (first = last, so there is no seam).
    var colors: [CGColor] {
        switch self {
        case .thinking:
            return [cgColor(0xFF6A00), cgColor(0xFFB347), cgColor(0xFFE2B8), cgColor(0xFF7A1A), cgColor(0xFF4D1A), cgColor(0xFFB347), cgColor(0xFF6A00)]
        case .working:
            return [cgColor(0xFF7A00), cgColor(0xFFC266), cgColor(0xFFF0D6), cgColor(0xFF8C1A), cgColor(0xFF5A14), cgColor(0xFFC266), cgColor(0xFF7A00)]
        case .speaking:
            return [cgColor(0xFF8A2A), cgColor(0xFFA94D), cgColor(0xFF6B3D), cgColor(0xFFC07A), cgColor(0xFF7A33), cgColor(0xFF8A2A)]
        default:
            return [cgColor(0xFF6A00), cgColor(0xFF9A3C), cgColor(0xFF5A1F), cgColor(0xFFB060), cgColor(0xFF7A1A), cgColor(0xFF6A00)]
        }
    }
}

/// App log: stdout (development) and ~/Library/Logs/<name>/app.log (built app).
enum Log {
    static let folder: URL = {
        let f = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/\(Product.name)", isDirectory: true)
        try? FileManager.default.createDirectory(at: f, withIntermediateDirectories: true)
        return f
    }()
    private static let lock = NSLock()
    private static let file: FileHandle? = {
        let url = folder.appendingPathComponent("app.log")
        if !FileManager.default.fileExists(atPath: url.path) { FileManager.default.createFile(atPath: url.path, contents: nil) }
        let h = try? FileHandle(forWritingTo: url)
        _ = try? h?.seekToEnd()
        return h
    }()

    static func info(_ text: String) {
        let line = "[app] " + text
        lock.lock(); defer { lock.unlock() }
        print(line); fflush(stdout)
        if Product.isBundled, let d = (stamp() + " " + line + "\n").data(using: .utf8) { file?.write(d) }
    }

    private static func stamp() -> String {
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH:mm:ss"; return f.string(from: Date())
    }
}

/// Every keyboard/mouse event the app posts carries this tag, so the event tap can tell the user's real
/// input apart (user clicks or types while the assistant acts -> stop at once).
let ownEventTag: Int64 = 0x4153_5354
let ownEventSource: CGEventSource? = {
    let s = CGEventSource(stateID: .hidSystemState)
    s?.userData = ownEventTag
    return s
}()
