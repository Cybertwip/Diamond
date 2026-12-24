// Build ICNS directly from the portable launcher artwork.
import AppKit

let icon = NSImage(contentsOfFile: CommandLine.arguments[1])!
func word(_ n: Int) -> Data {
    withUnsafeBytes(of:UInt32(n).bigEndian) { Data($0) }
}
var chunks = Data()
for (key, px) in [("icp4",16),("ic11",32),("icp5",32),("ic12",64),("ic07",128),
                  ("ic13",256),("ic08",256),("ic14",512),("ic09",512),("ic10",1024)] {
    let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:px,pixelsHigh:px,bitsPerSample:8,
                               samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,
                               bytesPerRow:0,bitsPerPixel:0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)
    NSGraphicsContext.current?.imageInterpolation = .high
    icon.draw(in:NSRect(x:0,y:0,width:px,height:px))
    NSGraphicsContext.restoreGraphicsState()
    let png = rep.representation(using:.png,properties:[:])!
    if key == "ic10" && CommandLine.arguments.count > 3 {
        try png.write(to:URL(fileURLWithPath:CommandLine.arguments[3]))
    }
    chunks += Data(key.utf8) + word(png.count+8) + png
}
try (Data("icns".utf8)+word(chunks.count+8)+chunks).write(to:URL(fileURLWithPath:CommandLine.arguments[2]))
