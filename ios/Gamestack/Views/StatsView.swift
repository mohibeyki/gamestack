import Charts
import SwiftUI

struct StatsView: View {
    @Environment(AppModel.self) private var app
    @State private var stats: Stats?
    @State private var error: String?
    @State private var unreachable = false

    var body: some View {
        Group {
            if let stats { content(stats) }
            else if let error { ErrorStateView(message: error, unreachable: unreachable) { Task { await load() } } }
            else { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
        }
        .navigationTitle("Stats")
        .task { await load() }
        .refreshable { await load() }
        .toolbar {
            Button { Task { await load() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .keyboardShortcut("r", modifiers: .command)
        }
    }

    private func content(_ stats: Stats) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 12, alignment: .top)], spacing: 12) {
                    tile("Games", "\(stats.gameCount)", "In your library")
                    tile("Playtime", Format.playtime(minutes: stats.playtime.totalMinutes),
                         "Across \(stats.playtime.playedGames) played game\(stats.playtime.playedGames == 1 ? "" : "s")")
                    tile("Finished", "\(stats.finishedCount)", "Finished or completed")
                    tile("Platinum / 100%", "\(stats.perfectCount)", "Every trophy or achievement")
                    tile("Average rating", stats.ratings.average.map { String(format: "%.1f / 5", $0) } ?? "—", "\(stats.ratings.rated) rated")
                }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 320), spacing: 16, alignment: .top)], spacing: 16) {
                    panel("Games per status") {
                        Chart(stats.columnCounts) { item in
                            BarMark(x: .value("Games", item.count), y: .value("Status", item.name))
                                .annotation(position: .trailing) { Text("\(item.count)").font(.caption).foregroundStyle(.secondary) }
                        }
                        .chartYScale(domain: stats.columnCounts.map(\.name))
                        .frame(height: CGFloat(max(stats.columnCounts.count, 1)) * 32 + 16)
                    }
                    panel("Games per store") {
                        let stores = [("Steam", stats.storeCounts.steam), ("PlayStation", stats.storeCounts.playstation), ("GOG", stats.storeCounts.gog)]
                        Chart(stores, id: \.0) { store in
                            BarMark(x: .value("Games", store.1), y: .value("Store", store.0))
                                .annotation(position: .trailing) { Text("\(store.1)").font(.caption).foregroundStyle(.secondary) }
                        }
                        .frame(height: 3 * 36 + 16)
                    }
                    panel("Playtime by store") {
                        if stats.playtime.totalMinutes > 0 {
                            let stores = [("Steam", stats.playtime.steamMinutes), ("PlayStation", stats.playtime.playstationMinutes)]
                            Chart(stores, id: \.0) { store in
                                BarMark(x: .value("Hours", Double(store.1) / 60), y: .value("Store", store.0))
                                    .annotation(position: .trailing) { Text(Format.playtime(minutes: store.1)).font(.caption).foregroundStyle(.secondary) }
                            }
                            .frame(height: 2 * 40 + 16)
                        } else {
                            empty("No playtime yet. Sync Steam or PlayStation to see it here.")
                        }
                    }
                    panel("Your ratings") {
                        if stats.ratings.rated > 0 {
                            Chart(stats.ratings.distribution) { star in
                                BarMark(x: .value("Stars", "\(star.stars) ★"), y: .value("Games", star.count))
                                    .foregroundStyle(.yellow.gradient)
                            }
                            .frame(height: 160)
                            Text("\(stats.ratings.unrated) unrated").font(.footnote).foregroundStyle(.secondary)
                        } else {
                            empty("You have not rated any games yet.")
                        }
                    }
                    panel("Finished per year") {
                        if stats.finishedByYear.isEmpty {
                            empty("Add finish dates to your games to see them here.")
                        } else {
                            Chart(stats.finishedByYear) { year in
                                BarMark(x: .value("Year", String(year.year)), y: .value("Games", year.count))
                                    .annotation(position: .top) { Text("\(year.count)").font(.caption).foregroundStyle(.secondary) }
                            }
                            .frame(height: 160)
                        }
                    }
                    if let ach = stats.achievements, ach.total > 0 {
                        panel("Achievements") {
                            Text("\(ach.unlocked) of \(ach.total) unlocked")
                                .font(.subheadline).foregroundStyle(.secondary)
                            ProgressView(value: Double(ach.unlocked), total: Double(max(ach.total, 1)))
                            Text("Unlocks per month").font(.footnote.weight(.semibold)).padding(.top, 4)
                            Chart(ach.byMonth) { month in
                                BarMark(x: .value("Month", Self.monthLabel(month.month)), y: .value("Unlocks", month.count))
                                    .foregroundStyle(.tint)
                            }
                            .chartXAxis { AxisMarks { AxisValueLabel().font(.caption2) } }
                            .frame(height: 160)
                            if !ach.rarest.isEmpty {
                                Text("Rarest").font(.footnote.weight(.semibold)).padding(.top, 4)
                                ForEach(ach.rarest) { UnlockRow(unlock: $0) }.buttonStyle(.plain)
                            }
                        }
                    }
                    panel("Most played") {
                        if stats.topPlayed.isEmpty {
                            empty("Nothing played yet.")
                        } else {
                            VStack(spacing: 8) {
                                ForEach(stats.topPlayed) { game in
                                    NavigationLink(value: game.igdbId) {
                                        HStack(spacing: 10) {
                                            CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.name, cornerRadius: 4).frame(width: 32)
                                            Text(game.name).lineLimit(1)
                                            Spacer()
                                            Text(Format.playtime(minutes: game.minutes)).foregroundStyle(.secondary).monospacedDigit()
                                        }
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }
                    }
                }
            }
            .padding()
        }
        .navigationDestination(for: Int.self) { GameDetailView(igdbId: $0) }
    }

    /// "2026-03" -> "Mar".
    static func monthLabel(_ month: String) -> String {
        let parts = month.split(separator: "-")
        guard parts.count == 2, let m = Int(parts[1]), (1...12).contains(m) else { return month }
        return Calendar.current.shortMonthSymbols[m - 1]
    }

    private func tile(_ label: String, _ value: String, _ note: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.footnote).foregroundStyle(.secondary)
            Text(value).font(.title.bold()).minimumScaleFactor(0.6).lineLimit(1)
            Text(note).font(.caption).foregroundStyle(.secondary).lineLimit(2)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .accessibilityElement(children: .combine)
    }

    private func panel<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.headline)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    private func empty(_ text: String) -> some View {
        Text(text).font(.footnote).foregroundStyle(.secondary)
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            stats = try await api.stats()
            error = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if stats == nil {
                self.error = error.userMessage
                unreachable = (error as? APIError)?.isUnreachable ?? false
            }
        }
    }
}
