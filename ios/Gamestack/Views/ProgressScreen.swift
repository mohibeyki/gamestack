import SwiftUI
import Charts

/// Goals, almost-finished games, quick wins, pace, the trophy case and badges. (Not called `ProgressView`: SwiftUI has one.)
struct ProgressScreen: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @State private var completion: Completion?
    @State private var goals: Goals?
    @State private var badges: BadgeList?
    @State private var loadError: Error?
    @State private var editingGoals = false
    @State private var expanded: Set<String> = []

    var body: some View {
        Group {
            if let completion, let goals, let badges { content(completion, goals, badges) }
            else if let loadError { ErrorStateView(error: loadError) { Task { await load() } } }
            else { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
        }
        .navigationTitle("Progress")
        .task { await load() }
        .refreshable { await load() }
        .toolbar { RefreshButton(action: load) }
        .sheet(isPresented: $editingGoals) {
            if let goals { GoalsSheet(goals: goals) { self.goals = $0 } }
        }
    }

    private func content(_ completion: Completion, _ goals: Goals, _ badges: BadgeList) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                goalsPanel(goals)
                targetsPanel(completion.targets)
                almostTherePanel(completion.almostThere)
                quickWinsPanel(completion.quickWins)
                maybeFinishedPanel(completion.maybeFinished)
                goneColdPanel(completion.goneCold)
                panel("Pace", id: "progress-pace") {
                    Text(ProgressText.pace(completion.pace)).font(.subheadline)
                    if completion.burndown.count >= 2 { BurndownChart(rows: completion.burndown) }
                }
                trophyCasePanel(completion)
                badgesPanel(badges)
            }
            .padding()
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
    }

    // MARK: sections

    private func goalsPanel(_ goals: Goals) -> some View {
        panel("Goals for \(String(goals.year))", id: "progress-goals", trailing: {
            Button(goals.finished.goal == nil && goals.platinums.goal == nil ? "Set goals" : "Edit") { editingGoals = true }
                .font(.subheadline)
                .accessibilityIdentifier("goals-edit")
        }) {
            if goals.finished.goal == nil && goals.platinums.goal == nil {
                empty("Set a yearly goal for finished games or platinums and this shows whether you are on track.")
            }
            GoalRow(title: "Finished games", goal: goals.finished).accessibilityIdentifier("goal-finished")
            GoalRow(title: "Platinums", goal: goals.platinums).accessibilityIdentifier("goal-platinums")
        }
    }

    private func targetsPanel(_ targets: [Completion.Target]) -> some View {
        panel("Your targets", id: "progress-targets") {
            if targets.isEmpty { empty("Pick Beat it or 100% it on a game's page and it is tracked here.") }
            ForEach(targets) { game in
                GameLink(igdbId: game.igdbId, id: "progress-target-\(game.igdbId)") {
                    HStack(spacing: 12) {
                        CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.gameName, cornerRadius: 6).frame(width: 40)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(game.gameName).font(.body.weight(.medium)).multilineTextAlignment(.leading)
                            HStack {
                                Text(ProgressText.targetLabel(game.target) ?? "").font(.footnote).foregroundStyle(.secondary)
                                Spacer()
                                if let progress = game.progress { Text("\(game.met ? 100 : progress)%").font(.footnote.monospacedDigit()) }
                            }
                            SwiftUI.ProgressView(value: Double(game.met ? 100 : game.progress ?? 0), total: 100)
                                .tint(game.met ? Color.green : Color.accentColor)
                        }
                        if game.met {
                            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green).accessibilityLabel("Met")
                        }
                    }
                }
            }
        }
    }

    private func almostTherePanel(_ games: [Completion.AlmostThere]) -> some View {
        panel("Almost there", id: "progress-almost") {
            if games.isEmpty { empty("No game is past the halfway mark on its achievements yet. Play one a little more and it shows up here.") }
            ForEach(shown(games, "almost")) { game in
                GameLink(igdbId: game.igdbId, id: "progress-almost-\(game.igdbId)") {
                    HStack(alignment: .top, spacing: 12) {
                        CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.gameName, cornerRadius: 6).frame(width: 48)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(game.gameName).font(.body.weight(.medium)).multilineTextAlignment(.leading)
                            HStack {
                                Text("\(game.earned) / \(game.total)").monospacedDigit()
                                Spacer()
                                Text("\(game.remaining) to go").font(.footnote.weight(.semibold)).foregroundStyle(Color.accentColor)
                            }
                            .font(.footnote)
                            SwiftUI.ProgressView(value: Double(game.percent), total: 100)
                            ForEach(game.next) { next in
                                HStack {
                                    Text(next.name).lineLimit(1)
                                    Spacer(minLength: 8)
                                    if let rarity = AchievementText.rarity(next.rarity) { Text(rarity).monospacedDigit() }
                                }
                                .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
            showAll(games.count, "almost")
        }
    }

    private func quickWinsPanel(_ games: [Completion.QuickWin]) -> some View {
        panel("Quick wins", id: "progress-wins") {
            if games.isEmpty { empty("Games with a known time to beat that you haven't finished show up here, shortest first.") }
            ForEach(shown(games, "wins")) { game in
                GameLink(igdbId: game.igdbId, id: "progress-win-\(game.igdbId)") {
                    HStack(spacing: 12) {
                        CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.gameName, cornerRadius: 6).frame(width: 40)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(game.gameName).font(.body.weight(.medium)).multilineTextAlignment(.leading)
                            Text("Main story \(Format.hours(game.mainHours)) · played \(game.playedHours == 0 ? "0h" : Format.hours(game.playedHours))")
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        Text(game.remainingHours == 0 ? "Past the main story" : "\(Format.hours(game.remainingHours)) left")
                            .font(.subheadline.weight(.semibold)).multilineTextAlignment(.trailing)
                    }
                }
            }
            showAll(games.count, "wins")
        }
    }

    @ViewBuilder private func maybeFinishedPanel(_ games: [Completion.MaybeFinished]) -> some View {
        if !games.isEmpty {
            panel("Did you finish these?", id: "progress-maybe") {
                ForEach(shown(games, "maybe")) { game in
                    HStack(spacing: 8) {
                        GameLink(igdbId: game.igdbId, id: "progress-maybe-\(game.igdbId)") {
                            HStack(spacing: 12) {
                                CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.gameName, cornerRadius: 6).frame(width: 40)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(game.gameName).font(.body.weight(.medium)).multilineTextAlignment(.leading)
                                    Text("Played \(Format.hours(game.playedHours)) · main story \(Format.hours(game.mainHours))")
                                        .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.leading)
                                }
                                Spacer(minLength: 0)
                            }
                        }
                        Button("Mark finished") { Task { await markFinished(game) } }
                            .buttonStyle(.bordered)
                            .font(.subheadline)
                            .accessibilityIdentifier("progress-maybe-finish-\(game.igdbId)")
                    }
                }
                showAll(games.count, "maybe")
            }
        }
    }

    /// Sets today as the finish date through the library (so the board follows), then reloads.
    private func markFinished(_ game: Completion.MaybeFinished) async {
        await library.setFinishDate(cardId: game.cardId, DateParsing.dayString(.now))?.value
        await load()
    }

    private func goneColdPanel(_ games: [Completion.GoneCold]) -> some View {
        panel("Gone cold", id: "progress-cold") {
            if games.isEmpty { empty("Games you played for an hour or more and left alone for a month or longer show up here.") }
            ForEach(shown(games, "cold")) { game in
                GameLink(igdbId: game.igdbId, id: "progress-cold-\(game.igdbId)") {
                    HStack(spacing: 12) {
                        CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.gameName, cornerRadius: 6).frame(width: 40)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(game.gameName).font(.body.weight(.medium)).multilineTextAlignment(.leading)
                            Text(ProgressText.goneCold(game)).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.leading)
                        }
                        Spacer(minLength: 0)
                    }
                }
            }
            showAll(games.count, "cold")
        }
    }

    private func trophyCasePanel(_ completion: Completion) -> some View {
        let totals = completion.totals
        return panel("Trophy case", id: "progress-trophies") {
            if completion.trophyCase.isEmpty {
                empty("No platinum or 100% games yet. Finish every achievement of one and it gets a place here.")
            } else {
                let years = totals.byYear.map { "\(String($0.year)): \($0.count)" }.joined(separator: " · ")
                Text("\(totals.platinum) platinum\(totals.platinum == 1 ? "" : "s") · \(totals.mastered) at 100%")
                    .font(.subheadline.weight(.semibold))
                if !years.isEmpty { Text(years).font(.footnote).foregroundStyle(.secondary) }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 96), spacing: 12, alignment: .top)], spacing: 12) {
                    ForEach(completion.trophyCase) { trophy in
                        GameLink(igdbId: trophy.igdbId, id: "progress-trophy-\(trophy.igdbId)") {
                            VStack(alignment: .leading, spacing: 4) {
                                CoverImage(url: ServerURL.image(trophy.coverUrl, large: false), title: trophy.gameName)
                                    .overlay(alignment: .topLeading) {
                                        Badge(text: trophy.kind == "platinum" ? "Platinum" : "100%", systemImage: "trophy.fill", tint: .indigo.opacity(0.9)).padding(5)
                                    }
                                Text(trophy.gameName).font(.caption.weight(.semibold)).lineLimit(2, reservesSpace: true).multilineTextAlignment(.leading)
                                Text(AchievementText.date(trophy.earnedAt) ?? "No date").font(.caption2).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
        }
    }

    private func badgesPanel(_ list: BadgeList) -> some View {
        panel("Badges", id: "progress-badges") {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 12, alignment: .top)], spacing: 12) {
                ForEach(list.badges) { BadgeCard(badge: $0) }
            }
            Text("Recent milestones").font(.subheadline.weight(.semibold)).padding(.top, 4)
            if list.milestones.isEmpty {
                empty("Earn your first badge tier and it is listed here.")
            }
            ForEach(list.milestones.prefix(10)) { milestone in
                HStack {
                    Image(systemName: "rosette").foregroundStyle(BadgeStyle.color(milestone.tier))
                    Text("\(milestone.name) · \(ProgressText.tierName(milestone.tier) ?? "")").font(.subheadline)
                    Spacer()
                    Text(AchievementText.date(milestone.earnedAt) ?? "").font(.footnote).foregroundStyle(.secondary)
                }
                .accessibilityElement(children: .combine)
            }
        }
    }

    // MARK: pieces

    private func panel<Content: View>(_ title: String, id: String, @ViewBuilder _ content: () -> Content) -> some View {
        panel(title, id: id, trailing: { EmptyView() }, content)
    }

    private func panel<Content: View, Trailing: View>(_ title: String, id: String, @ViewBuilder trailing: () -> Trailing, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(title).font(.headline).accessibilityAddTraits(.isHeader).accessibilityIdentifier(id)
                Spacer()
                trailing()
            }
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    /// The first 5 rows of a long list until "Show all" is tapped.
    private func shown<Row>(_ rows: [Row], _ key: String) -> [Row] {
        expanded.contains(key) ? rows : Array(rows.prefix(5))
    }

    @ViewBuilder private func showAll(_ count: Int, _ key: String) -> some View {
        if count > 5 && !expanded.contains(key) {
            Button("Show all (\(count))") { expanded.insert(key) }
                .font(.subheadline)
                .accessibilityIdentifier("progress-\(key)-show-all")
        }
    }

    private func empty(_ text: String) -> some View {
        Text(text).font(.footnote).foregroundStyle(.secondary)
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            async let c = api.completion()
            async let g = api.goals()
            async let b = api.badges()
            (completion, goals, badges) = try await (c, g, b)
            loadError = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if completion == nil { loadError = error }
        }
    }
}

