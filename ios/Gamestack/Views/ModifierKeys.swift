import SwiftUI
import UIKit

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
