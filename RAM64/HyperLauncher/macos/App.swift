// SPDX-License-Identifier: MPL-2.0
import AppKit
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var window: NSWindow!
    let model = Launcher()

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let main = NSMenu()
        menu.addItem(withTitle:"",action:nil,keyEquivalent:"").submenu = main
        main.addItem(withTitle:"About Hyper64",action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)),keyEquivalent:"")
        main.addItem(.separator())
        main.addItem(withTitle:"Quit Hyper64",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit = NSMenu(title:"Edit")
        menu.addItem(withTitle:"",action:nil,keyEquivalent:"").submenu = edit
        for (name,key) in [("Cut","x"),("Copy","c"),("Paste","v"),("Select All","a")] {
            edit.addItem(withTitle:name,action:NSSelectorFromString(key == "a" ? "selectAll:" : name.lowercased()+":"),keyEquivalent:key)
        }
        NSApp.mainMenu = menu
        let view = NSHostingView(rootView:Dashboard(model:model))
        let bounds = NSRect(origin:.zero,size:view.fittingSize)
        window = NSWindow(contentRect:bounds, styleMask:[.titled,.closable,.miniaturizable,.fullSizeContentView],
                          backing:.buffered,defer:false)
        window.isReleasedWhenClosed = false
        window.title = "Hyper64"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.appearance = NSAppearance(named:.darkAqua)
        window.isMovableByWindowBackground = true
        window.contentView = view
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        #if PREVIEW
        DispatchQueue.main.asyncAfter(deadline:.now()+0.6) {
            let rep = view.bitmapImageRepForCachingDisplay(in:view.bounds)!
            view.cacheDisplay(in:view.bounds,to:rep)
            try! rep.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:"build/stage/hyperram/preview.png"))
            NSApp.terminate(nil)
        }
        #endif
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if let job=model.session, job.test { job.stop() }
        return .terminateNow
    }
}

@main struct Hyper64 {
    static func main() {
        let args = Array(CommandLine.arguments.dropFirst())
        if let first=args.first, !first.hasPrefix("-psn_") {
            exit(command(args))
        }
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    static func command(_ args:[String]) -> Int32 {
        func log(_ message:String) {
            FileHandle.standardError.write(Data(("Hyper64  "+message+"\n").utf8))
        }
        guard args.count >= 2, let size=Int(args[1]),
              (args[0]=="--test" && args.count==2) || (args[0]=="--run" && args.count>=3) else {
            log("--test PHYSICAL_MB  |  --run PHYSICAL_MB /path/to/program [arguments…]  (\(minMB)–\(maxMB) MB)")
            return args == ["--help"] ? 0 : 64
        }
        do {
            let test=args[0]=="--test"
            let job = try Session(megabytes:size,choice:test ? nil : URL(fileURLWithPath:args[2]),
                                  arguments:Array(args.dropFirst(3)))
            if !test { job.process.currentDirectoryURL = nil }
            try job.launch()
            let interrupt = DispatchSource.makeSignalSource(signal:SIGINT,queue:.main)
            signal(SIGINT,SIG_IGN)
            interrupt.setEventHandler { job.stop() }
            interrupt.resume()
            defer { interrupt.cancel() }
            log("Host \(quantity(hostBytes)) · Physical \(quantity(UInt64(size)*mb)) × \(factor) = \(quantity(logical(size))) Hyper RAM")
            var last = 0
            var connected = false
            while job.process.isRunning {
                let s = job.snapshot()
                if s.pid > 0 && !connected {
                    log("Connected to PID \(s.pid)")
                    connected = true
                }
                if test && Int(s.progress*10) > last {
                    last = Int(s.progress*10)
                    log("\(s.phase) · \(Int(s.progress*100))%")
                }
                RunLoop.main.run(until:Date().addingTimeInterval(0.05))
            }
            let s = job.snapshot()
            let result=job.summary(s)
            if s.cpuBlocks > 0 || s.vramBlocks > 0 {
                log("Blocks stored  CPU64=\(s.cpuBlocks) VRAM64=\(s.vramBlocks)")
            }
            log("peak=\(s.peak) written=\(s.written) verified=\(s.verified) denied=\(s.denied) packed=\(s.packed) raw=\(s.raw) restored=\(s.restores) cache=\(s.hot) stored=\(s.stored)")
            log(result.message)
            if job.cancelled { return 130 }
            if job.process.terminationReason == .exit && job.process.terminationStatus != 0 {
                return job.process.terminationStatus
            }
            return result.ok ? 0 : 1
        } catch {
            log(error.localizedDescription)
            return 1
        }
    }
}
