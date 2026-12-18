// Edge glow: an orange glow along all screen edges, styled by the assistant's state.
//
// Performance: a single transparent full-screen window with screen-sized gradients behind masks made macOS
// redraw everything at 60 fps (any running animation, even "breathing", cost +30–38 % GPU; preferredFrameRateRange
// is ignored on macOS). So: four narrow strips along the edges (the screen centre is untouched), an own timer
// (12 fps, APP_GLOW_FPS) drives rotation + breathing, invisible layers are switched off, nothing runs while asleep.

import AppKit
import CoreImage
import QuartzCore

let ciContext = CIContext(options: [.useSoftwareRenderer: false])

/// Soft ring mask along the edge, blurred with CoreImage, once per screen size.
func ringMask(size: CGSize, width: CGFloat, blur: CGFloat, radius: CGFloat, scale: CGFloat) -> CGImage? {
    let w = Int(size.width * scale), h = Int(size.height * scale)
    guard w > 0, h > 0, let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                            space: CGColorSpaceCreateDeviceRGB(),
                                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
    let rect = CGRect(x: 0, y: 0, width: CGFloat(w), height: CGFloat(h))
    ctx.setStrokeColor(CGColor(gray: 1, alpha: 1))
    ctx.setLineWidth(width * scale * 2)  // half of the line lies outside -> visible = width
    ctx.addPath(CGPath(roundedRect: rect, cornerWidth: radius * scale, cornerHeight: radius * scale, transform: nil))
    ctx.strokePath()
    guard let raw = ctx.makeImage() else { return nil }
    if blur <= 0 { return raw }
    let image = CIImage(cgImage: raw).clampedToExtent()   // the edge stays bright, blur only inwards
        .applyingGaussianBlur(sigma: Double(blur * scale))
        .cropped(to: CIImage(cgImage: raw).extent)
    return ciContext.createCGImage(image, from: image.extent)
}

let glowFPS = Double(ProcessInfo.processInfo.environment["APP_GLOW_FPS"] ?? "") ?? 12
/// "listening" is the most common awake state and rotates slowly -> fewer frames are enough
let glowFPSListening = Double(ProcessInfo.processInfo.environment["APP_GLOW_FPS_LISTENING"] ?? "") ?? 8

final class EdgeGlow {
    // aura, soft, edge. Strip width chosen so the wide aura is < 0.5 % at the strip's inner border
    // (34 + 2.6 × 70 ≈ 215 pt) – otherwise a cut line would be visible.
    static let layers: [(width: CGFloat, blur: CGFloat)] = [(34, 70), (14, 26), (2.5, 2.5)]
    static let band: CGFloat = 215
    var windows: [NSWindow] = []
    var roots: [CALayer] = []                   // one per strip (opacity = breathing)
    var holders: [[CALayer]] = [[], [], []]     // [layer][strip]
    var gradients: [CAGradientLayer] = []
    var spin: [(g: CAGradientLayer, centre: CGPoint, sx: CGFloat, sy: CGFloat)] = []
    var state = AssistantState.sleeping
    var hideLayers: DispatchWorkItem?
    var timer: Timer?
    var angle = Double.pi / 2          // start angle of the sweep (top), turns clockwise
    var breathTime = 0.0
    var lastTick = CACurrentMediaTime()
    var breatheFrom = 0.0

    init(screen: NSScreen) {
        let f = screen.frame, g = f.size, scale = screen.backingScaleFactor
        let b = min(EdgeGlow.band, floor(g.height / 2), floor(g.width / 2))
        let strips = [CGRect(x: 0, y: g.height - b, width: g.width, height: b),        // top
                      CGRect(x: 0, y: 0, width: g.width, height: b),                    // bottom
                      CGRect(x: 0, y: b, width: b, height: g.height - 2 * b),           // left
                      CGRect(x: g.width - b, y: b, width: b, height: g.height - 2 * b)] // right
        let maskScales: [CGFloat] = [0.5, 1, scale]
        let masks = zip(EdgeGlow.layers, maskScales).map { l, s in
            (image: ringMask(size: g, width: l.width, blur: l.blur, radius: 14, scale: s), scale: s)
        }

        for strip in strips {
            let w = NSWindow(contentRect: strip.offsetBy(dx: f.minX, dy: f.minY), styleMask: .borderless,
                             backing: .buffered, defer: false)
            w.setFrame(strip.offsetBy(dx: f.minX, dy: f.minY), display: false)
            w.isOpaque = false
            w.backgroundColor = .clear
            w.hasShadow = false
            w.ignoresMouseEvents = true
            w.level = .screenSaver
            w.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
            w.sharingType = Args.share ? .readOnly : .none
            w.isReleasedWhenClosed = false
            let view = NSView(frame: NSRect(origin: .zero, size: strip.size))
            view.wantsLayer = true
            let root = CALayer()
            view.layer = root
            root.frame = CGRect(origin: .zero, size: strip.size)
            root.opacity = 0
            w.contentView = view

            for (i, mask) in masks.enumerated() {
                let holder = CALayer()
                holder.frame = root.bounds
                holder.opacity = 0
                holder.isHidden = true
                let m = CALayer()
                m.frame = holder.bounds
                // only this strip's part of the mask (image coordinates: top left = 0,0)
                let s = mask.scale
                m.contents = mask.image?.cropping(to: CGRect(x: strip.minX * s, y: (g.height - strip.maxY) * s,
                                                             width: strip.width * s, height: strip.height * s).integral)
                m.contentsGravity = .resize
                holder.mask = m
                // Gradient only as large as the strip; its centre = screen centre (may lie outside).
                // Only the start angle (endPoint) turns, not a huge layer.
                let gradient = CAGradientLayer()
                gradient.type = .conic
                gradient.frame = holder.bounds
                let centre = CGPoint(x: (g.width / 2 - strip.minX) / strip.width, y: (g.height / 2 - strip.minY) / strip.height)
                gradient.startPoint = centre
                gradient.endPoint = CGPoint(x: centre.x, y: centre.y + 100 / strip.height)
                gradient.colors = AssistantState.listening.colors
                spin.append((gradient, centre, 100 / strip.width, 100 / strip.height))
                holder.addSublayer(gradient)
                root.addSublayer(holder)
                holders[i].append(holder)
                gradients.append(gradient)
            }
            windows.append(w)
            roots.append(root)
        }
    }

