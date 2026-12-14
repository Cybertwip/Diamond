import WebKit
#if os(iOS)
import UIKit
#else
import AppKit
#endif

@MainActor final class Center: NSObject, WKNavigationDelegate, WKScriptMessageHandler,
        @preconcurrency NetServiceBrowserDelegate, @preconcurrency NetServiceDelegate {
    let web = WKWebView(frame: .zero)
    private var generation = 0
    private var browser: NetServiceBrowser?
    private var services: [NetService] = []
    #if os(macOS)
    private var activity: NSObjectProtocol?
    #endif
    private func discover(_ id: Int) {
        if (generation == 0) != (id == 0) {
            if #available(macOS 14, iOS 17, *) {
                web.configuration.preferences.inactiveSchedulingPolicy = id > 0 ? .none : .throttle
            }
            #if os(macOS)
            if let activity { ProcessInfo.processInfo.endActivity(activity) }
            activity = id > 0 ? ProcessInfo.processInfo.beginActivity(
                options: .userInitiatedAllowingIdleSystemSleep,
                reason: "Serving Power Intelligence math requests") : nil
            #endif
        }
        generation = id
        browser?.stop()
        browser = nil
        services.forEach { $0.stop() }
        services.removeAll()
        guard id > 0 else { return }
        let search = NetServiceBrowser()
        browser = search
        search.delegate = self
        search.searchForServices(ofType: "_power-ram64._tcp.", inDomain: "local.")
    }
    func netServiceBrowser(_ sender: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        guard browser === sender, services.count < 32 else { return }
        services.append(service)
        service.delegate = self
        service.resolve(withTimeout: 4)
    }
    func netServiceDidResolveAddress(_ sender: NetService) {
        guard services.contains(where: { $0 === sender }), sender.port >= 1024 else { return }
        for data in sender.addresses ?? [] where data.count >= MemoryLayout<sockaddr_in>.size {
            let addr = data.withUnsafeBytes { $0.loadUnaligned(as: sockaddr_in.self) }
            guard addr.sin_family == AF_INET else { continue }
            let ip = withUnsafeBytes(of: addr.sin_addr) { $0.map { String($0) }.joined(separator: ".") }
            web.evaluateJavaScript("window.ram64Found('\(ip)',\(sender.port),\(generation))")
        }
    }
    func start() {
        web.navigationDelegate = self
        web.configuration.userContentController.add(self, name: "csv")
        web.configuration.userContentController.add(self, name: "discover")
        let page = Bundle.main.url(forResource: "index", withExtension: "html")!
        web.loadFileURL(page, allowingReadAccessTo: page)
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.request.url?.isFileURL == true && action.navigationType == .other ? .allow : .cancel)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "discover", message.frameInfo.isMainFrame, let id = message.body as? Int {
            discover(id)
            return
        }
        guard message.frameInfo.isMainFrame, let csv = message.body as? String else {return}
        #if os(iOS)
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("RAM64.csv")
        do {
            try csv.write(to: file, atomically: true, encoding: .utf8)
            let sheet = UIActivityViewController(activityItems: [file], applicationActivities: nil)
            sheet.popoverPresentationController?.sourceView = web
            web.window?.rootViewController?.present(sheet, animated: true)
        } catch { NSLog("Export failed %@", error.localizedDescription) }
        #else
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "RAM64.csv"
        if panel.runModal() == .OK, let file = panel.url {
            do { try csv.write(to: file, atomically: true, encoding: .utf8) }
            catch { NSApp.presentError(error) }
        }
        #endif
    }
}

#if os(iOS)
@main
@MainActor final class App: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    let center = Center()
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        let screen = UIViewController()
        screen.view.backgroundColor = .white
        let web = center.web
        screen.view.addSubview(web)
        web.translatesAutoresizingMaskIntoConstraints = false
        let safe = screen.view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([web.topAnchor.constraint(equalTo: safe.topAnchor),
            web.bottomAnchor.constraint(equalTo: safe.bottomAnchor), web.leftAnchor.constraint(equalTo: safe.leftAnchor),
            web.rightAnchor.constraint(equalTo: safe.rightAnchor)])
        window = UIWindow(frame: UIScreen.main.bounds)
        window?.rootViewController = screen
        window?.makeKeyAndVisible()
        center.start()
        return true
    }
}
#else
@main
@MainActor final class App: NSObject, NSApplicationDelegate {
    let center = Center()
    var window: NSWindow!
    static func main(){
        let application = NSApplication.shared
        let delegate = App()
        application.delegate = delegate
        NSApp.setActivationPolicy(.regular)
        withExtendedLifetime(delegate){ NSApp.run() }
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        NSApp.mainMenu = menu
        let appMenu = NSMenu()
        let appItem = NSMenuItem()
        menu.addItem(appItem)
        appItem.submenu = appMenu
        appMenu.addItem(withTitle:"Quit RAM64",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit = NSMenu(title:"Edit")
        let editItem = NSMenuItem()
        menu.addItem(editItem)
        editItem.submenu = edit
        for (title,key) in [("Copy","c"),("Cut","x"),("Paste","v"),("Select All","a")] {
            edit.addItem(withTitle:title,action:NSSelectorFromString(title=="Select All" ? "selectAll:" : title.lowercased()+":"),keyEquivalent:key)
        }
        window = NSWindow(contentRect:NSRect(x:0,y:0,width:1160,height:820),
                          styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        window.title = "RAM64"
        window.minSize = NSSize(width:380,height:480)
        window.contentView = center.web
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        center.start()
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool{true}
}
#endif
