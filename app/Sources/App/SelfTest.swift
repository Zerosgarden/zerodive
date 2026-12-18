// `App --selftest`: the safety rules that need no window, no permission and no brain – word matching (also for
// languages without spaces), payment pages, blocked sites, control characters, terminals, the Return policy, the
// brain's environment allow-list, the stdout line limit, screenshot names, log rotation. Prints one JSON object
// {name: true/false} and exits 0 only if everything passed. Used by tests/app/test_selftest.py.

import Foundation

enum SelfTest {
    static func run() -> Int32 {
        var r: [String: Bool] = [:]

        // words
        r["word: kaufen in 'Jetzt kaufen!'"] = Words.contains("Jetzt kaufen!", "kaufen")
        r["word: buy now"] = Words.contains("Buy now", "buy now")
        r["word: pay not in Display"] = !Words.contains("Display settings", "pay")
        r["word: chase not in purchase"] = !Words.contains("Purchase history", "chase")
        r["word: 購入 in 今すぐ購入する"] = Words.contains("今すぐ購入する", "購入")
        r["word: 支付 in 立即支付"] = Words.contains("立即支付", "支付")
        r["word: acheter"] = Words.contains("Acheter maintenant", "acheter")
        r["word: купить"] = Words.contains("Купить сейчас", "купить")
        r["word: satın al"] = Words.contains("Hemen satın al", "satın al")

        // payment pages
        for u in ["https://www.paypal.com/checkoutnow", "https://shop.example/checkout/step1", "https://checkout.stripe.com/c/x",
                  "https://shop.example/kasse", "https://x.example/pay/1", "https://shop.example/billing"] {
            r["payment: \(u)"] = PaymentPages.matches(u)
        }
        for u in ["https://example.com/", "https://shop.example/cart", "https://payload.example/x", ""] {
            r["not payment: \(u)"] = !PaymentPages.matches(u)
        }

        // blocked sites
        let (ok, rejected) = Blocklist.entries(["x.com", "https://BadBank.example/login", "ab", "chase", "a.b?c"])
        r["blocklist entries"] = ok == [.domain("x.com"), .domain("badbank.example"), .word("chase")]
        r["blocklist rejected"] = rejected == ["ab", "a.b?c"]
        let b = Blocklist()
        b.setFromSettings(["x.com", "badbank.example", "chase"])
        r["blocked: x.com host"] = b.matches(url: "https://x.com/home", title: "", app: "")
        r["blocked: subdomain"] = b.matches(url: "https://online.badbank.example/", title: "", app: "")
        r["not blocked: box.com"] = !b.matches(url: "https://box.com/", title: "Box", app: "Safari")
        r["not blocked: mybadbank"] = !b.matches(url: "https://mybadbank.example/", title: "", app: "")
        r["blocked: domain in title"] = b.matches(url: "", title: "Login – badbank.example", app: "Safari")
        r["blocked: word"] = b.matches(url: "", title: "Chase Online", app: "Safari")

        // typed text
        r["clean: lone CR"] = TypedText.clean("a\rb") == "ab"
        r["clean: CRLF"] = TypedText.clean("a\r\nb") == "a\nb"
        r["clean: separators"] = TypedText.clean("x\u{2028}y\u{2029}z\u{85}!") == "xyz!"
        r["clean: escape + bidi"] = TypedText.clean("t\tok\u{1B}[31m\u{202E}e") == "t\tok[31me"

        // terminals
        r["terminal: alacritty"] = Terminals.isTerminal(bundle: "org.alacritty", fieldLabel: "")
        r["terminal: wezterm"] = Terminals.isTerminal(bundle: "com.github.wez.wezterm", fieldLabel: "")
        r["terminal: VS Code integrated"] = Terminals.isTerminal(bundle: "com.microsoft.VSCode", fieldLabel: "Terminal 1, zsh")
        r["not terminal: VS Code editor"] = !Terminals.isTerminal(bundle: "com.microsoft.VSCode", fieldLabel: "Editor content")

        // Return policy
        r["return: search field free"] = ReturnPolicy.allowed(role: "AXTextField", inDialog: false, terminal: false, allowSubmit: false) == (true, false)
        r["return: field in dialog needs consent"] = ReturnPolicy.allowed(role: "AXTextField", inDialog: true, terminal: false, allowSubmit: false).ok == false
        r["return: text area needs consent"] = ReturnPolicy.allowed(role: "AXTextArea", inDialog: false, terminal: false, allowSubmit: false).ok == false
        r["return: text area with consent marks it"] = ReturnPolicy.allowed(role: "AXTextArea", inDialog: false, terminal: false, allowSubmit: true) == (true, true)
        r["return: button needs consent"] = ReturnPolicy.allowed(role: "AXButton", inDialog: false, terminal: false, allowSubmit: false).ok == false
        r["return: never in terminal"] = ReturnPolicy.allowed(role: "AXTextArea", inDialog: false, terminal: true, allowSubmit: true).ok == false

        // brain environment allow-list
        let src = ["PATH": "/bin", "HOME": "/h", "LANG": "de_DE.UTF-8", "LC_ALL": "x", "APP_SILENT": "1", "APP_EAR_ARGS": "--file x",
                   "APP_BRAIN_CMD": "evil", "GITHUB_TOKEN": "g", "AWS_SECRET_ACCESS_KEY": "a", "ANTHROPIC_API_KEY": "k",
                   "OPENAI_API_KEY": "o", "SSH_AUTH_SOCK": "s"]
        let bundled = Brain.allowedEnvironment(src, bundled: true)
        r["env: keeps PATH/HOME/LANG/LC_*"] = bundled["PATH"] != nil && bundled["HOME"] != nil && bundled["LANG"] != nil && bundled["LC_ALL"] != nil
        r["env: keeps API key"] = bundled["ANTHROPIC_API_KEY"] == "k"
        r["env: drops tokens/other secrets"] = bundled["GITHUB_TOKEN"] == nil && bundled["OPENAI_API_KEY"] == nil && bundled["SSH_AUTH_SOCK"] == nil
        r["env: no AWS without Bedrock"] = bundled["AWS_SECRET_ACCESS_KEY"] == nil
        r["env: AWS with Bedrock"] = Brain.allowedEnvironment(src.merging(["CLAUDE_CODE_USE_BEDROCK": "1"]) { a, _ in a }, bundled: true)["AWS_SECRET_ACCESS_KEY"] == "a"
        r["env: bundled drops dev overrides"] = bundled["APP_EAR_ARGS"] == nil && bundled["APP_BRAIN_CMD"] == nil && bundled["APP_SILENT"] == "1"
        r["env: dev keeps overrides"] = Brain.allowedEnvironment(src, bundled: false)["APP_EAR_ARGS"] != nil

        // stdout line limit
        var sp = LineSplitter()
        sp.limit = 1000
        var lines = sp.feed(Data(repeating: 0x41, count: 1500))
        lines += sp.feed(Data(repeating: 0x42, count: 600) + Data("\n{\"type\":\"state\"}\n".utf8))
        r["lines: over-long line dropped, next one kept"] = lines.count == 1 && String(data: lines[0], encoding: .utf8) == "{\"type\":\"state\"}"
        r["lines: dropped bytes counted"] = sp.takeDropped() == 2100
        var sp2 = LineSplitter()
        let two = sp2.feed(Data("{\"a\":1}\n{\"b\":".utf8)) + sp2.feed(Data("2}\n".utf8))
        r["lines: split across reads"] = two.count == 2

        // screenshot file names
        let name = Camera.fileName(id: 7)
        r["shot name: screen-<digits>.jpg"] = name.range(of: "^screen-[0-9]+\\.jpg$", options: .regularExpression) != nil

        // log rotation
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("selftest-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let lf = LogFile(dir.appendingPathComponent("t.log"), limit: 100)
        for _ in 0..<5 { lf.write(Data(repeating: 0x41, count: 40)) }
        let main = (try? FileManager.default.attributesOfItem(atPath: dir.appendingPathComponent("t.log").path)) ?? [:]
        let old = FileManager.default.fileExists(atPath: dir.appendingPathComponent("t.log.1").path)
        r["log: rotated, one old file kept"] = old && ((main[.size] as? NSNumber)?.intValue ?? 999) <= 100
        r["log: file is private (0600)"] = ((main[.posixPermissions] as? NSNumber)?.intValue ?? 0) == 0o600
        try? FileManager.default.removeItem(at: dir)

        let data = (try? JSONSerialization.data(withJSONObject: r, options: [.sortedKeys])) ?? Data()
        print(String(data: data, encoding: .utf8) ?? "{}")
        return r.values.allSatisfy { $0 } ? 0 : 1
    }
}
