import SwiftUI

/// "What should I play next?": a random game from the Playlist (else Owned), skipping finished ones. Mirrors the web sheet.
struct PickView: View {
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @Environment(\.dismiss) private var dismiss
    @State private var shortOnly = false
    @State private var card: Card?
    @State private var started = false

    private var candidates: (cards: [Card], source: String) { LibraryLogic.pickCandidates(in: library.columns) }
    private var pool: [Card] { shortOnly ? candidates.cards.filter { $0.game.isShort } : candidates.cards }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("FROM YOUR \(candidates.source.uppercased())")
                        .font(.caption.weight(.semibold)).foregroundStyle(.secondary).tracking(0.8)
                    Text("How about…").font(.largeTitle.bold())
                    Toggle("Short games only (under \(Int(TimeToBeat.shortHours)) h)", isOn: $shortOnly)
                        .accessibilityIdentifier("pick-short")
                    if let card {
                        suggestion(card)
                    } else {
                        ContentUnavailableView {
                            Label(shortOnly ? "No short games here yet" : "Nothing to pick yet", systemImage: shortOnly ? "hourglass" : "dice")
                        } description: {
                            Text(shortOnly ? "Time to beat comes from IGDB and fills in over time."
                                           : "There are no unfinished games in your Playlist or Owned.")
                        }
                        .accessibilityIdentifier("pick-empty")
                    }
                    ReflowStack(spacing: 12) {
                        Button { draw(avoiding: card?.id) } label: { Label("Another", systemImage: "dice").frame(maxWidth: .infinity) }
                            .buttonStyle(.bordered)
                            .disabled(pool.count < 2)
                            .accessibilityIdentifier("pick-another")
                        Button { open() } label: { Text("Open game").frame(maxWidth: .infinity) }
                            .buttonStyle(.borderedProminent)
                            .disabled(card == nil)
                            .accessibilityIdentifier("pick-open")
                    }
                    .controlSize(.large)
                }
                .padding()
                .frame(maxWidth: 560)
                .frame(maxWidth: .infinity)
            }
            .navigationTitle("Pick for me")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            .onAppear {
                guard !started else { return }
                started = true
                draw(avoiding: nil)
            }
            .onChange(of: shortOnly) {
                // Keep the current game when it still qualifies, else draw again.
                if let card, pool.contains(where: { $0.id == card.id }) { return }
                draw(avoiding: nil)
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func suggestion(_ card: Card) -> some View {
        let hours = card.hoursPlayed
        let facts = [card.game.releaseDate.map { String($0.prefix(4)) }, card.storeLabel,
                     hours.flatMap { $0 > 0 ? "\(Format.hours($0)) played" : "Unplayed" }].compactMap { $0 }
        return ReflowStack(alignment: .top, spacing: 16) {
            CoverImage(url: card.coverURL, title: card.game.name, cornerRadius: 12)
                .frame(width: 130)
                .shadow(radius: 5, y: 2)
            VStack(alignment: .leading, spacing: 6) {
                Text(card.game.name).font(.title3.bold()).accessibilityIdentifier("pick-title")
                Text(facts.joined(separator: " · ")).font(.subheadline).foregroundStyle(.secondary)
                if let beat = Format.timeToBeat(card.game.timeToBeat) {
                    Label("Time to beat: \(beat)", systemImage: "hourglass").font(.subheadline).foregroundStyle(.secondary)
                }
            }
        }
        .accessibilityElement(children: .contain)
    }

    private func draw(avoiding avoid: Int?) {
        var generator = SystemRandomNumberGenerator()
        card = LibraryLogic.pick(from: pool, avoiding: avoid, using: &generator)
    }

    private func open() {
        guard let card else { return }
        dismiss()
        window.path.append(card.igdbId)
    }
}
