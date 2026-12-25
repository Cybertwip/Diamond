// SPDX-License-Identifier: MPL-2.0
import Foundation
import Security
import Darwin

struct Problem: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

let mb: UInt64 = 1 << 20
let minMB = Int(HR_MIN_MB)
let factor = Int(HR_FACTOR)
let hostBytes = ProcessInfo.processInfo.physicalMemory
let maxMB = min(Int(HR_MAX_MB),Int(hostBytes / mb))
func logical(_ physicalMB: Int) -> UInt64 { UInt64(physicalMB * factor) * mb }

func quantity(_ bytes: UInt64) -> String {
    if bytes == 0 { return "0 B" }
    for (size, suffix) in [(mb * 1024, "GB"), (mb, "MB"), (1024, "KB")] where bytes >= size {
        let n = Double(bytes) / Double(size)
        return (bytes % size == 0 ? String(Int(n)) : String(format: "%.2f",n)) + " " + suffix
    }
    return "\(bytes) B"
}

// Parse the arguments field without invoking a shell or evaluating expansions.
func splitArguments(_ text: String) throws -> [String] {
    var out: [String] = []
    var token = ""
    var quote: Character?
    var escaped = false, started = false
    for c in text {
        if escaped { token.append(c); escaped = false }
        else if c == "\\" && quote != "'" { escaped = true; started = true }
        else if c == quote { quote = nil }
        else if quote == nil && (c == "\"" || c == "'") { quote = c; started = true }
        else if c.isWhitespace && quote == nil {
            if started { out.append(token); token = ""; started = false }
        } else { token.append(c); started = true }
    }
    guard quote == nil, !escaped else { throw Problem("Finish the quoted argument or trailing escape.") }
    if started { out.append(token) }
    return out
}

struct Target {
    let selected: URL
    let binary: URL
    var name: String { selected.deletingPathExtension().lastPathComponent }

    init(_ file: URL) throws {
        selected = file.standardizedFileURL
        let url: URL
        if file.pathExtension.lowercased() == "app" {
            guard let executable = Bundle(url: file)?.executableURL else {
                throw Problem("The app bundle has no executable.")
            }
            url = executable
        } else { url = file }
        binary = url.resolvingSymlinksInPath().standardizedFileURL
        let path = binary.path
        let attrs = try FileManager.default.attributesOfItem(atPath: path)
        guard attrs[.type] as? FileAttributeType == .typeRegular,
              FileManager.default.isExecutableFile(atPath: path),
              let mode = attrs[.posixPermissions] as? NSNumber,
              mode.intValue & 0o6000 == 0 else {
            throw Problem("Select a regular, non-privileged macOS executable or .app.")
        }
        let handle = try FileHandle(forReadingFrom: binary)
        defer { try? handle.close() }
        let header = try handle.read(upToCount: 16) ?? Data()
        let magic = header.prefix(4).map { String(format:"%02x",$0) }.joined()
        let universal = ["cafebabe","cafebabf","bebafeca","bfbafeca"].contains(magic)
        guard header.count == 16, universal || (magic == "cffaedfe" && header[12...15] == Data([2,0,0,0])) else {
            throw Problem("Choose a native Mach-O executable. Scripts and object files cannot load the allocator.")
        }
        guard !["/System/","/usr/bin/","/usr/sbin/","/bin/","/sbin/"].contains(where: path.hasPrefix) else {
            throw Problem("macOS protects system programs. Choose a compatible local build.")
        }
        var code: SecStaticCode?
        guard SecStaticCodeCreateWithPath(binary as CFURL, [], &code) == errSecSuccess,
              let code else { throw Problem("Could not check this executable’s signature.") }
        var info: CFDictionary?
        let status = SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info)
        guard status == errSecSuccess || status == errSecCSUnsigned else {
            throw Problem("Could not read the signing policy for this executable.")
        }
        let signing = info as? [String:Any]
        let flags = (signing?[kSecCodeInfoFlags as String] as? NSNumber)?.uint32Value ?? 0
        let entitlements = signing?[kSecCodeInfoEntitlementsDict as String] as? [String:Any] ?? [:]
        // The packaged allocator is ad hoc signed and has no team ID. A
        // hardened target must already permit both loader variables and
        // external libraries. Never modify the selected program's signature.
        let policy = SecCodeSignatureFlags(rawValue:flags)
        guard policy.intersection([.restrict, .libraryValidation]).isEmpty,
              entitlements["com.apple.security.app-sandbox"] as? Bool != true,
              signing?[kSecCodeInfoPlatformIdentifier as String] == nil else {
            throw Problem("This program is protected, sandboxed, or requires library validation. HyperRAM cannot manage its heap.")
        }
        if policy.contains(.runtime) {
            guard entitlements["com.apple.security.cs.allow-dyld-environment-variables"] as? Bool == true,
                  entitlements["com.apple.security.cs.disable-library-validation"] as? Bool == true else {
                throw Problem("This hardened build does not permit HyperRAM’s external allocator.")
            }
        }
    }
}

