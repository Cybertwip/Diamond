// SPDX-License-Identifier: MPL-2.0
import AppKit
import SwiftUI

private let gold = Color(red:1.0, green:0.85, blue:0.18)
private let amber = Color(red:1, green:0.66, blue:0.18)
private let ink = Color(red:0.067, green:0.063, blue:0.06)
private let secondary = Color(red:0.77, green:0.75, blue:0.70)
private let warning = Color(red:1, green:0.68, blue:0.49)

final class Launcher: ObservableObject {
    @Published var size = 64
    @Published var file: URL?
    @Published var arguments = ""
    @Published var stats = Snapshot()
    @Published var session: Session?
    @Published var testing = true
    @Published var state = "Ready"
    @Published var detail = "The test fills the 16× logical pool, checks the limit and verifies every byte."
    @Published var failed = false
    private var timer: Timer?
    var busy: Bool { session != nil }

    func select(_ url: URL) {
        guard !busy, url.isFileURL else { return }
        file = url
        arguments = ""
        if url.deletingPathExtension().lastPathComponent == "PowerEngine" {
            detail = "For Ultimate, select 2 GB of physical RAM to keep startup buffers in the cache."
        } else {
            detail = "The test fills the 16× logical pool, checks the limit and verifies every byte."
        }
    }

    func choose() {
        let panel = NSOpenPanel()
        panel.title = "Choose an app or executable"
        panel.canChooseDirectories = false
        panel.treatsFilePackagesAsDirectories = false
        panel.prompt = "Choose"
        if panel.runModal() == .OK, let url = panel.url { select(url) }
    }

    func run(test: Bool) {
        guard !busy, test || file != nil else { return }
        testing = test
        stats = Snapshot()
        failed = false
        do {
            let job = try Session(megabytes:size, choice:test ? nil : file,
                                  arguments:test ? [] : try splitArguments(arguments))
            try job.launch()
            session = job
            state = "Starting"
            detail = "Waiting for \(job.name) to confirm the allocator."
            let t = Timer(timeInterval:0.08, repeats:true) { [weak self] _ in self?.refresh() }
            RunLoop.main.add(t, forMode:.common)
            timer = t
        } catch {
            failed = true
            state = "Cannot launch"
            detail = error.localizedDescription
        }
    }

    func refresh() {
        guard let job = session else { return }
        let running = job.process.isRunning
        let s = job.snapshot()
        stats = s
        if !running {
            timer?.invalidate()
            timer = nil
            let result = job.summary(s)
            state = job.cancelled ? "Stopped" : (result.ok ? (testing ? "Passed" : "Finished") : "Check session")
            detail = result.message
            failed = !job.cancelled && !result.ok
            session = nil
        } else if job.cancelled {
            state = "Stopping"
            detail = "Waiting for \(job.name) to exit."
        } else if s.pid != UInt64(job.process.processIdentifier) {
            if Date().timeIntervalSince(job.start) > 1 {
                failed = true
                state = "Unconfirmed"
                detail = "The program is running without a confirmed Hyper64 allocator."
            }
        } else {
            failed = false
            if testing {
                state = "\(s.phase)  \(Int(s.progress*100))%"
                detail = "Testing \(quantity(s.capacity)) with compressible data. The pool is released on exit."
            } else {
                state = s.peak > 0 ? "In use" : "Connected"
                detail = "\(job.name)  ·  PID \(s.pid)  ·  \(s.denied) rejected allocations"
            }
        }
    }
}

private struct ActionStyle: ButtonStyle {
    var color: Color? = nil
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size:13,weight:.semibold))
            .foregroundStyle(color == nil ? .white : ink)
            .padding(.horizontal,16).frame(height:36)
            .background(color ?? Color.white.opacity(0.1), in: RoundedRectangle(cornerRadius:9))
            .opacity(enabled ? (configuration.isPressed ? 0.65 : 1) : 0.4)
    }
}

private extension View {
    func card() -> some View {
        padding(20).background(.white.opacity(0.043), in: RoundedRectangle(cornerRadius:16))
            .overlay(RoundedRectangle(cornerRadius:16).stroke(.white.opacity(0.1)))
    }
}

