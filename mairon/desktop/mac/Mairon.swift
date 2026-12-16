import AppKit
import CryptoKit
import Darwin
import UniformTypeIdentifiers
import UserNotifications
import WebKit

private let servicePort = 18799
private let serviceOrigin = URL(string: "http://127.0.0.1:18799")!
private struct LocalAttentionTarget: Codable {
    var scope: String
    var requestIdentifier: String
}

private enum HealthResult {
    case matching
    case unavailable
    case conflict(String)
}

private final class NoRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

@main
final class MaironAppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate,
    WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, UNUserNotificationCenterDelegate
{
    private let redirectDelegate = NoRedirectDelegate()
    private lazy var healthSession: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        return URLSession(configuration: configuration, delegate: redirectDelegate, delegateQueue: nil)
    }()

    private var window: NSWindow!
    private var webView: WKWebView!
    private var loadingOverlay: NSVisualEffectView!
    private var ownedServer: Process?
    private var networkRulesReady = false
    private var serviceReady = false
    private var websiteLoaded = false
    private var showingError = false
    private let chatLinkFixture = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_MAC_CHAT_LINKS"] == "1"
    private let attentionGeneration = UUID().uuidString.lowercased()
    private var attentionScope = ""
    private var attentionReady = false
    private var attentionSettings = (dockBadge: true, replyAlerts: true, decisionAlerts: true, systemAlerts: false)
    private var queuedAttentionOpen: (id: String, scope: String)?
    private let attentionPrefix = "mairon.attention."
    private let attentionTargetsKey = "Mairon.NativeAttentionTargets.v1"
    private var attentionTargets: [String: LocalAttentionTarget] = {
        guard let data = UserDefaults.standard.data(forKey: "Mairon.NativeAttentionTargets.v1"),
              let targets = try? JSONDecoder().decode([String: LocalAttentionTarget].self, from: data) else { return [:] }
        return targets
    }()
    private var cancelledCoalesceIDs = Set<String>()

    private func openChatLink(_ url: URL) {
        if chatLinkFixture {
            guard url.absoluteString == "https://example.invalid/reply" else { return }
            window.title = "Fixture opened https://example.invalid/reply"
            return
        }
        if let notice = LinkHandoff.perform(url, using: { NSWorkspace.shared.open($0) }) {
            NSSound.beep()
            window.title = "Mairon: " + notice
            DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in self?.window.title = "Mairon" }
        }
    }

    static func main() {
        let app = NSApplication.shared
        let delegate = MaironAppDelegate()
        app.delegate = delegate
        app.run()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        if chatLinkFixture {
            window.title = "Fixture: no link opened"
            webView.loadHTMLString("""
                <!DOCTYPE html><html><body>
                <p><a href="https://example.invalid/reply" target="_blank" rel="noopener noreferrer">Open synthetic HTTPS link</a></p>
                <p><a href="file:///tmp/demo">Unsupported destination</a></p>
                </body></html>
                """, baseURL: nil)
        } else {
            checkOrStartService()
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationWillTerminate(_ notification: Notification) {
        // Only stop the process this app started. A pre-existing server is never terminated.
        if let process = ownedServer, process.isRunning {
            process.terminate()
        }
    }

    @objc private func reloadPage(_ sender: Any?) {
        guard websiteLoaded else { return }
        webView.reload()
    }

    @objc private func goBack(_ sender: Any?) {
        guard webView.canGoBack else { return }
        webView.goBack()
    }

    @objc private func goForward(_ sender: Any?) {
        guard webView.canGoForward else { return }
        webView.goForward()
    }

    private func buildWindow() {
        let frame = NSRect(x: 0, y: 0, width: 1180, height: 820)
        window = NSWindow(
            contentRect: frame,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Mairon"
        window.minSize = NSSize(width: 760, height: 560)
        window.center()
        window.delegate = self

        let preferences = WKWebpagePreferences()
        preferences.allowsContentJavaScript = true
        let configuration = WKWebViewConfiguration()
        configuration.defaultWebpagePreferences = preferences
        let contentController = WKUserContentController()
        contentController.add(self, name: "maironAttention")
        let generationScript = "window.__MAIRON_ATTENTION_GENERATION__ = \(Self.javascriptString(attentionGeneration));"
        contentController.addUserScript(WKUserScript(source: generationScript, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        configuration.userContentController = contentController
        webView = WKWebView(frame: frame, configuration: configuration)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.autoresizingMask = [.width, .height]
        let content = NSView(frame: frame)
        webView.frame = content.bounds
        content.addSubview(webView)

        loadingOverlay = NSVisualEffectView()
        loadingOverlay.material = .underWindowBackground
        loadingOverlay.blendingMode = .withinWindow
        loadingOverlay.state = .active
        loadingOverlay.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(loadingOverlay)
        NSLayoutConstraint.activate([
            loadingOverlay.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            loadingOverlay.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            loadingOverlay.topAnchor.constraint(equalTo: content.topAnchor),
            loadingOverlay.bottomAnchor.constraint(equalTo: content.bottomAnchor),
        ])

        let spinner = NSProgressIndicator()
        spinner.style = .spinning
        spinner.controlSize = .regular
        spinner.startAnimation(nil)
        let label = NSTextField(labelWithString: "Connecting to Mairon…")
        label.font = .systemFont(ofSize: 15, weight: .medium)
        let stack = NSStackView(views: [spinner, label])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        loadingOverlay.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: loadingOverlay.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: loadingOverlay.centerYAnchor),
        ])

        window.contentView = content
        UNUserNotificationCenter.current().delegate = self
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        installLoopbackRules()
    }

    private func buildMenu() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(
            withTitle: "About Mairon",
            action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
            keyEquivalent: ""
        )
        appMenu.addItem(.separator())
        appMenu.addItem(
            withTitle: "Quit Mairon",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        for (title, action, key) in [
            ("Undo", #selector(UndoManager.undo), "z"),
            ("Redo", #selector(UndoManager.redo), "Z"),
            ("Cut", #selector(NSText.cut(_:)), "x"),
            ("Copy", #selector(NSText.copy(_:)), "c"),
            ("Paste", #selector(NSText.paste(_:)), "v"),
            ("Select All", #selector(NSText.selectAll(_:)), "a"),
        ] {
            editMenu.addItem(withTitle: title, action: action, keyEquivalent: key)
        }
        editItem.submenu = editMenu

        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "View")
        let back = viewMenu.addItem(
            withTitle: "Back",
            action: #selector(goBack(_:)),
            keyEquivalent: "["
        )
        back.keyEquivalentModifierMask = [.command]
        let forward = viewMenu.addItem(
            withTitle: "Forward",
            action: #selector(goForward(_:)),
            keyEquivalent: "]"
        )
        forward.keyEquivalentModifierMask = [.command]
        viewMenu.addItem(
            withTitle: "Reload",
            action: #selector(reloadPage(_:)),
            keyEquivalent: "r"
        )
        viewItem.submenu = viewMenu
        NSApp.mainMenu = mainMenu
    }

    private func checkOrStartService() {
        probeHealth { [weak self] result in
            guard let self else { return }
            switch result {
            case .matching:
                self.loadWebsite()
            case .unavailable:
                self.startBundledService()
            case let .conflict(message):
                self.showServiceError(message)
            }
        }
    }

    private func probeHealth(completion: @escaping (HealthResult) -> Void) {
        let key: Data
        do {
            key = try healthKey()
        } catch {
            completion(.conflict("Mairon’s private health credential is unavailable or unsafe."))
            return
        }
        let url = URL(string: "/health", relativeTo: serviceOrigin)!.absoluteURL
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 1.5)
        let challenge = UUID().uuidString.lowercased()
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(challenge, forHTTPHeaderField: "X-Mairon-Challenge")
        healthSession.dataTask(with: request) { data, response, error in
            if let error = error as? URLError, error.code == .cannotConnectToHost {
                completion(.unavailable)
                return
            }
            guard error == nil, let response = response as? HTTPURLResponse,
                  let responseURL = response.url, self.isLocalOrigin(responseURL),
                  response.statusCode == 200, let data,
                  let value = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            else {
                completion(.conflict("A service already responds on the Mairon port, but it could not be verified."))
                return
            }
            let service = value["service"] as? String
            let port = (value["port"] as? NSNumber)?.intValue
            let proof = value["proof"] as? String
            if service == "mairon-web", port == servicePort,
               let proof, Self.validHealthProof(proof, challenge: challenge, key: key)
            {
                completion(.matching)
            } else {
                completion(.conflict("Port 18799 is in use by a service that could not prove it is Mairon. Mairon left it untouched."))
            }
        }.resume()
    }

    private func healthKey() throws -> Data {
        let path = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".local/share/mairon/chat/bearer")
        let attributes = try FileManager.default.attributesOfItem(atPath: path.path)
        guard let owner = attributes[.ownerAccountID] as? NSNumber,
              owner.uint32Value == getuid(),
              let permissions = attributes[.posixPermissions] as? NSNumber,
              permissions.intValue & 0o077 == 0
        else {
            throw NSError(domain: "MaironHealth", code: 1)
        }
        let bytes = try Data(contentsOf: path)
        guard let text = String(data: bytes, encoding: .utf8) else {
            throw NSError(domain: "MaironHealth", code: 2)
        }
        let key = Data(text.trimmingCharacters(in: .whitespacesAndNewlines).utf8)
        guard !key.isEmpty else {
            throw NSError(domain: "MaironHealth", code: 3)
        }
        return key
    }

    private static func validHealthProof(_ proof: String, challenge: String, key: Data) -> Bool {
        guard proof.utf8.count == 64, proof == proof.lowercased() else { return false }
        let message = Data("mairon-web:\(servicePort):\(challenge)".utf8)
        let signature = HMAC<SHA256>.authenticationCode(
            for: message,
            using: SymmetricKey(data: key)
        )
        let expected = signature.map { String(format: "%02x", $0) }.joined()
        var difference: UInt8 = 0
        for (expectedByte, actualByte) in zip(expected.utf8, proof.utf8) {
            difference |= expectedByte ^ actualByte
        }
        return difference == 0
    }

    private func startBundledService() {
        guard let resources = Bundle.main.resourceURL else {
            showServiceError("The Mairon application resources are missing.")
            return
        }
        let server = resources.appendingPathComponent("server.py")
        let dist = resources.appendingPathComponent("dist", isDirectory: true)
        guard FileManager.default.isReadableFile(atPath: server.path),
              FileManager.default.fileExists(atPath: dist.path)
        else {
            showServiceError("The bundled Mairon web server or web assets are missing.")
            return
        }
        do {
            let python = try pythonExecutable()
            let process = Process()
            process.executableURL = python
            process.arguments = [server.path, "--port", String(servicePort), "--dist", dist.path]
            process.currentDirectoryURL = resources
            var environment = ProcessInfo.processInfo.environment
            environment.removeValue(forKey: "PYTHONHOME")
            environment.removeValue(forKey: "PYTHONPATH")
            environment["PYTHONNOUSERSITE"] = "1"
            process.environment = environment
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            try process.run()
            ownedServer = process
            pollForStartedService(attempt: 0)
        } catch {
            showServiceError("Mairon could not start its bundled Python server: \(error.localizedDescription)")
        }
    }

    private func pythonExecutable() throws -> URL {
        let defaults = UserDefaults.standard
        let configuredPath = defaults.string(forKey: "pythonExecutablePath") ?? "/usr/bin/python3"
        guard configuredPath.hasPrefix("/"), FileManager.default.isExecutableFile(atPath: configuredPath) else {
            throw NSError(domain: "MaironPython", code: 1, userInfo: [NSLocalizedDescriptionKey: "Set pythonExecutablePath to an absolute executable path."])
        }
        let executable = URL(fileURLWithPath: configuredPath).standardizedFileURL
        let check = Process()
        check.executableURL = executable
        check.arguments = ["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"]
        check.standardInput = FileHandle.nullDevice
        check.standardOutput = FileHandle.nullDevice
        check.standardError = FileHandle.nullDevice
        try check.run()
        check.waitUntilExit()
        guard check.terminationStatus == 0 else {
            throw NSError(domain: "MaironPython", code: 2, userInfo: [NSLocalizedDescriptionKey: "Python 3.9 or newer is required. Set pythonExecutablePath to a compatible absolute path."])
        }
        return executable
    }

    private func pollForStartedService(attempt: Int) {
        probeHealth { [weak self] result in
            guard let self else { return }
            switch result {
            case .matching:
                self.loadWebsite()
            case .unavailable:
                guard let process = self.ownedServer, process.isRunning, attempt < 79 else {
                    self.showServiceError("The bundled Mairon server did not become ready.")
                    return
                }
                DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 0.25) {
                    self.pollForStartedService(attempt: attempt + 1)
                }
            case let .conflict(message):
                if let process = self.ownedServer, process.isRunning {
                    process.terminate()
                    self.ownedServer = nil
                }
                self.showServiceError(message)
            }
        }
    }

    private func loadWebsite() {
        DispatchQueue.main.async {
            self.serviceReady = true
            self.loadWhenReady()
        }
    }

    private func installLoopbackRules() {
        let rules = """
        [
          {"trigger":{"url-filter":".*","resource-type":["image","style-sheet","script","font","raw"],"unless-domain":["127.0.0.1"]},"action":{"type":"block"}},
          {"trigger":{"url-filter":"^http://127\\\\.0\\\\.0\\\\.1(:[0-9]+)?/","resource-type":["image","style-sheet","script","font","raw"]},"action":{"type":"block"}},
          {"trigger":{"url-filter":"^https://127\\\\.0\\\\.0\\\\.1(:[0-9]+)?/","resource-type":["image","style-sheet","script","font","raw"]},"action":{"type":"block"}},
          {"trigger":{"url-filter":"^http://127\\\\.0\\\\.0\\\\.1:18799/","resource-type":["image","style-sheet","script","font","raw"]},"action":{"type":"ignore-previous-rules"}}
        ]
        """
        WKContentRuleListStore.default()?.compileContentRuleList(
            forIdentifier: "mairon-loopback-only",
            encodedContentRuleList: rules
        ) { [weak self] ruleList, error in
            DispatchQueue.main.async {
                guard let self else { return }
                guard let ruleList, error == nil else {
                    let detail = error?.localizedDescription ?? "unknown content rule error"
                    self.showServiceError(
                        "Mairon could not enforce its loopback network policy: \(detail)"
                    )
                    return
                }
                self.webView.configuration.userContentController.add(ruleList)
                self.networkRulesReady = true
                self.loadWhenReady()
            }
        }
    }

    private func loadWhenReady() {
        guard serviceReady, networkRulesReady, !websiteLoaded else { return }
        websiteLoaded = true
        webView.load(URLRequest(url: serviceOrigin))
    }

    private func showServiceError(_ message: String) {
        DispatchQueue.main.async {
            guard !self.showingError else { return }
            self.showingError = true
            let alert = NSAlert()
            alert.messageText = "Mairon could not open"
            alert.informativeText = message
            alert.alertStyle = .critical
            alert.addButton(withTitle: "Quit")
            alert.runModal()
            NSApp.terminate(nil)
        }
    }

    private func isLocalOrigin(_ url: URL) -> Bool {
        url.scheme?.lowercased() == "http"
            && url.host?.lowercased() == "127.0.0.1"
            && url.port == servicePort
            && url.user == nil
            && url.password == nil
    }

    private static func javascriptString(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value]),
              let encoded = String(data: data, encoding: .utf8),
              encoded.count >= 2 else { return "\"\"" }
        return String(encoded.dropFirst().dropLast())
    }

    private func postPageEvent(_ name: String, detail: [String: String]) {
        guard let data = try? JSONSerialization.data(withJSONObject: detail),
              let json = String(data: data, encoding: .utf8) else { return }
        let script = "window.dispatchEvent(new CustomEvent(\(Self.javascriptString(name)), {detail:\(json)}));"
        webView.evaluateJavaScript(script)
    }

    private func validUUID(_ value: Any?) -> String? {
        guard let value = value as? String, let uuid = UUID(uuidString: value) else { return nil }
        return uuid.uuidString.lowercased()
    }

    private func validAttentionMessage(_ message: WKScriptMessage) -> [String: Any]? {
        guard message.name == "maironAttention", message.frameInfo.isMainFrame,
              message.frameInfo.securityOrigin.protocol == "http",
              message.frameInfo.securityOrigin.host == "127.0.0.1",
              message.frameInfo.securityOrigin.port == servicePort,
              let url = webView.url, isLocalOrigin(url),
              let body = message.body as? [String: Any], body.count <= 12,
              body["version"] as? Int == 1,
              body["generation"] as? String == attentionGeneration,
              let scope = body["scope"] as? String, scope.utf8.count <= 4096,
              let type = body["type"] as? String else { return nil }
        let base: Set<String> = ["version", "generation", "scope", "type"]
        let expected: Set<String>
        switch type {
        case "state": expected = base.union(["unread", "decisions", "badge", "dockBadge", "replyAlerts", "decisionAlerts", "systemAlerts"])
        case "alert": expected = base.union(["id", "coalesceID", "category"])
        case "test_alert": expected = base.union(["id", "coalesceID"])
        case "cancel": expected = base.union(["coalesceID"])
        case "permission_request", "open_settings", "clear", "ready", "read": expected = base
        default: return nil
        }
        guard Set(body.keys) == expected else { return nil }
        if type == "state" {
            guard let unread = body["unread"] as? Int, (0...10000).contains(unread),
                  let decisions = body["decisions"] as? Int, (0...10000).contains(decisions),
                  let badge = body["badge"] as? Int, (0...99).contains(badge),
                  body["dockBadge"] is Bool, body["replyAlerts"] is Bool,
                  body["decisionAlerts"] is Bool, body["systemAlerts"] is Bool,
                  badge == min(99, unread + decisions) else { return nil }
        }
        if type == "alert" {
            guard validUUID(body["id"]) != nil, validUUID(body["coalesceID"]) != nil,
                  let category = body["category"] as? String, category == "reply" || category == "decision" else { return nil }
        }
        if type == "test_alert" && (validUUID(body["id"]) == nil || validUUID(body["coalesceID"]) == nil) { return nil }
        if type == "cancel" && validUUID(body["coalesceID"]) == nil { return nil }
        return body
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = validAttentionMessage(message), let type = body["type"] as? String,
              let scope = body["scope"] as? String else { return }
        if type == "clear" {
            guard scope == attentionScope else { return }
            clearAttentionBinding()
            return
        }
        if type == "state" {
            if !attentionScope.isEmpty && scope != attentionScope { clearAttentionBinding() }
            attentionScope = scope
            attentionSettings = (
                dockBadge: body["dockBadge"] as? Bool ?? false,
                replyAlerts: body["replyAlerts"] as? Bool ?? false,
                decisionAlerts: body["decisionAlerts"] as? Bool ?? false,
                systemAlerts: body["systemAlerts"] as? Bool ?? false
            )
            let total = (body["unread"] as? Int ?? 0) + (body["decisions"] as? Int ?? 0)
            NSApp.dockTile.badgeLabel = attentionSettings.dockBadge && total > 0
                ? (total > 99 ? "99+" : String(total)) : nil
            return
        }
        guard scope == attentionScope, !scope.isEmpty else { return }
        switch type {
        case "ready":
            attentionReady = true
            if let pending = queuedAttentionOpen {
                queuedAttentionOpen = nil
                if pending.scope == scope, attentionTargets[pending.id]?.scope == scope {
                    emitAttentionOpen(id: pending.id, scope: scope)
                }
            }
            reportNotificationPermission()
        case "permission_request":
            guard attentionSettings.systemAlerts else { return }
            requestNotificationPermission()
        case "open_settings":
            if let settings = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") { NSWorkspace.shared.open(settings) }
        case "alert": scheduleAttentionAlert(body, scope: scope, test: false)
        case "test_alert": scheduleAttentionAlert(body, scope: scope, test: true)
        case "cancel":
            if let identifier = validUUID(body["coalesceID"]) {
                rememberCancelledCoalesceID(identifier)
                removeAttentionNotifications([identifier])
            }
        case "read": break
        default: break
        }
    }

    private func requestNotificationPermission() {
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { [weak self] settings in
            guard let self else { return }
            guard settings.authorizationStatus == .notDetermined else {
                self.sendPermission(settings.authorizationStatus)
                return
            }
            center.requestAuthorization(options: [.alert, .badge]) { _, _ in self.reportNotificationPermission() }
        }
    }

    private func reportNotificationPermission() {
        UNUserNotificationCenter.current().getNotificationSettings { [weak self] settings in
            guard let self else { return }
            self.sendPermission(settings.authorizationStatus)
        }
    }

    private func sendPermission(_ status: UNAuthorizationStatus) {
        guard !attentionScope.isEmpty else { return }
        let value = status == .authorized || status == .provisional ? "authorized" :
            (status == .denied ? "denied" : "notDetermined")
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.postPageEvent("mairon-native-permission", detail: ["generation": self.attentionGeneration, "scope": self.attentionScope, "permission": value])
        }
    }

    private func scheduleAttentionAlert(_ body: [String: Any], scope: String, test: Bool) {
        guard attentionSettings.systemAlerts, let id = validUUID(body["id"]),
              let coalesceID = validUUID(body["coalesceID"]) else { return }
        let category = body["category"] as? String
        guard test || (category == "reply" && attentionSettings.replyAlerts) ||
            (category == "decision" && attentionSettings.decisionAlerts) else { return }
        let requestIdentifier = attentionPrefix + coalesceID
        UNUserNotificationCenter.current().getNotificationSettings { [weak self] settings in
            guard let self,
                  self.attentionScope == scope,
                  self.attentionSettings.systemAlerts,
                  !self.cancelledCoalesceIDs.contains(coalesceID),
                  settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else { return }
            if !test {
                guard (category == "reply" && self.attentionSettings.replyAlerts) ||
                    (category == "decision" && self.attentionSettings.decisionAlerts) else { return }
            }
            let content = UNMutableNotificationContent()
            content.title = test ? "Mairon notifications are on" : "Mairon needs your attention"
            content.body = test ? "This is a private notification test." :
                (category == "reply" ? "New reply in Mairon" : "A decision needs attention in Mairon")
            content.userInfo = ["id": id]
            let replacedTargets = self.attentionTargets.filter { $0.value.requestIdentifier == requestIdentifier }
            self.attentionTargets = self.attentionTargets.filter { $0.value.requestIdentifier != requestIdentifier }
            self.attentionTargets[id] = LocalAttentionTarget(scope: scope, requestIdentifier: requestIdentifier)
            self.persistAttentionTargets()
            let request = UNNotificationRequest(identifier: requestIdentifier, content: content, trigger: nil)
            UNUserNotificationCenter.current().add(request) { error in
                DispatchQueue.main.async {
                    let stillEnabled = self.attentionScope == scope && self.attentionSettings.systemAlerts &&
                        !self.cancelledCoalesceIDs.contains(coalesceID) &&
                        (test || (category == "reply" && self.attentionSettings.replyAlerts) ||
                         (category == "decision" && self.attentionSettings.decisionAlerts))
                    if error != nil {
                        if self.attentionTargets[id]?.requestIdentifier == requestIdentifier {
                            self.attentionTargets.removeValue(forKey: id)
                            self.attentionTargets.merge(replacedTargets) { _, newer in newer }
                            self.persistAttentionTargets()
                        }
                    } else if !stillEnabled {
                        self.removeAttentionNotifications([coalesceID])
                        if self.attentionTargets[id]?.requestIdentifier == requestIdentifier {
                            self.attentionTargets.removeValue(forKey: id)
                            self.persistAttentionTargets()
                        }
                    }
                }
            }
        }
    }

    private func removeAttentionNotifications(_ coalesceIDs: [String]? = nil, scope: String? = nil) {
        let center = UNUserNotificationCenter.current()
        let identifiers: [String]
        if let coalesceIDs { identifiers = coalesceIDs.map { attentionPrefix + $0 } }
        else if let scope {
            let matches = attentionTargets.filter { $0.value.scope == scope }
            identifiers = Array(Set(matches.values.map(\.requestIdentifier)))
            for requestID in identifiers where requestID.hasPrefix(attentionPrefix) {
                rememberCancelledCoalesceID(String(requestID.dropFirst(attentionPrefix.count)))
            }
            for id in matches.keys { attentionTargets.removeValue(forKey: id) }
            persistAttentionTargets()
        } else {
            identifiers = Array(Set(attentionTargets.values.map(\.requestIdentifier)))
            attentionTargets.removeAll()
            persistAttentionTargets()
        }
        center.removePendingNotificationRequests(withIdentifiers: identifiers)
        center.removeDeliveredNotifications(withIdentifiers: identifiers)
        if let coalesceIDs {
            let requestIDs = Set(coalesceIDs.map { attentionPrefix + $0 })
            attentionTargets = attentionTargets.filter { !requestIDs.contains($0.value.requestIdentifier) }
            persistAttentionTargets()
        }
    }

    private func persistAttentionTargets() {
        guard let data = try? JSONEncoder().encode(attentionTargets) else { return }
        UserDefaults.standard.set(data, forKey: attentionTargetsKey)
    }

    private func rememberCancelledCoalesceID(_ identifier: String) {
        cancelledCoalesceIDs.insert(identifier)
        if cancelledCoalesceIDs.count > 512, let oldest = cancelledCoalesceIDs.first {
            cancelledCoalesceIDs.remove(oldest)
        }
    }

    private func clearAttentionBinding() {
        let oldScope = attentionScope
        attentionReady = false
        queuedAttentionOpen = nil
        attentionScope = ""
        NSApp.dockTile.badgeLabel = nil
        if !oldScope.isEmpty { removeAttentionNotifications(scope: oldScope) }
    }

    private func emitAttentionOpen(id: String, scope: String) {
        postPageEvent("mairon-native-open", detail: ["generation": attentionGeneration, "id": id, "scope": scope])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        if let id = validUUID(info["id"]), let target = attentionTargets[id],
           target.scope.utf8.count <= 4096 {
            let scope = target.scope
            DispatchQueue.main.async {
                if self.attentionScope.isEmpty {
                    self.queuedAttentionOpen = (id, scope)
                    completionHandler()
                    return
                }
                guard scope == self.attentionScope, self.attentionTargets[id]?.scope == scope else {
                    completionHandler()
                    return
                }
                if self.attentionReady { self.emitAttentionOpen(id: id, scope: scope) }
                else { self.queuedAttentionOpen = (id, scope) }
                completionHandler()
            }
        } else { completionHandler() }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        let content = notification.request.content
        guard notification.request.identifier.hasPrefix(attentionPrefix),
              let id = validUUID(content.userInfo["id"]),
              attentionTargets[id]?.scope == attentionScope else {
            completionHandler([])
            return
        }
        completionHandler([.banner, .list, .badge])
    }

    func applicationDidBecomeActive(_ notification: Notification) { reportNotificationPermission() }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        if (!chatLinkFixture && isLocalOrigin(url)) ||
           (chatLinkFixture && url.absoluteString == "about:blank") {
            decisionHandler(.allow)
            return
        }
        if navigationAction.targetFrame == nil {
            // Let WebKit reach the UI delegate for the explicit new-tab action.
            decisionHandler(.allow)
            return
        }
        openActivatedHTTPSLink(navigationAction)
        decisionHandler(.cancel)
    }

    private func openActivatedHTTPSLink(_ action: WKNavigationAction) {
        guard action.navigationType == .linkActivated, let url = action.request.url,
              url.scheme?.lowercased() == "https", let host = url.host, !host.isEmpty,
              url.user == nil, url.password == nil else { return }
        openChatLink(url)
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if navigationAction.targetFrame == nil { openActivatedHTTPSLink(navigationAction) }
        return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loadingOverlay.isHidden = true
    }

    func webView(
        _ webView: WKWebView,
        didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: Error
    ) {
        guard (error as? URLError)?.code != .cancelled else { return }
        showServiceError(
            "The Mairon web application could not be loaded: \(error.localizedDescription)"
        )
    }

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.allowedContentTypes = [.item]
        panel.begin { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }
}