struct Snapshot {
    var capacity: UInt64 = 0
    var pid: UInt64 = 0
    var reserved: UInt64 = 0
    var peak: UInt64 = 0
    var touched: UInt64 = 0
    var hot: UInt64 = 0
    var stored: UInt64 = 0
    var packed: UInt64 = 0
    var raw: UInt64 = 0
    var restores: UInt64 = 0
    var denied: UInt64 = 0
    var written: UInt64 = 0
    var verified: UInt64 = 0
    var result: UInt64 = 0
    var offset: UInt64 = 0
    var budget: UInt64 = 0
    var cpuBlocks: UInt64 = 0
    var vramBlocks: UInt64 = 0
    var footprint: UInt64 { hot &+ stored }
    var ratio: String { footprint == 0 ? "—" : String(format:"%.2f×",Double(touched)/Double(footprint)) }
    var phase: String { written < capacity ? "Filling" : "Verifying" }
    var progress: Double {
        capacity == 0 ? 0 : min(1,(Double(written)+Double(verified))/(2*Double(capacity)))
    }
    var testPassed: Bool {
        result == HR_PASS.rawValue && capacity > 0 && reserved == capacity && touched == capacity &&
        written == capacity && verified == capacity && denied > 0 && restores > 0 && packed > 0
    }
}

final class Session {
    let process = Process()
    let test: Bool
    let name: String
    let start = Date()
    private let mapping: UnsafeMutableRawPointer
    private let path: URL
    private let capacity: UInt64
    private(set) var cancelled = false
    private var removed = false

    static var resources: URL {
        Bundle.main.executableURL!.deletingLastPathComponent().deletingLastPathComponent()
    }

    init(megabytes: Int, choice: URL?, arguments: [String]) throws {
        guard (minMB...maxMB).contains(megabytes) else {
            throw Problem("Choose \(minMB)–\(maxMB) MB of physical RAM.")
        }
        var environment = ProcessInfo.processInfo.environment
        guard environment["DYLD_INSERT_LIBRARIES"] == nil else {
            throw Problem("Another allocator is already configured for this launch.")
        }
        let framework = Self.resources.appendingPathComponent("Frameworks/HyperRAM.dylib")
        let exerciser = Self.resources.appendingPathComponent("Helpers/Exhaust")
        guard FileManager.default.fileExists(atPath: framework.path), !framework.path.contains(":") else {
            throw Problem("The allocator is missing or its path contains a colon.")
        }
        test = choice == nil
        let target = try Target(choice ?? exerciser)
        name = test ? "Memory test" : target.name
        capacity = logical(megabytes)
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("hyperram-\(UUID().uuidString)")
        path = file
        let fd = Darwin.open(file.path,O_RDWR|O_CREAT|O_EXCL|O_CLOEXEC,0o600)
        guard fd >= 0 else { throw Problem("Cannot create a private session report.") }
        defer { Darwin.close(fd) }
        guard ftruncate(fd,4096) == 0,
              let p = mmap(nil,4096,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0), p != MAP_FAILED else {
            unlink(file.path)
            throw Problem("Cannot map the session counters.")
        }
        mapping = p
        hr_write(p,HR_VERSION,HR_MAGIC)
        hr_write(p,HR_CAPACITY,capacity)
        hr_write(p,HR_BUDGET,UInt64(megabytes)*mb)
        hr_write(p,HR_HOST,hostBytes)
        process.executableURL = target.binary
        process.currentDirectoryURL = choice?.deletingLastPathComponent() ?? FileManager.default.homeDirectoryForCurrentUser
        process.arguments = arguments
        environment["DYLD_INSERT_LIBRARIES"] = framework.path
        environment["HYPERRAM_REPORT"] = file.path
        environment["HYPERRAM_HOST_BYTES"] = String(hostBytes)
        environment["HYPERRAM_PHYSICAL_MB"] = String(megabytes)
        environment["HYPERRAM_PHYSICAL_BYTES"] = String(UInt64(megabytes)*mb)
        environment["HYPERRAM_FACTOR"] = String(factor)
        environment["HYPERRAM_MB"] = String(megabytes*factor)
        environment["HYPERRAM_BYTES"] = String(capacity)
        for name in ["HOST_BYTES","PHYSICAL_MB","PHYSICAL_BYTES","FACTOR","MB","BYTES"] {
            environment["HYPER64_" + name] = environment["HYPERRAM_" + name]
        }
        process.environment = environment
    }
    func launch() throws { try process.run() }

