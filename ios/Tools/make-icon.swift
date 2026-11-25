// Generates the 1024px app icon (violet gradient + white gamepad mark, like frontend/public/favicon.svg).
// Run: swift ios/Tools/make-icon.swift ios/Gamestack/Assets.xcassets/AppIcon.appiconset/AppIcon.png
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

let size = 1024
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon.png"
let space = CGColorSpace(name: CGColorSpace.sRGB)!
let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: 0, space: space,
                    bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!

// Background gradient (top-left to bottom-right).
let colors = [CGColor(red: 0x8f / 255, green: 0x82 / 255, blue: 1, alpha: 1),
              CGColor(red: 0x6e / 255, green: 0x5c / 255, blue: 0xf0 / 255, alpha: 1)] as CFArray
let gradient = CGGradient(colorsSpace: space, colors: colors, locations: [0, 1])!
ctx.drawLinearGradient(gradient, start: CGPoint(x: 0, y: CGFloat(size)), end: CGPoint(x: CGFloat(size), y: 0), options: [])

// Gamepad body: a wide rounded rectangle with two lower grips.
let white = CGColor(gray: 1, alpha: 1)
ctx.setStrokeColor(white)
ctx.setFillColor(white)
ctx.setLineWidth(52)
ctx.setLineCap(.round)
ctx.setLineJoin(.round)

let body = CGMutablePath()
body.addRoundedRect(in: CGRect(x: 214, y: 400, width: 596, height: 280), cornerWidth: 130, cornerHeight: 130)
let gripL = CGPath(ellipseIn: CGRect(x: 214, y: 290, width: 190, height: 250), transform: nil)
let gripR = CGPath(ellipseIn: CGRect(x: 620, y: 290, width: 190, height: 250), transform: nil)
let union = CGMutablePath()
union.addPath(body); union.addPath(gripL); union.addPath(gripR)
// Stroke only the outline of the combined shape by clipping out the interior of each part's overlap.
ctx.addPath(union)
ctx.strokePath()
// Hide the interior strokes where shapes overlap by repainting the gradient inside, then redraw details.
ctx.saveGState()
let inner = CGMutablePath()
inner.addRoundedRect(in: CGRect(x: 240, y: 426, width: 544, height: 228), cornerWidth: 104, cornerHeight: 104)
inner.addEllipse(in: CGRect(x: 240, y: 316, width: 138, height: 200))
inner.addEllipse(in: CGRect(x: 646, y: 316, width: 138, height: 200))
ctx.addPath(inner)
ctx.clip()
ctx.drawLinearGradient(gradient, start: CGPoint(x: 0, y: CGFloat(size)), end: CGPoint(x: CGFloat(size), y: 0), options: [])
ctx.restoreGState()

// D-pad.
ctx.setLineWidth(46)
ctx.move(to: CGPoint(x: 332, y: 540)); ctx.addLine(to: CGPoint(x: 438, y: 540))
ctx.move(to: CGPoint(x: 385, y: 487)); ctx.addLine(to: CGPoint(x: 385, y: 593))
ctx.strokePath()
// Buttons.
ctx.fillEllipse(in: CGRect(x: 600, y: 508, width: 56, height: 56))
ctx.fillEllipse(in: CGRect(x: 676, y: 556, width: 56, height: 56))

let image = ctx.makeImage()!
let url = URL(fileURLWithPath: out) as CFURL
let dest = CGImageDestinationCreateWithURL(url, UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dest, image, nil)
precondition(CGImageDestinationFinalize(dest))
print("wrote \(out)")
