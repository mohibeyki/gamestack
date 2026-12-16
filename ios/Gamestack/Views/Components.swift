import SwiftUI

/// Full-screen error with a retry button; says so plainly when the server is unreachable.
struct ErrorStateView: View {
    let error: Error
    let retry: () -> Void

    private var unreachable: Bool { (error as? APIError)?.isUnreachable ?? false }

    var body: some View {
        ContentUnavailableView {
            Label(unreachable ? "Can't reach the server" : "Something went wrong",
                  systemImage: unreachable ? "wifi.exclamationmark" : "exclamationmark.triangle")
        } description: {
            Text(error.userMessage)
        } actions: {
            Button("Try again", action: retry).buttonStyle(.borderedProminent)
        }
    }
}

/// The toolbar's Refresh button; Cmd-R runs it.
struct RefreshButton: View {
    let action: () async -> Void

    var body: some View {
        Button { Task { await action() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
            .keyboardShortcut("r", modifiers: .command)
    }
}

/// A cover image loaded and downsampled by `ImageLoader` (memory plus the app's disk cache), with a tinted placeholder showing the title.
struct CoverImage: View {
    let url: URL?
    let title: String
    var cornerRadius: CGFloat = 10

    var body: some View {
        placeholder
            .overlay {
                if let url {
                    GeometryReader { proxy in
                        CachedImage(url: url, width: proxy.size.width)
                            .frame(width: proxy.size.width, height: proxy.size.height)
                            .clipped()
                    }
                }
            }
        .aspectRatio(3.0 / 4.0, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous).strokeBorder(.white.opacity(0.08)))
        .accessibilityHidden(true)
    }

    /// The tint is the only thing that sizes the cover; the icon and title sit in an overlay (so they can never push a
    /// small thumbnail bigger) and are left out when the cover is too narrow to read them.
    private var placeholder: some View {
        let hue = Double(title.unicodeScalars.reduce(0) { ($0 * 31 + Int($1.value)) % 360 }) / 360
        return Color(hue: hue, saturation: 0.35, brightness: 0.45)
            .overlay {
                GeometryReader { proxy in
                    if proxy.size.width >= 80 {
                        VStack(spacing: 6) {
                            Image(systemName: "gamecontroller").font(.title2)
                            Text(title).font(.caption2).multilineTextAlignment(.center).lineLimit(4)
                        }
                        .foregroundStyle(.white.opacity(0.85))
                        .padding(8)
                        .frame(width: proxy.size.width, height: proxy.size.height)
                    }
                }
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
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
        .foregroundStyle(.white)
        .padding(.horizontal, 6)
        .padding(.vertical, 3)
        .background(tint, in: Capsule())
    }
}

/// The stores a game is owned on, as small white logos in a pill on its cover.
struct StorePill: View {
    let stores: [String]

    var body: some View {
        HStack(spacing: 5) {
            ForEach(stores, id: \.self) { Image("store-\($0.lowercased())").resizable().scaledToFit().frame(width: 12, height: 12) }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 7)
        .padding(.vertical, 4)
        .background(.black.opacity(0.65), in: Capsule())
        .accessibilityHidden(true)
    }
}

struct StarRating: View {
    let rating: Int?
    var onChange: ((Int?) -> Void)?

    var body: some View {
        HStack(spacing: 4) {
            ForEach(1...5, id: \.self) { star in
                let filled = star <= (rating ?? 0)
                Button { onChange?(rating == star ? nil : star) } label: {
                    Image(systemName: filled ? "star.fill" : "star")
                        .foregroundStyle(filled ? Color.yellow : Color.secondary)
                        .frame(minWidth: 28, minHeight: 36)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(onChange == nil)
                .accessibilityLabel(star == 1 ? "1 star" : "\(star) stars")
                .accessibilityAddTraits(star == rating ? .isSelected : [])
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Your rating")
        .accessibilityValue(rating.map { "\($0) out of 5 stars" } ?? "Not rated")
    }
}

/// The statuses as menu buttons; `current` gets a checkmark and is disabled.
struct ColumnChoices: View {
    @Environment(LibraryStore.self) private var library
    var current: Int?
    let action: (Column) -> Void

    var body: some View {
        ForEach(library.columns) { column in
            Button { action(column) } label: {
                if column.id == current { Label(column.name, systemImage: "checkmark") } else { Text(column.name) }
            }
            .disabled(column.id == current)
        }
    }
}

extension View {
    /// The "Remove from your library?" confirmation shared by the grid, the context menu and the game detail.
    func removeConfirmation(of subject: String, several: Bool = false, isPresented: Binding<Bool>, remove: @escaping () -> Void) -> some View {
        confirmationDialog("Remove \(subject) from your library?", isPresented: isPresented, titleVisibility: .visible) {
            Button("Remove from library", role: .destructive, action: remove)
        } message: {
            Text(several ? "Syncs won't add them back. Add them again later to restore their notes, ratings and finish dates."
                         : "Syncs won't add it back. Add it again later to restore its notes, rating and finish date.")
        }
    }
}

/// The cover grid shared by the Library and Home.
struct TileGrid<Content: View>: View {
    @ScaledMetric(relativeTo: .body) private var tileMinimum: CGFloat = 120
    @ViewBuilder let content: Content

    var body: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: min(tileMinimum, 170), maximum: 200), spacing: 14, alignment: .top)], spacing: 20) { content }
            .padding(.horizontal)
            .padding(.vertical, 12)
    }
}