    func snapshot() -> Snapshot {
        func get(_ field: HRIndex) -> UInt64 { hr_read(mapping,field) }
        let pid = get(HR_PID)
        if pid != 0 && !removed { removeFile() }
        return Snapshot(capacity:capacity,pid:pid,reserved:get(HR_RESERVED),peak:get(HR_PEAK),
                        touched:get(HR_TOUCHED),hot:get(HR_HOT),stored:get(HR_STORED),
                        packed:get(HR_PACKED),raw:get(HR_RAW),restores:get(HR_RESTORES),
                        denied:get(HR_DENIED),written:get(HR_WRITTEN),verified:get(HR_VERIFIED),
                        result:get(HR_RESULT),offset:get(HR_OFFSET),budget:get(HR_BUDGET),
                        cpuBlocks:get(HR_CPU_BLOCKS),vramBlocks:get(HR_VRAM_BLOCKS))
    }

    func stop() {
        cancelled = true
        if test { hr_write(mapping,HR_RESULT,UInt64(HR_CANCELLED.rawValue)) }
        if process.isRunning { process.terminate() }
    }

    func summary(_ s: Snapshot) -> (ok: Bool, message: String) {
        if cancelled { return (false,"Stopped. The session has been released.") }
        if s.result == HR_PAGER_ERROR.rawValue { return (false,"The memory pager could not start or restore a block.") }
        guard s.pid == UInt64(process.processIdentifier), s.pid != 0 else {
            return (false,"Allocator unavailable. The program did not confirm a HyperRAM session.")
        }
        if s.result == HR_LIMIT.rawValue {
            return (false,"The child reached its \(quantity(s.budget)) physical budget. Reduce the workload or increase the budget.")
        }
        if s.result == HR_CORRUPT.rawValue { return (false,"Readback mismatch at byte \(s.offset).") }
        if s.result == HR_OVERFLOW.rawValue { return (false,"The pool did not reject a block beyond its limit.") }
        if s.result == HR_ALLOC_FAILED.rawValue { return (false,"Could not reserve the selected capacity.") }
        if s.result == HR_NOT_ROUTED.rawValue { return (false,"Allocation or restore checks failed.") }
        if process.terminationReason != .exit { return (false,"\(name) stopped on signal \(process.terminationStatus).") }
        if process.terminationStatus != 0 { return (false,"\(name) exited with status \(process.terminationStatus).") }
        if test {
            if s.testPassed { return (true,"Every byte verified. The extra allocation was rejected.") }
            return (false,"The full capacity was not verified.")
        }
        if s.peak == 0 { return (false,"Exited without using the pool. No eligible heap requests were observed.") }
        return (true,"\(name) finished. Peak allocation was \(quantity(s.peak)).")
    }

    private func removeFile() { if !removed { unlink(path.path); removed = true } }
    deinit { removeFile(); munmap(mapping,4096) }
}