/// Backlog as a line over the months, with added and finished as small bars.
private struct BurndownChart: View {
    let rows: [Completion.BurndownMonth]

    private func label(_ month: String) -> String {
        let parts = month.split(separator: "-")
        guard parts.count == 2, let m = Int(parts[1]), (1...12).contains(m) else { return month }
        return Calendar.current.shortMonthSymbols[m - 1]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(ProgressText.burndownVerdict(rows)).font(.subheadline.weight(.semibold)).accessibilityIdentifier("progress-burndown-verdict")
            Chart {
                ForEach(rows) { row in
                    BarMark(x: .value("Month", row.month), y: .value("Games", row.added), width: .fixed(5))
                        .foregroundStyle(by: .value("Series", "Added")).position(by: .value("Series", "Added"))
                    BarMark(x: .value("Month", row.month), y: .value("Games", row.finished), width: .fixed(5))
                        .foregroundStyle(by: .value("Series", "Finished")).position(by: .value("Series", "Finished"))
                    LineMark(x: .value("Month", row.month), y: .value("Games", row.backlog))
                        .foregroundStyle(Color.primary).interpolationMethod(.monotone)
                }
            }
            .chartForegroundStyleScale(["Added": Color.orange, "Finished": Color.green])
            .chartXAxis {
                AxisMarks(values: rows.map(\.month)) { value in
                    if let month = value.as(String.self), rows.firstIndex(where: { $0.month == month }).map({ $0 % 2 == 0 }) == true {
                        AxisValueLabel { Text(label(month)) }
                    }
                }
            }
            .frame(height: 180)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(ProgressText.burndownSummary(rows))
            .accessibilityIdentifier("progress-burndown")
            Text("Line: backlog. Bars: added and finished per month.").font(.caption).foregroundStyle(.secondary)
        }
    }
}

