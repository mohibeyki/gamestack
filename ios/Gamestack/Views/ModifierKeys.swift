import SwiftUI
import UIKit

/// The modifier keys (Cmd, Shift) held when the last touch or click began. SwiftUI has no way to read them on iOS, so a
/// zero-size view adds a pass-through recognizer to its window that records them at touch-down; a cover reads them
/// when its button fires (iPad with a keyboard, Mac "Designed for iPad" with a mouse).
@MainActor
enum ModifierKeys {
    static var flags: UIKeyModifierFlags = []
}

struct ModifierTracker: UIViewRepresentable {
    func makeUIView(context: Context) -> UIView { TrackerView() }
    func updateUIView(_ view: UIView, context: Context) {}

    private final class TrackerView: UIView, UIGestureRecognizerDelegate {
        private lazy var recognizer: UILongPressGestureRecognizer = {
            let r = UILongPressGestureRecognizer(target: self, action: #selector(touched(_:)))
            r.minimumPressDuration = 0
            r.allowableMovement = .greatestFiniteMagnitude
            r.cancelsTouchesInView = false
            r.delaysTouchesBegan = false
            r.delaysTouchesEnded = false
            r.delegate = self
            return r
        }()

        override func didMoveToWindow() {
            super.didMoveToWindow()
            recognizer.view?.removeGestureRecognizer(recognizer)
            window?.addGestureRecognizer(recognizer)
        }

        override func removeFromSuperview() {
            recognizer.view?.removeGestureRecognizer(recognizer)
            super.removeFromSuperview()
        }

        @objc private func touched(_ recognizer: UILongPressGestureRecognizer) {
            if recognizer.state == .began { ModifierKeys.flags = recognizer.modifierFlags }
        }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }
    }
}
