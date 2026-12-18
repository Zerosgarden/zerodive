// Settings (UserDefaults of the bundle id), Keychain (API key), localization (de/en).

import Foundation
import Security

enum Settings {
    /// Built app: the standard defaults of the bundle id. Development: a suite with the bundle id
    /// (tests use APP_DEFAULTS_SUITE so they never touch the real settings).
    static let store: UserDefaults = {
        if let suite = ProcessInfo.processInfo.environment["APP_DEFAULTS_SUITE"], let d = UserDefaults(suiteName: suite) {
            return d
        }
        if Product.isBundled { return .standard }
        return UserDefaults(suiteName: Product.bundleID) ?? .standard
    }()

    static func bool(_ key: String, _ fallback: Bool) -> Bool { store.object(forKey: key) as? Bool ?? fallback }
    static func double(_ key: String, _ fallback: Double) -> Double { store.object(forKey: key) as? Double ?? fallback }

    static var language: String {
        get { store.string(forKey: "language") ?? defaultLanguage }
        set { store.set(newValue, forKey: "language") }
    }
    /// System language if it has an on-device speech model, otherwise English (US).
    static var defaultLanguage: String {
        let preferred = Locale.preferredLanguages.first ?? "en-US"
        if preferred.contains("-") { return preferred }
        return preferred == "de" ? "de-DE" : "en-US"
    }
    static var voice: String {
        get { store.string(forKey: "voice") ?? Voices.defaultVoice(for: language) }
        set { store.set(newValue, forKey: "voice") }
    }
    static var glowOn: Bool {
        get { bool("glow", true) }
        set { store.set(newValue, forKey: "glow") }
    }
    static var captionOn: Bool {
        get { bool("caption", true) }
        set { store.set(newValue, forKey: "caption") }
    }
    /// 0.1 … 1.5 (above 1: stronger layers)
    static var brightness: Double {
        get { double("glowBrightness", 1) }
        set { store.set(newValue, forKey: "glowBrightness") }
    }
    /// 0 … 2: rotation speed of the color sweep
    static var motion: Double {
        get { double("glowMotion", 1) }
        set { store.set(newValue, forKey: "glowMotion") }
    }
    /// 0 … 2: how deep it breathes/pulses
    static var pulse: Double {
        get { double("glowPulse", 1) }
        set { store.set(newValue, forKey: "glowPulse") }
    }
    /// Second mouse: act without the user's real mouse (own visible pointer). Off = classic real-mouse clicks.
    static var secondMouse: Bool {
        get { bool("secondMouse", true) }
        set { store.set(newValue, forKey: "secondMouse") }
    }
    static var blockedSites: [String] {
        get { store.stringArray(forKey: "blockedSites") ?? [] }
        set { store.set(newValue, forKey: "blockedSites") }
    }
    static var onboardingDone: Bool {
        get { bool("onboardingDone", false) }
        set { store.set(newValue, forKey: "onboardingDone") }
    }
    static var captionPlace: [Double]? {
        get { store.array(forKey: "captionPlace") as? [Double] }
        set { if let v = newValue { store.set(v, forKey: "captionPlace") } else { store.removeObject(forKey: "captionPlace") } }
    }
}

/// The Anthropic API key lives in the login Keychain (service = bundle id), never in a file.
enum Keychain {
    static let account = "anthropic-api-key"

    static var apiKey: String? {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: Product.bundleID,
                                    kSecAttrAccount as String: account, kSecReturnData as String: true,
                                    kSecMatchLimit as String: kSecMatchLimitOne]
        if ProcessInfo.processInfo.environment["APP_NO_KEYCHAIN"] == "1" { return nil }
        var out: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        let key = String(data: d, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
        return key?.isEmpty == false ? key : nil
    }

    @discardableResult
    static func save(_ key: String) -> Bool {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: Product.bundleID,
                                   kSecAttrAccount as String: account]
        SecItemDelete(base as CFDictionary)
        let trimmed = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return true }
        var add = base
        add[kSecValueData as String] = Data(trimmed.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly   // never in backups/other Macs
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }
}

/// Curated edge-tts voices per language (online, free, no key) + the offline macOS voice.
enum Voices {
    static let system = "system"
    static let all: [(id: String, name: String)] = [
        ("de-DE-ConradNeural", "Conrad (de-DE)"), ("de-DE-KatjaNeural", "Katja (de-DE)"),
        ("en-US-AndrewNeural", "Andrew (en-US)"), ("en-US-AvaNeural", "Ava (en-US)"), ("en-GB-RyanNeural", "Ryan (en-GB)"),
        ("fr-FR-HenriNeural", "Henri (fr-FR)"), ("es-ES-AlvaroNeural", "Álvaro (es-ES)"), ("it-IT-DiegoNeural", "Diego (it-IT)"),
        ("pt-BR-AntonioNeural", "Antônio (pt-BR)"), ("nl-NL-MaartenNeural", "Maarten (nl-NL)"),
        ("pl-PL-MarekNeural", "Marek (pl-PL)"), ("tr-TR-AhmetNeural", "Ahmet (tr-TR)"), ("ja-JP-KeitaNeural", "Keita (ja-JP)"),
        ("zh-CN-YunxiNeural", "Yunxi (zh-CN)"),
    ]

    static func primary(_ language: String) -> String { String(language.split(separator: "-").first ?? "en").lowercased() }

    /// Voices that speak this language (same primary language), best match first.
    static func choices(for language: String) -> [(id: String, name: String)] {
        let p = primary(language)
        let same = all.filter { primary($0.id) == p }
        let exact = same.filter { $0.id.hasPrefix(language) }
        return exact + same.filter { !$0.id.hasPrefix(language) }
    }

    static func defaultVoice(for language: String) -> String { choices(for: language).first?.id ?? system }
}

/// UI and result texts: German for German, English for everything else.
func tr(_ english: String, _ german: String) -> String {
    Settings.language.lowercased().hasPrefix("de") ? german : english
}