/// A row that opens the game through the one `navigationDestination(for: Int.self)`.
private struct GameLink<Label: View>: View {
    let igdbId: Int
    let id: String
    @ViewBuilder let label: () -> Label

    var body: some View {
        NavigationLink(value: igdbId) { label() }
            .buttonStyle(.plain)
            .accessibilityIdentifier(id)
    }
}

/// done / goal with a bar and a tick where the year says you should be by now.
private struct GoalRow: View {
    let title: String
    let goal: Goals.Goal

    var body: some View {
        if let target = goal.goal {
            let status = ProgressText.goalStatus(goal)
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text(title).font(.subheadline.weight(.semibold))
                    Spacer()
                    Text("\(goal.done) / \(target)").font(.subheadline.monospacedDigit())
                }
                GeometryReader { proxy in
                    let width = proxy.size.width
                    ZStack(alignment: .leading) {
                        Capsule().fill(.fill.tertiary)
                        Capsule().fill(goal.onTrack == false ? Color.orange : Color.green)
                            .frame(width: width * min(Double(goal.done) / Double(target), 1))
                        if let expected = goal.expectedByNow {
                            Rectangle().fill(.primary).frame(width: 2, height: 14)
                                .offset(x: max(0, min(width * expected / Double(target), width) - 1))
                        }
                    }
                    .frame(height: 8)
                    .frame(maxHeight: .infinity)
                }
                .frame(height: 14)
                .accessibilityHidden(true)
                HStack {
                    if let status {
                        Text(status).font(.footnote.weight(.semibold)).foregroundStyle(goal.onTrack == false ? Color.warningText : Color.successText)
                    }
                    Spacer()
                    if let expected = goal.expectedByNow {
                        Text("Expected by now: \(expected.formatted(.number.precision(.fractionLength(0...1))))")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            .accessibilityElement(children: .combine)
        } else {
            HStack {
                Text(title).font(.subheadline.weight(.semibold))
                Spacer()
                Text("\(goal.done) so far · no goal").font(.footnote).foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
        }
    }
}

enum BadgeStyle {
    static func color(_ tier: Int) -> Color {
        switch tier {
        case ...0: .gray
        case 1: Color(red: 0.76, green: 0.47, blue: 0.24)
        case 2: Color(red: 0.62, green: 0.65, blue: 0.70)
        case 3: Color(red: 0.90, green: 0.69, blue: 0.10)
        case 4: Color(red: 0.45, green: 0.62, blue: 0.85)
        default: Color(red: 0.35, green: 0.78, blue: 0.95)
        }
    }

    static func symbol(_ id: String) -> String {
        ["finisher": "checkmark.seal.fill", "platinum": "trophy.fill", "hunter": "scope", "rare": "sparkles",
         "ultra_rare": "diamond.fill", "streak": "flame.fill", "two_stores": "gamecontroller.fill", "collector": "square.stack.3d.up.fill"][id] ?? "rosette"
    }
}

private struct BadgeCard: View {
    let badge: BadgeList.Entry

    private var locked: Bool { badge.tier == 0 }
    private var target: Int { badge.next ?? badge.tiers.last ?? 1 }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: BadgeStyle.symbol(badge.id)).font(.title2)
                    .foregroundStyle(BadgeStyle.color(badge.tier))
                Spacer()
                Text(ProgressText.tierName(badge.tier) ?? "Locked").font(.caption.weight(.semibold))
                    .foregroundStyle(locked ? Color.secondary : BadgeStyle.color(badge.tier))
            }
            Text(badge.name).font(.subheadline.weight(.semibold))
            Text(badge.description).font(.caption).foregroundStyle(.secondary).lineLimit(2, reservesSpace: true)
            SwiftUI.ProgressView(value: Double(min(badge.value, target)), total: Double(target))
                .tint(BadgeStyle.color(max(badge.tier, 1)))
            Text(badge.next == nil ? "Top tier reached · \(badge.value)" : "\(badge.value) / \(target) for \(ProgressText.tierName(badge.tier + 1) ?? "the next tier")")
                .font(.caption2).foregroundStyle(.secondary).monospacedDigit()
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(BadgeStyle.color(badge.tier).opacity(locked ? 0.06 : 0.16), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(BadgeStyle.color(badge.tier).opacity(locked ? 0.2 : 0.7), lineWidth: 1.5))
        .saturation(locked ? 0 : 1)
        .opacity(locked ? 0.6 : 1)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("badge-\(badge.id)")
    }
}