struct Dashboard: View {
    @ObservedObject var model: Launcher
    @State private var hovering = false
    private var stats: Snapshot { model.stats }
    private var capacity: String {
        model.size >= 1024 && model.size % 1024 != 0 ? "\(model.size) MB" : quantity(UInt64(model.size)*mb)
    }
    private var presets: [Int] {
        let top = log2(Double(maxMB))
        return [minMB] + (1...3).map { Int(pow(2.0,(4+(top-4)*Double($0)/4).rounded())) } + [maxMB]
    }
    private var sliderValue: Binding<Double> {
        Binding(get: { log2(Double(model.size)) }, set: { power in
            let value = pow(2.0,power)
            let step = value < 128 ? 1.0 : (value < 1024 ? 8.0 : (value < 8192 ? 64.0 : 256.0))
            model.size = power >= log2(Double(maxMB)) ? maxMB : min(maxMB,Int((value/step).rounded()*step))
        })
    }

    private var allocation: some View {
        VStack(alignment:.leading,spacing:8) {
            HStack {
                VStack(alignment:.leading,spacing:3) {
                    HStack(spacing:14) {
                        VStack(alignment:.leading,spacing:4) {
                            Text("Physical budget").foregroundStyle(secondary)
                            Text(capacity)
                                .font(.system(size:27,weight:.semibold,design:.rounded)).monospacedDigit()
                        }
                        Label("16×",systemImage:"bolt.fill").font(.system(size:15,weight:.bold)).foregroundStyle(gold)
                        Image(systemName:"arrow.right").foregroundStyle(secondary)
                        VStack(alignment:.leading,spacing:3) {
                            Text("Hyper RAM limit").foregroundStyle(secondary)
                            Text(quantity(logical(model.size))).font(.system(size:30,weight:.bold,design:.rounded))
                                .monospacedDigit().foregroundStyle(gold)
                        }
                    }.lineLimit(1).minimumScaleFactor(0.7)
                    let used = model.busy ? min(stats.reserved,logical(model.size)) : 0
                    Text("\(quantity(logical(model.size) - used)) logical available  ·  Depends on compression")
                        .font(.system(size:12)).foregroundStyle(secondary)
                }
                Spacer()
                if model.busy && model.testing {
                    Button("Stop test",systemImage:"stop.fill") { model.session?.stop() }.buttonStyle(ActionStyle(color:warning))
                } else {
                    Button("Exhaustion Test",systemImage:"gauge.with.dots.needle.100percent") {
                        model.run(test:true)
                    }.buttonStyle(ActionStyle(color:gold)).disabled(model.busy)
                }
            }
            Slider(value:sliderValue,in:4...log2(Double(maxMB))).tint(gold)
                .accessibilityLabel("Physical memory budget").accessibilityValue(capacity)
                .disabled(model.busy)
            HStack(spacing:0) {
                ForEach(presets, id:\.self) { value in
                    if value > 16 { Spacer() }
                    Button(quantity(UInt64(value)*mb)) { model.size = value }
                        .buttonStyle(.plain).foregroundStyle(model.size == value ? gold : secondary)
                }
            }.font(.system(size:12,weight:.medium)).disabled(model.busy)
        }.card()
    }

    private func metric(_ label: String,_ value: String,_ color: Color = .white) -> some View {
        VStack(alignment:.leading,spacing:4) {
            Text(label).font(.system(size:12)).foregroundStyle(secondary)
            Text(value).font(.system(size:19,weight:.semibold,design:.rounded)).monospacedDigit()
                .foregroundStyle(color).lineLimit(1).minimumScaleFactor(0.75)
        }.frame(maxWidth:.infinity,alignment:.leading)
    }

