import MonoriIOS
import Tauri
import WebKit

@_cdecl("init_plugin_monori")
public func initPlugin() -> Plugin { MonoriBridge() }

private final class MonoriBridge: Plugin {
    @MainActor private var session: Session?

    override func load(webview: WKWebView) {
        MainActor.assumeIsolated { session = Session(webview) }
    }

    // Tauri dispatches mobile commands on its IPC queue, not the UI thread.
    @objc func call(_ invoke: Invoke) throws {
        let payload = try invoke.parseArgs(String.self)
        Task { @MainActor in
            guard let session else { return invoke.unavailable() }
            session.call(payload, invoke)
        }
    }
}

@MainActor
private final class Session: NSObject, WKScriptMessageHandler {
    private weak var webview: WKWebView?
    private var gateway: IOSGateway? = IOSGateway()
    private var pending: [UUID: Task<Void, Never>] = [:]
    private let cover = UIView()
    private var reloading = false

    init(_ webview: WKWebView) {
        self.webview = webview
        super.init()
        cover.backgroundColor = .systemBackground
        cover.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        cover.accessibilityViewIsModal = true
        for name in [UIApplication.willResignActiveNotification, UIApplication.didEnterBackgroundNotification,
                     UIApplication.didBecomeActiveNotification] {
            NotificationCenter.default.addObserver(self, selector: #selector(lifecycle), name: name, object: nil)
        }

        // A failed reload must not uncover the old document. Use an isolated
        // world so page scripts cannot signal readiness or replace the handler.
        let controller = webview.configuration.userContentController
        controller.add(self, contentWorld: .defaultClient, name: "monoriReload")
        controller.addUserScript(WKUserScript(source: """
            window.webkit.messageHandlers.monoriReload.postMessage('start');
            window.addEventListener('load', () => window.webkit.messageHandlers.monoriReload.postMessage('ready'));
            """, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .defaultClient))
    }

    func call(_ payload: String, _ invoke: Invoke) {
        guard let gateway else { return invoke.unavailable() }
        let id = UUID()
        pending[id] = Task {
            defer { pending[id] = nil }
            guard !Task.isCancelled else { return invoke.unavailable() }
            let response = await gateway.call(payload)
            guard !Task.isCancelled else { return invoke.unavailable() }
            invoke.resolve(response)
        }
    }

    @objc private func lifecycle(_ notification: Notification) {
        if notification.name == UIApplication.didBecomeActiveNotification {
            if !reloading { cover.removeFromSuperview() }
            return
        }
        if let window = webview?.window {
            window.endEditing(true)
            cover.frame = window.bounds
            window.addSubview(cover)
        }
        // Temporary interruptions (e.g. biometric prompts) only need the shield.
        guard notification.name == UIApplication.didEnterBackgroundNotification else { return }
        gateway = nil
        for task in pending.values { task.cancel() }
        reloading = true
        webview?.reload()
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame else { return }
        if message.body as? String == "start" {
            for task in pending.values { task.cancel() }
            gateway = IOSGateway()
        } else if reloading, gateway != nil, message.body as? String == "ready" {
            reloading = false
            if UIApplication.shared.applicationState == .active { cover.removeFromSuperview() }
        }
    }
}
