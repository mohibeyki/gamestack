import Charts
import SwiftUI

/// The screens Stats pushes: they open from the rows at its top, or as a destination.
enum StatsPage: Hashable {
    case achievements, progress

    init?(_ destination: Destination?) {
        switch destination {
        case .achievements: self = .achievements
        case .progress: self = .progress
        default: return nil
        }
    }
}

struct StatsView: View {
    @Environment(AppModel.self) private var app
    @ScaledMetric(relativeTo: .body) private var tileMinimum: CGFloat = 150
    @State private var stats: Stats?
    /// 26 weeks for the chart and totals, 30 days for "Most played lately"; nil on a server without playtime history.
    @State private var longActivity: Activity?
    @State private var recentActivity: Activity?
    @State private var loadError: Error?

    var body: some View {
        Group {
            if let stats { content(stats) }
            else if let loadError { ErrorStateView(error: loadError) { Task { await load() } } }
            else { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
        }
        .navigationTitle("Stats")
        .navigationDestination(for: StatsPage.self) { page in
            switch page {
            case .achievements: AchievementsScreen()
            case .progress: ProgressScreen()
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .toolbar {
            RefreshButton(action: load)
        }
    }

    private func content(_ stats: Stats) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: min(tileMinimum, 170)), spacing: 12, alignment: .top)], spacing: 12) {
                    tile("Games", "\(stats.gameCount)", "In your library")
                    tile("Playtime", Format.playtime(minutes: stats.playtime.totalMinutes),
                         "Across \(stats.playtime.playedGames) played game\(stats.playtime.playedGames == 1 ? "" : "s")")
                    tile("Finished", "\(stats.finishedCount)", "Finished or completed")
                    tile("Platinum / 100%", "\(stats.perfectCount)", "Every trophy or achievement")
                    tile("Average rating", stats.ratings.average.map { String(format: "%.1f / 5", $0) } ?? "—", "\(stats.ratings.rated) rated")
                    if let backlog = stats.backlog {
                        tile("Backlog hours", Format.playtime(minutes: Int((backlog.hours * 60).rounded())), ActivityLogic.backlogNote(backlog))
                    }
                }
                pageLinks
                reviewLink
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 280), spacing: 16, alignment: .top)], spacing: 16) {
                    if let long = longActivity, let recent = recentActivity { activityPanels(long: long, recent: recent) }
                    panel("Games per status") {
                        Chart(stats.columnCounts) { item in
                            BarMark(x: .value("Games", item.count), y: .value("Status", item.name))
                                .annotation(position: .trailing) { Text("\(item.count)").font(.caption).foregroundStyle(.secondary) }
                        }
                        .chartYScale(domain: stats.columnCounts.map(\.name))
                        .frame(height: CGFloat(max(stats.columnCounts.count, 1)) * 32 + 16)
                    }
                    panel("Games per store") {
                        let stores = stats.storeGames
                        Chart(stores, id: \.name) { store in
                            BarMark(x: .value("Games", store.count), y: .value("Store", store.name))
                                .annotation(position: .trailing) { Text("\(store.count)").font(.caption).foregroundStyle(.secondary) }
                        }
                        .frame(height: CGFloat(stores.count) * 36 + 16)
                    }
                    panel("Playtime by store") {
                        if stats.playtime.totalMinutes > 0 {
                            let stores = stats.storeMinutes
                            Chart(stores, id: \.name) { store in
                                BarMark(x: .value("Hours", Double(store.minutes) / 60), y: .value("Store", store.name))
                                    .annotation(position: .trailing) { Text(Format.playtime(minutes: store.minutes)).font(.caption).foregroundStyle(.secondary) }
                            }
                            .frame(height: CGFloat(stores.count) * 40 + 16)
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
                                // A fixed width: with a single year a default bar would fill the whole panel.
                                BarMark(x: .value("Year", String(year.year)), y: .value("Games", year.count),
                                        width: stats.finishedByYear.count < 4 ? .fixed(44) : .ratio(0.6))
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
                                BarMark(x: .value("Month", Format.monthLabel(month.month)), y: .value("Unlocks", month.count))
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
                                            CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.name, cornerRadius: 4).frame(width: 32, height: 43).padding(.trailing, 2)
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
    }

    private var pageLinks: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 240), spacing: 12)], spacing: 12) {
            NavigationLink(value: StatsPage.achievements) { LinkCard(title: "Achievements", symbol: "trophy", color: .orange) }
                .accessibilityIdentifier("stats-achievements-link")
            NavigationLink(value: StatsPage.progress) { LinkCard(title: "Progress", symbol: "flag.checkered", color: .green) }
                .accessibilityIdentifier("stats-progress-link")
        }
        .buttonStyle(.plain)
    }

    private var reviewLink: some View {
        NavigationLink {
            ReviewView()
        } label: {
            LinkCard(title: "Year in review", symbol: "sparkles", color: .purple)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("year-in-review-link")
    }

    @ViewBuilder private func activityPanels(long: Activity, recent: Activity) -> some View {
        let weeks = ActivityLogic.weeklyBuckets(long.byDay)
        panel("Recent activity") {
            if long.totalMinutes > 0 || recent.totalMinutes > 0 {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 130), spacing: 10, alignment: .top)], spacing: 10) {
                    miniTile("Last 7 days", ActivityLogic.hours(minutes: ActivityLogic.lastDays(long.byDay, 7)))
                    miniTile("Last 30 days", ActivityLogic.hours(minutes: ActivityLogic.lastDays(long.byDay, 30)))
                }
                if !weeks.isEmpty {
                    Chart(weeks) { week in
                        BarMark(x: .value("Week", week.start), y: .value("Hours", Double(week.minutes) / 60), width: .ratio(0.7))
                            .foregroundStyle(.tint)
                            .accessibilityLabel(ActivityLogic.weekLabel(week))
                    }
                    .chartXAxis(.hidden)
                    .frame(height: 110)
                    Text("Last \(weeks.count) weeks. Playtime is recorded at each sync, so a day shows what the stores reported that day.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            } else {
                empty("No activity yet. Gamestack records playtime at every Steam and PlayStation sync, so it shows up after a game gains playtime between two syncs.")
            }
        }
        panel("Most played lately") {
            if recent.games.isEmpty {
                empty("Nothing played in the last 30 days.")
            } else {
                VStack(spacing: 8) {
                    ForEach(recent.games.prefix(10)) { game in
                        NavigationLink(value: game.igdbId) {
                            HStack(spacing: 10) {
                                CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.title, cornerRadius: 4).frame(width: 32, height: 43).padding(.trailing, 2)
                                Text(game.title).lineLimit(1)
                                Spacer()
                                Text(ActivityLogic.hours(minutes: game.minutes)).foregroundStyle(.secondary).monospacedDigit()
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    private func miniTile(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.footnote).foregroundStyle(.secondary)
            Text(value).font(.title2.bold()).minimumScaleFactor(0.6).lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .accessibilityElement(children: .combine)
    }

    private func tile(_ label: String, _ value: String, _ note: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.footnote).foregroundStyle(.secondary)
            Text(value).font(.title.bold()).minimumScaleFactor(0.6).lineLimit(1)
            Text(note).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .accessibilityElement(children: .combine)
    }

    private func panel<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.headline).accessibilityAddTraits(.isHeader)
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
            loadError = nil
            // Optional: a server without activity just has no such panels.
            async let long = api.activity(days: ActivityLogic.chartWeeks * 7)
            async let recent = api.activity(days: 30)
            (longActivity, recentActivity) = ((try? await long) ?? longActivity, (try? await recent) ?? recentActivity)
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if stats == nil { loadError = error }
        }
    }
}

private struct LinkCard: View {
    let title: String
    let symbol: String
    let color: Color

    var body: some View {
        HStack {
            SettingsLabel(title, symbol: symbol, color: color).font(.headline)
            Spacer()
            Image(systemName: "chevron.right").font(.footnote).foregroundStyle(.tertiary)
        }
        .padding(14)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}
