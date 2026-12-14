import WebKit
#if os(iOS)
import UIKit
import BackgroundTasks
#else
import AppKit
#endif

// The shared native worker owns the socket. The window is only a view
// of its counters, and may be closed or suspended independently.
@MainActor final class Center: NSObject, WKNavigationDelegate, WKScriptMessageHandler,
        @preconcurrency NetServiceBrowserDelegate, @preconcurrency NetServiceDelegate {
    let web = WKWebView(frame: .zero)
    private var browser: NetServiceBrowser?
    private var services: [NetService] = []
    private var nextSearch = Date.distantPast
    private var cpus: Int32 = 0
    private var memory: Int32 = 0
    private var ticks: Timer?
    private var active = false
    private var connected = false
    private var total: Int64 = 0
    private var option = ""
    private var detail = ""
    #if os(macOS)
    private var activity: NSObjectProtocol?
    #else
    private let sessionID = "org.diamond.ram64.compute.session"
    private var session: BGTask?
    private var requested = false
    private var registered = false
    private var baseline: Int64 = 0
    private let batch: Int64 = 10000
    private var sessionStart = Date.distantPast
    private var lastJob = Date.distantPast
    private var grace = UIBackgroundTaskIdentifier.invalid
    #endif

    private func stopSearch() {
        browser?.stop()
        browser = nil
        services.forEach { $0.stop() }
        services.removeAll()
    }
    private func discover() {
        stopSearch()
        nextSearch = Date().addingTimeInterval(6)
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
        guard services.contains(where: { $0 === sender }), (1024...65535).contains(sender.port) else { return }
        for data in sender.addresses ?? [] where data.count >= MemoryLayout<sockaddr_in>.size {
            let addr = data.withUnsafeBytes { $0.loadUnaligned(as: sockaddr_in.self) }
            guard addr.sin_family == AF_INET else { continue }
            let ip = withUnsafeBytes(of: addr.sin_addr) { $0.map { String($0) }.joined(separator: ".") }
            ip.withCString { RAM64Found(UnsafeMutablePointer(mutating: $0), Int32(sender.port)) }
        }
    }
    private func resume() {
        guard cpus > 0 else { return }
        RAM64Configure(cpus,memory)
        active = true
        nextSearch = .distantPast
        if ticks == nil {
            ticks = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                Task { @MainActor in self?.refresh() }
            }
        }
        refresh()
    }
    func shutdown() {
        ticks?.invalidate()
        ticks = nil
        active = false
        connected = false
        stopSearch()
        RAM64Configure(0,0)
        #if os(macOS)
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
        #endif
    }
    private func refresh() {
        guard active, let ptr = RAM64Snapshot() else { return }
        defer { free(ptr) }
        let json = String(cString: ptr)
        guard let state = try? JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String:Any],
              let peer = state["peer"] as? String, let count = state["total"] as? Int64 else { return }
        connected = !peer.isEmpty
        if connected {
            if browser != nil { stopSearch() }
        } else if Date() >= nextSearch { discover() }
        #if os(macOS)
        if connected && activity == nil {
            activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep,
                reason: "Serving Conquest LAN jobs")
        } else if !connected, let activity {
            ProcessInfo.processInfo.endActivity(activity)
            self.activity = nil
        }
        guard web.window?.isVisible == true, web.window?.isMiniaturized == false else { return }
        #else
        if count != total { lastJob = Date() }
        total = count
        #if compiler(>=6.2)
        if #available(iOS 26, *), let task = session as? BGContinuedProcessingTask {
            task.progress.completedUnitCount = min(batch, max(0,count-baseline))
            if count-baseline >= batch || Date().timeIntervalSince(sessionStart) >= 900 ||
               Date().timeIntervalSince(lastJob) >= 60 {
                finishSession(success: count > baseline)
            }
        }
        #endif
        guard UIApplication.shared.applicationState != .background else { return }
        #endif
        web.callAsyncJavaScript("window.ram64Snapshot?.(state,option,detail)",
            arguments:["state":state,"option":option,"detail":detail],in:nil,in:.page) { _ in }
    }
    func start() {
        let config = web.configuration.userContentController
        config.add(self, name: "worker")
        let caps = ProcessInfo.processInfo
        let source = "window.ram64Capacity={cpus:\(caps.activeProcessorCount),mib:\(caps.physicalMemory >> 20)}"
        config.addUserScript(WKUserScript(source:source,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        web.navigationDelegate = self
        #if os(iOS)
        registerBackground()
        #endif
        loadPage()
    }
    private func loadPage() {
        let page = Bundle.main.url(forResource:"index", withExtension:"html")!
        web.loadFileURL(page,allowingReadAccessTo:page)
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { loadPage() }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.request.url?.isFileURL == true && action.navigationType == .other ? .allow : .cancel)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "worker", message.frameInfo.isMainFrame,
              let values = message.body as? [String:Any] else { return }
        #if os(iOS)
        guard UIApplication.shared.applicationState != .background else { return }
        if values["background"] as? Bool == true {
            toggleSession()
            return
        }
        #endif
        guard let c = values["cpus"] as? Int32, let m = values["mib"] as? Int32,
              (1...32).contains(c), m >= 4*c, m <= 1024 else { return }
        cpus = c
        memory = m
        resume()
    }

    #if os(iOS)
    // iOS permits continued processing of user-initiated, finite jobs.
    // Report completed tiles and release the task on idle, expiry or cancel.
    private func registerBackground() {
        detail = "iOS may pause sharing after you leave the app."
        #if compiler(>=6.2)
        if #available(iOS 26, *) {
            registered = BGTaskScheduler.shared.register(forTaskWithIdentifier:sessionID,using:.main) { [weak self] task in
                MainActor.assumeIsolated {
                    guard let self, self.requested, let job = task as? BGContinuedProcessingTask else {
                        task.setTaskCompleted(success:false)
                        return
                    }
                    self.session = job
                    self.requested = false
                    self.endGrace()
                    job.progress.totalUnitCount = self.batch
                    job.progress.completedUnitCount = 0
                    job.expirationHandler = { [weak self, weak job] in
                        Task { @MainActor in
                            if let job, self?.session === job { self?.finishSession(success:false) }
                        }
                    }
                    self.option = "End background session"
                    self.detail = "Sharing up to 10,000 tiles for up to 15 minutes. Ends after a minute idle."
                }
            }
            if registered {
                option = "Start background session"
                detail = "When connected, start a background session for up to 10,000 tiles or 15 minutes."
            }
        }
        #endif
    }
    private func toggleSession() {
        #if compiler(>=6.2)
        guard #available(iOS 26, *), registered else { return }
        if session != nil || requested { finishSession(success:false); return }
        guard connected, UIApplication.shared.applicationState == .active else { return }
        let request = BGContinuedProcessingTaskRequest(identifier:sessionID,title:"RAM64",
            subtitle:"Sharing up to 10,000 tiles with Conquest")
        request.strategy = .fail
        baseline = total
        sessionStart = Date()
        lastJob = sessionStart
        requested = true
        option = "Cancel background session"
        do { try BGTaskScheduler.shared.submit(request) }
        catch {
            requested = false
            option = "Start background session"
            detail = "iOS could not start a background session. Sharing continues while open."
        }
        refresh()
        #endif
    }
    func finishSession(success: Bool) {
        if requested { BGTaskScheduler.shared.cancel(taskRequestWithIdentifier:sessionID) }
        requested = false
        session?.expirationHandler = nil
        session?.setTaskCompleted(success:success)
        session = nil
        if registered { option = "Start background session" }
        detail = "iOS may pause sharing after you leave the app."
        endGrace()
        if UIApplication.shared.applicationState == .background { shutdown() }
    }
    private func endGrace() {
        if grace != .invalid { UIApplication.shared.endBackgroundTask(grace); grace = .invalid }
    }
    func background() {
        guard session == nil, grace == .invalid else { return }
        guard connected || requested else { shutdown(); return }
        grace = UIApplication.shared.beginBackgroundTask(withName:"Complete Conquest requests") { [weak self] in
            self?.finishSession(success:false)
        }
        if grace == .invalid { shutdown() }
    }
    func foreground() { endGrace(); resume() }
    #endif
}