    private var monitor: some View {
        let first = model.testing ? stats.written : stats.reserved
        let second = model.testing ? stats.verified : stats.touched
        let total = max(1,Double(stats.capacity))
        let tone = model.failed ? warning : gold
        return VStack(alignment:.leading,spacing:14) {
            HStack {
                Text(model.busy || stats.pid == 0 ? "Pool activity" : "Last session  ·  \(quantity(stats.capacity))")
                    .font(.system(size:16,weight:.semibold))
                Spacer()
                Circle().fill(tone).frame(width:7,height:7)
                Text(model.state).foregroundStyle(tone).font(.system(size:13,weight:.medium)).monospacedDigit()
            }
            Canvas { context, size in
                let stride = (size.width+3)/64
                for i in 0..<64 {
                    let cut = Double(i)/64
                    let color = cut < Double(second)/total ? amber : (cut < Double(first)/total ? gold : Color.white.opacity(0.12))
                    let rect = CGRect(x:Double(i)*stride,y:0,width:stride-3,height:size.height)
                    context.fill(Path(roundedRect:rect,cornerRadius:2),with:.color(color))
                }
            }.frame(height:27).accessibilityHidden(true)
            HStack(spacing:12) {
                metric(model.testing ? "Written" : "Reserved",quantity(first),gold)
                metric(model.testing ? "Verified" : "Touched",quantity(second),amber)
                metric("Cache + storage",quantity(stats.footprint))
                    .help("Active cache and compressed or raw backing. Excludes process overhead.")
                metric("Space ratio",stats.ratio).help("Touched bytes divided by cache and backing bytes in use.")
            }
            if stats.cpuBlocks > 0 || stats.vramBlocks > 0 {
                Text("Blocks stored  ·  CPU64 \(stats.cpuBlocks)  ·  VRAM64 \(stats.vramBlocks)")
                    .font(.system(size:12)).foregroundStyle(secondary)
            }
            Text(model.detail).font(.system(size:12)).foregroundStyle(model.failed ? warning : secondary)
                .lineLimit(2).frame(maxWidth:.infinity,minHeight:30,alignment:.topLeading)
                .help(model.detail)
        }.card()
    }

    private var launch: some View {
        VStack(alignment:.leading,spacing:12) {
            HStack {
                Text("Launch a program").font(.system(size:16,weight:.semibold))
                Spacer()
                Text("Native apps & CLI").font(.system(size:12)).foregroundStyle(secondary)
            }
            Button(action:model.choose) {
                HStack(spacing:10) {
                    Image(systemName:model.file == nil ? "square.and.arrow.down" : "terminal")
                        .font(.system(size:18)).foregroundStyle(amber)
                    Text(model.file?.lastPathComponent ?? "Drop a .app or executable here")
                        .lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text("Choose…").foregroundStyle(amber).fontWeight(.medium)
                }.padding(.horizontal,14).frame(height:48).contentShape(Rectangle())
                    .background(amber.opacity(hovering ? 0.15 : 0.03),in:RoundedRectangle(cornerRadius:9))
                    .overlay(RoundedRectangle(cornerRadius:9).stroke(amber.opacity(hovering ? 1 : 0.4),
                                style:StrokeStyle(lineWidth:1,dash:[5,4])))
            }.buttonStyle(.plain).disabled(model.busy).help(model.file?.path ?? "Choose a compatible native build")
                .dropDestination(for:URL.self) { items,_ in
                    guard let item=items.first, item.isFileURL, !model.busy else { return false }
                    model.select(item)
                    return true
                } isTargeted: { hovering = $0 }
            HStack(spacing:10) {
                TextField("Arguments (optional)",text:$model.arguments).textFieldStyle(.plain)
                    .padding(.horizontal,12).frame(height:36)
                    .background(ink.opacity(0.65),in:RoundedRectangle(cornerRadius:9)).disabled(model.busy)
                if model.busy && !model.testing {
                    Button("Stop program", systemImage:"stop.fill") { model.session?.stop() }.buttonStyle(ActionStyle(color:warning))
                } else {
                    Button("Launch",systemImage:"play.fill") { model.run(test:false) }
                        .buttonStyle(ActionStyle(color:amber)).disabled(model.busy || model.file == nil)
                }
            }
            Text("Experimental  ·  Compatible builds only. Heap requests ≥ 256 KB can use the pool. Save work first.")
                .font(.system(size:12)).foregroundStyle(secondary)
        }.card()
    }

    var body: some View {
        VStack(spacing:14) {
            HStack(spacing:12) {
                Image(nsImage:NSApp.applicationIconImage).resizable().frame(width:43,height:43)
                VStack(alignment:.leading,spacing:2) {
                    Text("Hyper64").foregroundStyle(gold).font(.system(size:26,weight:.bold,design:.rounded))
                    Text("RAM64   /   CPU64   /   VRAM64").font(.caption).foregroundStyle(secondary)
                }
                Spacer()
                Label("\(quantity(hostBytes)) installed RAM",systemImage:"memorychip").foregroundStyle(secondary)
            }.padding(.bottom,3)
            allocation
            monitor
            launch
        }.padding(.horizontal,24).padding(.top,32).padding(.bottom,24)
            .frame(width:672).foregroundStyle(.white)
            .background(LinearGradient(colors:[Color(red:0.155,green:0.14,blue:0.10),ink],
                                       startPoint:.topLeading,endPoint:.bottomTrailing))
            .preferredColorScheme(.dark)
    }
}