/// Sets or clears the two yearly goals with one `PUT /goals`.
private struct GoalsSheet: View {
    let goals: Goals
    let saved: (Goals) -> Void
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var finished: String
    @State private var platinums: String
    @State private var saving = false
    @State private var error: String?

    init(goals: Goals, saved: @escaping (Goals) -> Void) {
        self.goals = goals
        self.saved = saved
        _finished = State(initialValue: goals.finished.goal.map(String.init) ?? "")
        _platinums = State(initialValue: goals.platinums.goal.map(String.init) ?? "")
    }

    /// Empty clears the goal; anything else must be 1 to 1000.
    private func value(_ text: String) -> Int?? {
        let trimmed = text.trimmingCharacters(in: .whitespaces)
        if trimmed.isEmpty { return .some(nil) }
        guard let number = Int(trimmed), (1...1000).contains(number) else { return nil }
        return .some(number)
    }

    var body: some View {
        NavigationStack {
            Form {
                field("Finished games", text: $finished, id: "goal-finished-field")
                field("Platinums", text: $platinums, id: "goal-platinums-field")
                if let error { Text(error).foregroundStyle(Color.errorText).font(.footnote) }
            }
            .navigationTitle("Goals for \(String(goals.year))")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { Task { await save() } }
                        .keyboardShortcut(.defaultAction)
                        .disabled(saving || value(finished) == nil || value(platinums) == nil)
                        .accessibilityIdentifier("goals-save")
                }
            }
        }
        .presentationDetents([.medium])
    }

    private func field(_ title: String, text: Binding<String>, id: String) -> some View {
        Section {
            HStack {
                TextField("No goal", text: text).keyboardType(.numberPad).accessibilityIdentifier(id)
                if !text.wrappedValue.isEmpty {
                    Button { text.wrappedValue = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Clear \(title) goal")
                }
            }
        } header: { Text("\(title) per year") } footer: { Text("A number from 1 to 1000, or empty for no goal.") }
    }

    private func save() async {
        guard let api = app.api, let finished = value(finished), let platinums = value(platinums) else { return }
        saving = true
        defer { saving = false }
        do {
            saved(try await api.setGoals(finished: finished, platinums: platinums))
            dismiss()
        } catch {
            self.error = error.userMessage
        }
    }
}