#if os(iOS)
@main
@MainActor final class App: UIResponder, UIApplicationDelegate {
    func applicationDidEnterBackground(_ application: UIApplication) { center.background() }
    func applicationWillEnterForeground(_ application: UIApplication) { center.foreground() }
    func applicationWillTerminate(_ application: UIApplication) { center.finishSession(success:false); center.shutdown() }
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
    private lazy var status = NSStatusBar.system.statusItem(withLength:NSStatusItem.squareLength)
    @objc func showWindow() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
    }
    func applicationShouldHandleReopen(_ app:NSApplication,hasVisibleWindows visible:Bool) -> Bool {
        showWindow()
        return true
    }
    func applicationWillTerminate(_ notification: Notification) { center.shutdown() }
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
        window = NSWindow(contentRect:NSRect(x:0,y:0,width:690,height:650),
                          styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        window.title = "RAM64"
        window.isReleasedWhenClosed = false
        let icon = NSImage(systemSymbolName:"diamond.fill",accessibilityDescription:"RAM64")
        icon?.isTemplate = true
        status.button?.image = icon
        status.button?.toolTip = "RAM64"
        let tray = NSMenu()
        tray.addItem(withTitle:"Show RAM64",action:#selector(showWindow),keyEquivalent:"").target = self
        tray.addItem(.separator())
        tray.addItem(withTitle:"Quit RAM64",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        status.menu = tray
        window.minSize = NSSize(width:380,height:480)
        window.contentView = center.web
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        center.start()
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool{false}
}
#endif
