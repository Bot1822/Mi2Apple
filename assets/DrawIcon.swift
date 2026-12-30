// Run from the project root with swift assets/DrawIcon.swift.
import AppKit

func color(_ rgb: Int, _ alpha: CGFloat = 1) -> NSColor {
  NSColor(
    srgbRed: CGFloat(rgb >> 16) / 255, green: CGFloat((rgb >> 8) & 255) / 255,
    blue: CGFloat(rgb & 255) / 255, alpha: alpha)
}
func fill(_ path: NSBezierPath, _ c: NSColor) {
  c.setFill()
  path.fill()
}
func gradient(_ path: NSBezierPath, _ colors: [Int], _ angle: CGFloat = -90) {
  NSGradient(colors: colors.map { color($0) })!.draw(in: path, angle: angle)
}
func shadow(_ amount: CGFloat, _ offset: CGFloat, _ block: () -> Void) {
  NSGraphicsContext.saveGraphicsState()
  let s = NSShadow()
  s.shadowColor = color(0x432141, 0.34)
  s.shadowBlurRadius = amount
  s.shadowOffset = NSSize(width: 0, height: -offset)
  s.set()
  block()
  NSGraphicsContext.restoreGraphicsState()
}
func box(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat, _ r: CGFloat)
  -> NSBezierPath
{
  NSBezierPath(
    roundedRect: NSRect(x: x, y: y, width: width, height: height), xRadius: r, yRadius: r)
}

func draw(_ n: Int) {
  let tiny = n <= 32
  let tile = box(100, 100, 824, 824, 187)
  shadow(26, 14) { fill(tile, color(0xf26a22)) }
  gradient(tile, [0xffb443, 0xff7125, 0xf2462a], -68)
  NSGraphicsContext.saveGraphicsState()
  tile.addClip()
  color(0xffffff, 0.27).setStroke()
  tile.lineWidth = 10
  tile.stroke()
  NSGraphicsContext.restoreGraphicsState()

  NSGraphicsContext.saveGraphicsState()
  let transform = NSAffineTransform()
  transform.translateX(by: 494, yBy: 526)
  transform.rotate(byDegrees: 9)
  transform.concat()
  let card = box(-287, -250, 574, 500, 84)
  shadow(24, 16) { fill(card, .white) }
  gradient(card, [0xffffff, 0xfff3df], -95)
  let sky = box(-249, -212, 498, 424, 52)
  sky.addClip()
  gradient(sky, [0x1195fa, 0x62d3ff, 0xc0f5ff])
  fill(NSBezierPath(ovalIn: NSRect(x: -183, y: 27, width: 121, height: 121)), color(0xfff7bc))
  let ridge = NSBezierPath()
  ridge.move(to: NSPoint(x: -250, y: -174))
  ridge.line(to: NSPoint(x: 40, y: 85))
  ridge.curve(
    to: NSPoint(x: 111, y: 86), controlPoint1: NSPoint(x: 66, y: 108),
    controlPoint2: NSPoint(x: 88, y: 107))
  ridge.line(to: NSPoint(x: 255, y: -48))
  ridge.line(to: NSPoint(x: 255, y: -230))
  ridge.line(to: NSPoint(x: -250, y: -230))
  ridge.close()
  gradient(ridge, [0x375cd9, 0x12276e])
  let front = NSBezierPath()
  front.move(to: NSPoint(x: -260, y: -56))
  front.curve(
    to: NSPoint(x: 255, y: -193), controlPoint1: NSPoint(x: -72, y: 78),
    controlPoint2: NSPoint(x: -17, y: -172))
  front.line(to: NSPoint(x: 255, y: -222))
  front.line(to: NSPoint(x: -260, y: -222))
  front.close()
  gradient(front, [0x44e3d6, 0x04a4c2], -66)
  NSGraphicsContext.restoreGraphicsState()

  let ring = NSBezierPath(ovalIn: NSRect(x: 520, y: 152, width: 348, height: 348))
  shadow(18, 12) { fill(ring, .white) }
  let badge = NSBezierPath(ovalIn: NSRect(x: 540, y: 172, width: 308, height: 308))
  gradient(badge, [0x246afa, 0x0b328c], -65)
  let arrow = NSBezierPath()
  arrow.lineCapStyle = .round
  arrow.lineJoinStyle = .round
  arrow.lineWidth = tiny ? 52 : 40
  arrow.move(to: NSPoint(x: 607, y: 326))
  arrow.line(to: NSPoint(x: 776, y: 326))
  arrow.move(to: NSPoint(x: 707, y: 397))
  arrow.line(to: NSPoint(x: 778, y: 326))
  arrow.line(to: NSPoint(x: 707, y: 255))
  NSColor.white.setStroke()
  arrow.stroke()
}

let directory = URL(fileURLWithPath: ".build/AppIcon.iconset")
try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
  for scale in [1, 2] {
    let n = size * scale
    let bitmap = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: n, pixelsHigh: n, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    NSGraphicsContext.current!.cgContext.scaleBy(x: CGFloat(n) / 1024, y: CGFloat(n) / 1024)
    draw(n)
    NSGraphicsContext.restoreGraphicsState()
    let file = "icon_\(size)x\(size)" + (scale == 2 ? "@2x" : "") + ".png"
    let bytes = bitmap.representation(using: .png, properties: [:])!
    try bytes.write(to: directory.appendingPathComponent(file))
    if n == 256 { try bytes.write(to: URL(fileURLWithPath: "assets/icon.png")) }
  }
}
