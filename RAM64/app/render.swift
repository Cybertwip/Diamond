// Render the RAM64 vector at native pixel sizes using AppKit.
import AppKit
import ImageIO

let args = CommandLine.arguments
guard let icon = NSImage(contentsOfFile: args[1]) else { fatalError("Unable to load the RAM64 SVG") }
// Core Graphics requires four-byte alignment even when the icon is opaque.
let mode: CGImageAlphaInfo = args[2] == "alpha" ? .premultipliedLast : .noneSkipLast
for target in args.dropFirst(3) {
    let size = Int(target)!
    let rect = NSRect(x: 0, y: 0, width: size, height: size)
    let canvas = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
        bytesPerRow: 4 * size, space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: mode.rawValue)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(cgContext: canvas, flipped: false)
    NSGraphicsContext.current?.imageInterpolation = .high
    icon.draw(in: rect, from: .zero, operation: .copy, fraction: 1)
    NSGraphicsContext.restoreGraphicsState()
    let pixels = canvas.data!.assumingMemoryBound(to: UInt8.self)
    let middle = 4 * ((size/2) * size + size/2)
    precondition(pixels[middle+1] > 100, "Missing diamond in rendered icon")
    let url = URL(fileURLWithPath: target + ".png")
    let destination = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil)!
    CGImageDestinationAddImage(destination, canvas.makeImage()!, nil)
    precondition(CGImageDestinationFinalize(destination))
}