    /// One tick: turn the start angle + breathe (cosine between "to" and "from"), no implicit animations.
    func tick() {
        let now = CACurrentMediaTime()
        let dt = min(now - lastTick, 0.25)
        lastTick = now
        let style = state.style
        angle -= dt * Double(style.speed) * Settings.motion * 2 * Double.pi / 9   // one turn = 9 s at speed 1
        breathTime += dt
        let breath = 0.5 + 0.5 * cos(Double.pi * breathTime / style.breath)        // 1 -> 0 -> 1 in 2 × breath
        // pulse: how deep it sinks from the brightest point ("to"); brightness: overall opacity
        let depth = Double(style.to - style.from) * Settings.pulse * (1 - breath)
        let opacity = Float(max(0, min(1, (Double(style.to) - depth) * min(Settings.brightness, 1))))
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for d in spin {
            d.g.endPoint = CGPoint(x: d.centre.x + CGFloat(cos(angle)) * d.sx, y: d.centre.y + CGFloat(sin(angle)) * d.sy)
        }
        if CACurrentMediaTime() > breatheFrom { roots.forEach { $0.opacity = opacity } }
        CATransaction.commit()
    }

    /// Opacity of the three layers (aura, soft, edge); brightness above 100 % makes them stronger
    static func layerOpacity(_ style: (soft: Float, edge: Float, aura: Float, speed: Float, from: Float, to: Float,
                                       breath: Double)) -> [Float] {
        let k = Float(max(Settings.brightness, 1))
        return [min(1, style.aura * k), min(1, style.soft * k), min(1, style.edge * k)]
    }

    /// Slider changed in the hub -> apply at once (without the wake-up flash)
    func settingsChanged() {
        guard state != .sleeping else { return }
        let style = state.style
        let d = EdgeGlow.layerOpacity(style)
        CATransaction.begin()
        CATransaction.setAnimationDuration(0.15)
        for (i, layer) in holders.enumerated() {
            for h in layer {
                if d[i] > 0 { h.isHidden = false }
                h.opacity = d[i]
            }
        }
        roots.forEach { $0.opacity = style.to * Float(min(Settings.brightness, 1)) }
        CATransaction.commit()
        startTimer()
    }

    func startTimer() {
        // completely still (no motion, no pulse): no timer at all -> saves GPU
        if Settings.motion < 0.01 && Settings.pulse < 0.01 { stopTimer(); return }
        let fps = state == .listening ? glowFPSListening : glowFPS
        if let t = timer, abs(t.timeInterval - 1 / fps) < 0.001 { return }
        timer?.invalidate()
        lastTick = CACurrentMediaTime()
        let t = Timer(timeInterval: 1 / fps, repeats: true) { [weak self] _ in self?.tick() }
        t.tolerance = 0.2 / fps
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    func stopTimer() {
        timer?.invalidate()
        timer = nil
    }

    func set(_ new: AssistantState) {
        guard new != state else { return }
        let old = state
        state = new
        let style = new.style
        hideLayers?.cancel()
        if new == .sleeping {
            CATransaction.begin()
            CATransaction.setAnimationDuration(0.45)
            CATransaction.setCompletionBlock { [weak self] in
                guard let self = self, self.state == .sleeping else { return }
                self.windows.forEach { $0.orderOut(nil) }     // draw nothing while asleep
                self.holders.joined().forEach { $0.isHidden = true }
                self.stopTimer()
            }
            roots.forEach { $0.opacity = 0 }
            CATransaction.commit()
            return
        }
        if old == .sleeping { windows.forEach { $0.orderFrontRegardless() } }
        let opacity = EdgeGlow.layerOpacity(style)
        CATransaction.begin()
        CATransaction.setAnimationDuration(0.35)
        for (i, layer) in holders.enumerated() {
            for h in layer {
                if opacity[i] > 0 || old == .sleeping { h.isHidden = false }
                h.opacity = opacity[i]
            }
        }
        for g in gradients { g.colors = new.colors }
        for r in roots { r.opacity = style.to * Float(min(Settings.brightness, 1)) }
        CATransaction.commit()
        // breathing starts at the top ("to") after the cross-fade; the timer turns + breathes (see tick)
        breathTime = 0
        breatheFrom = CACurrentMediaTime() + 0.35
        startTimer()
        if old == .sleeping {
            // waking up: flash once ("now it listens"), then settle into the state
            for h in holders[0] {
                let flash = CAKeyframeAnimation(keyPath: "opacity")
                flash.values = [0, 1, 0.9, style.aura]
                flash.keyTimes = [0, 0.25, 0.5, 1]
                flash.duration = 0.9
                h.add(flash, forKey: "flash")
            }
        }
        // switch layers with opacity 0 off completely after the cross-fade (saves GPU)
        let work = DispatchWorkItem { [weak self] in
            guard let self = self, self.state == new else { return }
            for (i, layer) in self.holders.enumerated() where opacity[i] == 0 { layer.forEach { $0.isHidden = true } }
        }
        hideLayers = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.0, execute: work)
    }

    func remove() {
        stopTimer()
        windows.forEach { $0.orderOut(nil) }
    }
}
