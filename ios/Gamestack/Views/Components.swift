import SwiftUI

/// Full-screen error with a retry button; says so plainly when the server is unreachable.
struct ErrorStateView: View {
    let message: String
    var unreachable = false
    let retry: () -> Void

    var body: some View {
        ContentUnavailableView {
            Label(unreachable ? "Can't reach the server" : "Something went wrong",
                  systemImage: unreachable ? "wifi.exclamationmark" : "exclamationmark.triangle")
        } description: {
            Text(message)
        } actions: {
            Button("Try again", action: retry).buttonStyle(.borderedProminent)
        }
    }
}

/// A cover image loaded through the shared URLCache, with a tinted placeholder showing the title.
struct CoverImage: View {
    let url: URL?
    let title: String
    var cornerRadius: CGFloat = 10

    var body: some View {
        ZStack {
            placeholder
            if let url {
                AsyncImage(url: url, transaction: Transaction(animation: .easeIn(duration: 0.15))) { phase in
                    switch phase {
                    case .success(let image): image.resizable().scaledToFill()
                    default: Color.clear
                    }
                }
            }
        }
        .aspectRatio(3.0 / 4.0, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous).strokeBorder(.white.opacity(0.08)))
        .accessibilityHidden(true)
    }

    private var placeholder: some View {
        let hue = Double(title.unicodeScalars.reduce(0) { ($0 * 31 + Int($1.value)) % 360 }) / 360
        return ZStack {
            Color(hue: hue, saturation: 0.35, brightness: 0.45)
            VStack(spacing: 6) {
                Image(systemName: "gamecontroller").font(.title2)
                Text(title).font(.caption2).multilineTextAlignment(.center).lineLimit(4)
            }
            .foregroundStyle(.white.opacity(0.85))
            .padding(8)
        }
    }
}

/// Small pill used for badges on covers and in the detail screen.
struct Badge: View {
    let text: String
    var systemImage: String?
    var tint: Color = .black.opacity(0.65)

    var body: some View {
        HStack(spacing: 3) {
            if let systemImage { Image(systemName: systemImage).imageScale(.small) }
            Text(text)
        }
        .font(.caption2.weight(.semibold))
        .foregroundStyle(.white)
        .padding(.horizontal, 6)
        .padding(.vertical, 3)
        .background(tint, in: Capsule())
    }
}

struct StarRating: View {
    let rating: Int?
    var onChange: ((Int?) -> Void)?

    var body: some View {
        HStack(spacing: 4) {
            ForEach(1...5, id: \.self) { star in
                let filled = star <= (rating ?? 0)
                Image(systemName: filled ? "star.fill" : "star")
                    .foregroundStyle(filled ? Color.yellow : Color.secondary)
                    .onTapGesture { onChange?(rating == star ? nil : star) }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Your rating")
        .accessibilityValue(rating.map { "\($0) out of 5 stars" } ?? "Not rated")
        .accessibilityAdjustableAction { direction in
            guard let onChange else { return }
            switch direction {
            case .increment: onChange(min(5, (rating ?? 0) + 1))
            case .decrement: onChange((rating ?? 0) <= 1 ? nil : (rating ?? 0) - 1)
            @unknown default: break
            }
        }
    }
}
