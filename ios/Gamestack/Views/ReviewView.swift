import SwiftUI

/// The profile's year in numbers and covers (`GET /review/{year}`), reached from Stats.
struct ReviewView: View {
    @Environment(AppModel.self) private var app
    @ScaledMetric(relativeTo: .body) private var bigMinimum: CGFloat = 150
    @State private var year = Calendar.current.component(.year, from: .now)
    @State private var review: YearReview?
    @State private var error: String?
    @State private var unreachable = false

    private var thisYear: Int { Calendar.current.component(.year, from: .now) }
    private var years: [Int] { Array(Set([thisYear, year] + (review?.years ?? []))).sorted(by: >) }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                hero
                if let error {
                    ErrorStateView(message: error, unreachable: unreachable) { Task { await load() } }
                } else if let review {
                    if review.empty {
                        ContentUnavailableView {
                            Label("Nothing to show for \(String(year))", systemImage: "gamecontroller")
                        } description: {
                            Text("No finished games, unlocks, new games or recorded playtime in \(String(year)). Give a game a finish date and it will show up here.")
                        }
                        .accessibilityIdentifier("review-empty")
                    } else {
                        sections(review)
                    }
                } else {
                    ProgressView().frame(maxWidth: .infinity, minHeight: 200)
                }
            }
            .padding()
            .frame(maxWidth: 900, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .navigationTitle("Year in review")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: year) { await load() }
    }

    private var hero: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text("YEAR IN REVIEW").font(.caption.weight(.semibold)).tracking(0.8).foregroundStyle(.secondary)
                Text(String(year)).font(.system(size: 56, weight: .heavy, design: .rounded)).monospacedDigit()
                    .accessibilityIdentifier("review-year")
            }
            Spacer()
            Picker("Year", selection: $year) {
                ForEach(years, id: \.self) { Text(String($0)).tag($0) }
            }
            .pickerStyle(.menu)
            .accessibilityIdentifier("review-year-picker")
        }
    }

    @ViewBuilder private func sections(_ review: YearReview) -> some View {
        let playtime = review.playtime
        let hours = playtime.available ? playtime.totalMinutes.map { Format.playtime(minutes: $0) } : nil
        let playNote = !playtime.available ? "History starts when you first sync" : playtime.partial == true ? "From when history began" : "Played this year"
        LazyVGrid(columns: [GridItem(.adaptive(minimum: bigMinimum), spacing: 12, alignment: .top)], spacing: 12) {
            big("Finished", "\(review.finished.count)", review.finished.count == 1 ? "game" : "games")
            big("Platinum / 100%", "\(review.perfect.count)",
                review.perfect.platinums > 0 ? "\(review.perfect.platinums) platinum\(review.perfect.platinums == 1 ? "" : "s")" : nil)
            big("Unlocks", review.achievements.unlocked.formatted(), "achievements and trophies")
            big("Playtime", hours ?? "—", playNote)
            big("Added", "\(review.added.count)", review.added.count == 1 ? "new game" : "new games")
        }
        if review.finished.count > 0 {
            block("Finished in \(String(review.year))") { mosaic(review.finished.games.map { ($0.igdbId, $0.title, $0.coverUrl) }, minimum: 84) }
        }
        block("Month by month") { months(review.byMonth) }
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 320), spacing: 16, alignment: .top)], spacing: 24) {
            if !playtime.topGames.isEmpty {
                block("Most played") {
                    VStack(spacing: 10) {
                        ForEach(playtime.topGames.prefix(5)) { game in
                            NavigationLink(value: game.igdbId) {
                                HStack(spacing: 10) {
                                    CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.title, cornerRadius: 4).frame(width: 32, height: 43).padding(.trailing, 2)
                                    Text(game.title).lineLimit(1)
                                    Spacer()
                                    Text(Format.playtime(minutes: game.minutes)).foregroundStyle(.secondary).monospacedDigit()
                                }
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }
            if let rarest = review.achievements.rarest {
                block("Rarest unlock") {
                    NavigationLink(value: rarest.igdbId) {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 6) {
                                if let type = rarest.trophyType { TrophyGlyph(type: type) }
                                Text(rarest.name).font(.title3.bold()).multilineTextAlignment(.leading)
                            }
                            Text([AchievementText.rarity(rarest.rarity).map { "\($0) of players" }, rarest.gameName].compactMap { $0 }.joined(separator: " · "))
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .buttonStyle(.plain)
                }
            }
            if !review.genres.isEmpty {
                block("Top genres") {
                    VStack(spacing: 8) {
                        ForEach(review.genres) { genre in
                            HStack { Text(genre.name); Spacer(); Text("\(genre.count)").bold().monospacedDigit() }
                            Divider()
                        }
                    }
                }
            }
            if review.perfect.count > 0 {
                block("Platinum / 100%") { mosaic(review.perfect.games.map { ($0.igdbId, $0.title, $0.coverUrl) }, minimum: 64) }
            }
        }
        if review.added.count > 0 {
            block("\(review.added.count) new game\(review.added.count == 1 ? "" : "s") in your library") {
                mosaic(review.added.games.map { ($0.igdbId, $0.title, $0.coverUrl) }, minimum: 64)
            }
        }
    }

    private func big(_ label: String, _ value: String, _ note: String?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.footnote).foregroundStyle(.secondary)
            Text(value).font(.system(.largeTitle, design: .rounded, weight: .bold)).minimumScaleFactor(0.5).lineLimit(1)
            if let note { Text(note).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .accessibilityElement(children: .combine)
    }

    private func block<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.title3.bold()).accessibilityAddTraits(.isHeader)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func mosaic(_ games: [(Int, String, String?)], minimum: CGFloat) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: minimum), spacing: 8)], spacing: 8) {
            ForEach(Array(games.enumerated()), id: \.offset) { _, game in
                NavigationLink(value: game.0) {
                    CoverImage(url: ServerURL.image(game.2), title: game.1, cornerRadius: 6)
                }
                .buttonStyle(.plain)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(game.1)
                .accessibilityAddTraits(.isLink)
            }
        }
    }

    /// Twelve columns, one per month: games finished, as bars.
    private func months(_ months: [YearReview.Month]) -> some View {
        let peak = max(1, months.map(\.finished).max() ?? 1)
        return HStack(alignment: .bottom, spacing: 4) {
            ForEach(months) { month in
                VStack(spacing: 4) {
                    Text("\(month.finished)").font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
                    ZStack(alignment: .bottom) {
                        RoundedRectangle(cornerRadius: 3).fill(.fill.tertiary).frame(height: 70)
                        RoundedRectangle(cornerRadius: 3).fill(.tint).frame(height: 70 * CGFloat(month.finished) / CGFloat(peak))
                    }
                    Text(Format.monthLabel(month.month)).font(.caption2).foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.6)
                }
                .frame(maxWidth: .infinity)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(Format.monthLabel(month.month)): \(month.finished) finished, \(month.unlocks) unlocks")
            }
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        let requested = year
        review = nil
        error = nil
        do {
            let loaded = try await api.review(year: requested)
            guard requested == year else { return }
            review = loaded
            error = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            self.error = error.userMessage
            unreachable = (error as? APIError)?.isUnreachable ?? false
        }
    }
}
