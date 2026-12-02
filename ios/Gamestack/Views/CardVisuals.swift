import SwiftUI

extension Color {
    static let platinum = Color(red: 0.81, green: 0.85, blue: 0.92)
    static let endless = Color(red: 0.25, green: 0.72, blue: 0.77)
    static let achievementRing = Color(red: 0.56, green: 0.51, blue: 1.0)
    static let wishlistGold = Color(red: 0.79, green: 0.64, blue: 0.29)
}

/// A rounded outline of the cover, from bottom centre and clockwise, so a trimmed stroke grows like a progress ring.
struct CoverRing: Shape {
    let radius: CGFloat

    func path(in rect: CGRect) -> Path {
        let r = radius
        var path = Path()
        path.move(to: CGPoint(x: rect.midX, y: rect.maxY))
        for (corner, next) in [(CGPoint(x: rect.minX, y: rect.maxY), CGPoint(x: rect.minX, y: rect.minY)),
                               (CGPoint(x: rect.minX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.minY)),
                               (CGPoint(x: rect.maxX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.maxY)),
                               (CGPoint(x: rect.maxX, y: rect.maxY), CGPoint(x: rect.midX, y: rect.maxY))] {
            path.addArc(tangent1End: corner, tangent2End: next, radius: r)
        }
        path.closeSubpath()
        return path
    }
}

/// The share of achievements or trophies earned, drawn around the cover.
struct AchievementRing: View {
    let percent: Int
    let platinum: Bool
    var cornerRadius: CGFloat = 10
    private let width: CGFloat = 2.5

    var body: some View {
        let shape = CoverRing(radius: cornerRadius - width / 2)
        ZStack {
            shape.stroke(.white.opacity(0.18), lineWidth: width)
            shape.trim(from: 0, to: CGFloat(min(max(percent, 0), 100)) / 100)
                .stroke(platinum ? Color.platinum : Color.achievementRing, style: StrokeStyle(lineWidth: width, lineCap: .round))
        }
        .padding(width / 2)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// The Wishlist mark: a folded gold corner with a bookmark, clipped by the cover's rounded corners.
struct WishlistFold: View {
    private struct Corner: Shape {
        func path(in rect: CGRect) -> Path {
            Path { $0.addLines([CGPoint(x: rect.minX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.maxY)]); $0.closeSubpath() }
        }
    }

    var body: some View {
        Corner()
            .fill(LinearGradient(colors: [.wishlistGold, .yellow], startPoint: .bottomLeading, endPoint: .topTrailing))
            .frame(width: 40, height: 40)
            .overlay(alignment: .topTrailing) {
                Image(systemName: "bookmark.fill").font(.system(size: 12)).foregroundStyle(Color(red: 0.23, green: 0.16, blue: 0.02)).padding(5)
            }
            .shadow(color: .black.opacity(0.25), radius: 2, x: -1, y: 1)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }
}

/// A platinum or endless cover is muted and washed with the tint, like the web tile.
enum CardTint {
    case platinum, endless

    var color: Color { self == .platinum ? .platinum : .endless }
    var saturation: Double { self == .platinum ? 0.7 : 0.85 }
    var strength: Double { self == .platinum ? 0.55 : 0.5 }
}

extension View {
    func cardTint(_ tint: CardTint?) -> some View {
        saturation(tint?.saturation ?? 1)
            .overlay { if let tint { tint.color.opacity(tint.strength).blendMode(.softLight).allowsHitTesting(false) } }
    }
}

/// The badge on a cover for a platinum or 100% game; the label tells VoiceOver which rule applies.
struct PlatinumMark: View {
    let label: String

    var body: some View {
        Image(systemName: "trophy.fill")
            .font(.caption2.weight(.bold))
            .foregroundStyle(Color(red: 0.11, green: 0.13, blue: 0.19))
            .padding(5)
            .background(Color.platinum, in: Circle())
            .shadow(color: Color.platinum.opacity(0.55), radius: 4)
            .accessibilityLabel(label)
    }
}

extension Card {
    var isEndless: Bool { target == "endless" }
    var tint: CardTint? { showsCompletionMark ? .platinum : (isEndless ? .endless : nil) }
    var platinumLabel: String { noAchievements == true ? ProgressText.noAchievements : "Platinum or 100% complete" }
}