/// A quiet nudge when a store sign-in has expired (or, for PlayStation, runs out within a week). Each can be closed until the next launch;
/// Reconnect opens the Account screen, as the web's link does.
struct ReconnectNotices: View {
    enum Store: String { case psn, gog }

    let stores: [Store]
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window

    private func text(_ store: Store) -> String? {
        switch store {
        case .psn: ConnectionNotice.psn(library.integrations?.psn)
        case .gog: ConnectionNotice.gog(library.integrations?.gog)
        }
    }

    var body: some View {
        ForEach(stores.filter { !library.dismissedNotices.contains($0.rawValue) && text($0) != nil }, id: \.rawValue) { store in
            HStack(spacing: 10) {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Color.warningText).accessibilityHidden(true)
                Text(text(store) ?? "").font(.footnote)
                Spacer(minLength: 4)
                Button("Reconnect") { window.destination = .account }
                    .font(.footnote.weight(.semibold))
                Button { library.dismissNotice(store.rawValue) } label: { Image(systemName: "xmark").font(.footnote.weight(.semibold)) }
                    .accessibilityLabel("Dismiss \(store == .psn ? "PlayStation" : "GOG") notice")
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(.orange.opacity(0.2), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .padding(.horizontal)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("notice-\(store.rawValue)")
        }
    }
}

extension Color {
    private static func adaptive(light: UIColor, dark: UIColor) -> Color {
        Color(uiColor: UIColor { $0.userInterfaceStyle == .dark ? dark : light })
    }

    static let successText = adaptive(light: UIColor(red: 0.08, green: 0.45, blue: 0.18, alpha: 1), dark: .systemGreen)
    static let warningText = adaptive(light: UIColor(red: 0.62, green: 0.30, blue: 0, alpha: 1), dark: .systemOrange)
    static let errorText = adaptive(light: UIColor(red: 0.74, green: 0.09, blue: 0.09, alpha: 1), dark: .systemRed)
}

/// A result line (saved, failed) that VoiceOver speaks when it appears or changes.
struct StatusMessage: View {
    enum Kind {
        case success, error, info

        var color: Color {
            switch self {
            case .success: .successText
            case .error: .errorText
            case .info: .secondary
            }
        }

        var symbol: String { self == .success ? "checkmark.circle" : "exclamationmark.triangle" }
    }

    let text: String
    let kind: Kind

    init(_ text: String, _ kind: Kind) {
        self.text = text
        self.kind = kind
    }

    var body: some View {
        Label(text, systemImage: kind.symbol)
            .foregroundStyle(kind.color)
            .onAppear(perform: announce)
            .onChange(of: text, announce)
    }

    private func announce() { UIAccessibility.post(notification: .announcement, argument: text) }
}

/// Lays children in a row, or in a column at accessibility text sizes where a row would truncate.
struct ReflowStack<Content: View>: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    var alignment: VerticalAlignment = .center
    var spacing: CGFloat = 8
    @ViewBuilder var content: Content

    var body: some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: spacing)) : AnyLayout(HStackLayout(alignment: alignment, spacing: spacing))
        layout { content }
    }
}

struct ActionRowButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .labelStyle(ActionRowLabelStyle())
            .foregroundStyle(configuration.role == .destructive ? Color.red : Color.accentColor)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .contentShape(Rectangle())
            .background(configuration.isPressed ? Color.primary.opacity(0.1) : .clear)
    }
}

private struct ActionRowLabelStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 12) {
            configuration.icon.frame(width: 22)
            configuration.title.multilineTextAlignment(.leading)
        }
    }
}
