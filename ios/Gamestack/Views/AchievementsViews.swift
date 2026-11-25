import SwiftUI

extension TrophyType {
    var color: Color {
        switch self {
        case .platinum: Color(red: 0.45, green: 0.62, blue: 0.85)
        case .gold: Color(red: 0.90, green: 0.69, blue: 0.10)
        case .silver: Color(red: 0.62, green: 0.65, blue: 0.70)
        case .bronze: Color(red: 0.76, green: 0.47, blue: 0.24)
        }
    }
}

enum AchievementText {
    static func rarity(_ rarity: Double?) -> String? {
        guard let rarity else { return nil }
        return rarity < 10 ? String(format: "%.1f%%", rarity) : "\(Int(rarity.rounded()))%"
    }

    static func date(_ text: String?) -> String? {
        DateParsing.date(text)?.formatted(date: .abbreviated, time: .omitted)
    }

    static func storeLabel(_ store: String) -> String { store == "psn" ? "PlayStation" : "Steam" }
}

struct TrophyGlyph: View {
    let type: TrophyType
    var body: some View {
        Image(systemName: "trophy.fill")
            .foregroundStyle(type.color)
            .accessibilityLabel("\(type.label) trophy")
    }
}

/// Achievement icon; locked ones are greyed (Steam supplies a grey icon, PlayStation does not).
struct AchievementIcon: View {
    let url: String?
    var locked = false
    var size: CGFloat = 44

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 8, style: .continuous).fill(.fill.tertiary)
            if let url = ServerURL.image(url, large: false) {
                AsyncImage(url: url) { phase in
                    if let image = phase.image { image.resizable().scaledToFill() } else { Color.clear }
                }
                .grayscale(locked ? 1 : 0)
                .opacity(locked ? 0.55 : 1)
            } else {
                Image(systemName: locked ? "questionmark" : "trophy").foregroundStyle(.secondary)
            }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .accessibilityHidden(true)
    }
}

// MARK: Game detail

/// The achievements and trophies of one game, per store. Renders nothing for a game without any, or when
/// the server doesn't have the endpoint.
struct AchievementsSection: View {
    let igdbId: Int
    @Environment(AppModel.self) private var app
    @State private var data: GameAchievements?
    @State private var reveal = false
    @State private var error: String?

    private var stores: [AchievementList] { data?.stores ?? [] }
    private var anyHidden: Bool { stores.contains { $0.achievements.contains { $0.hidden && !$0.earned } } }

    var body: some View {
        // A VStack, not a Group: a task on an empty Group never runs.
        VStack(alignment: .leading, spacing: 0) {
            if !stores.isEmpty {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Achievements").font(.headline)
                    if anyHidden {
                        Toggle("Reveal hidden achievements", isOn: $reveal).font(.subheadline)
                    }
                    ForEach(stores) { AchievementListView(list: $0, reveal: reveal) }
                }
            } else if let error {
                Label(error, systemImage: "exclamationmark.triangle").font(.footnote).foregroundStyle(.secondary)
            }
        }
        .task(id: "\(igdbId)-\(reveal)") { await load() }
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            data = try await api.gameAchievements(igdbId: igdbId, reveal: reveal)
            error = nil
        } catch is CancellationError {
        } catch {
            self.error = "Couldn't load achievements."
        }
    }
}

struct AchievementListView: View {
    enum Filter: String, CaseIterable, Identifiable { case all = "All", earned = "Earned", locked = "Locked"; var id: String { rawValue } }
    enum Order: String, CaseIterable, Identifiable {
        case standard = "Recent, then common", rarest = "Rarest first", name = "Name"
        var id: String { rawValue }
    }

    let list: AchievementList
    let reveal: Bool
    @State private var filter = Filter.all
    @State private var order = Order.standard
    @State private var showAll = false

    private let pageSize = 25

    private var shown: [Achievement] {
        let items = list.achievements.filter { filter == .all || (filter == .earned) == $0.earned }
        switch order {
        case .standard: return items
        case .rarest: return items.stableSorted { ($0.rarity ?? 101) < ($1.rarity ?? 101) }
        case .name: return items.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        }
    }

    var body: some View {
        let summary = list.summary
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(list.storeLabel).font(.subheadline.weight(.semibold))
                Spacer()
                Text("\(summary.earned) / \(summary.total) · \(summary.percent)%").font(.footnote.monospacedDigit()).foregroundStyle(.secondary)
            }
            ProgressView(value: Double(summary.percent), total: 100)
                .accessibilityLabel("\(list.storeLabel) progress")
                .accessibilityValue("\(summary.percent) percent")
            if let byType = summary.byType {
                HStack(spacing: 14) {
                    ForEach(TrophyType.allCases, id: \.self) { type in
                        if let count = byType[type.rawValue] {
                            HStack(spacing: 4) {
                                TrophyGlyph(type: type)
                                Text("\(count.earned)/\(count.total)").font(.footnote.monospacedDigit())
                            }
                            .accessibilityElement(children: .combine)
                        }
                    }
                }
            }
            HStack {
                Picker("Show", selection: $filter) { ForEach(Filter.allCases) { Text($0.rawValue).tag($0) } }
                    .pickerStyle(.segmented)
                    .onChange(of: filter) { showAll = false }
                Menu {
                    Picker("Sort", selection: $order) { ForEach(Order.allCases) { Text($0.rawValue).tag($0) } }
                } label: { Label("Sort", systemImage: "arrow.up.arrow.down").labelStyle(.iconOnly) }
                    .accessibilityLabel("Sort achievements")
            }
            if shown.isEmpty {
                Text("Nothing here.").font(.footnote).foregroundStyle(.secondary)
            } else {
                VStack(spacing: 0) {
                    let visible = showAll ? shown : Array(shown.prefix(pageSize))
                    ForEach(Array(visible.enumerated()), id: \.element.id) { index, item in
                        if index > 0 { Divider() }
                        AchievementRow(item: item, reveal: reveal)
                    }
                }
                if shown.count > pageSize && !showAll {
                    Button("Show all \(shown.count)") { showAll = true }.buttonStyle(.bordered)
                }
            }
        }
        .padding(12)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

private struct AchievementRow: View {
    let item: Achievement
    let reveal: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            AchievementIcon(url: item.earned ? item.iconUrl : (item.iconLockedUrl ?? item.iconUrl),
                            locked: !item.earned && item.iconLockedUrl == nil)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 4) {
                    if let type = item.trophyType { TrophyGlyph(type: type) }
                    Text(item.name).font(.subheadline.weight(.semibold))
                }
                if let text = item.description { Text(text).font(.footnote).foregroundStyle(.secondary) }
                if item.hidden && !item.earned && !reveal { Text("Hidden").font(.caption).foregroundStyle(.tertiary) }
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 2) {
                if let rarity = AchievementText.rarity(item.rarity) {
                    Text(rarity).font(.footnote.weight(.medium).monospacedDigit())
                        .accessibilityLabel("\(rarity) of players earned it")
                }
                Text(item.earned ? (AchievementText.date(item.earnedAt) ?? "Earned") : "Locked")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 8)
        .opacity(item.earned ? 1 : 0.85)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(item.name), \(item.earned ? "earned" : "locked")")
    }
}

// MARK: Recent unlocks and rarest

struct UnlockRow: View {
    let unlock: Unlock
    var body: some View {
        NavigationLink(value: unlock.igdbId) {
            HStack(alignment: .top, spacing: 10) {
                AchievementIcon(url: unlock.iconUrl)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 4) {
                        if let type = unlock.trophyType { TrophyGlyph(type: type) }
                        Text(unlock.name).font(.subheadline.weight(.semibold)).foregroundStyle(.primary)
                    }
                    if let text = unlock.description { Text(text).font(.footnote).foregroundStyle(.secondary).lineLimit(2) }
                    Text("\(unlock.gameName) · \(AchievementText.storeLabel(unlock.store))").font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 2) {
                    if let rarity = AchievementText.rarity(unlock.rarity) {
                        Text(rarity).font(.footnote.weight(.medium).monospacedDigit())
                            .accessibilityLabel("\(rarity) of players earned it")
                    }
                    if let date = AchievementText.date(unlock.earnedAt) { Text(date).font(.caption).foregroundStyle(.secondary) }
                }
            }
        }
        .accessibilityElement(children: .combine)
    }
}

enum UnlockGrouping {
    /// Groups unlocks (already newest first) by calendar day, keeping order.
    static func byDay(_ unlocks: [Unlock], calendar: Calendar = .current) -> [(day: Date, unlocks: [Unlock])] {
        var groups: [(day: Date, unlocks: [Unlock])] = []
        for unlock in unlocks {
            guard let date = DateParsing.date(unlock.earnedAt) else { continue }
            let day = calendar.startOfDay(for: date)
            if let last = groups.last, last.day == day { groups[groups.count - 1].unlocks.append(unlock) }
            else { groups.append((day, [unlock])) }
        }
        return groups
    }
}

/// Sidebar screen: latest unlocks grouped by day, plus the rarest.
struct AchievementsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var unlocks: [Unlock]?
    @State private var rarest: [Unlock] = []
    @State private var error: String?
    @State private var unreachable = false

    var body: some View {
        Group {
            if let unlocks {
                if unlocks.isEmpty {
                    ContentUnavailableView("No unlocks yet", systemImage: "trophy",
                                           description: Text("Sync Steam or PlayStation and your unlocked achievements and trophies will show up here."))
                } else { list(unlocks) }
            } else if let error {
                ErrorStateView(message: error, unreachable: unreachable) { Task { await load() } }
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .navigationTitle("Achievements")
        .navigationDestination(for: Int.self) { GameDetailView(igdbId: $0) }
        .task { await load() }
        .refreshable { await load() }
        .toolbar {
            Button { Task { await load() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .keyboardShortcut("r", modifiers: .command)
        }
    }

    private func list(_ unlocks: [Unlock]) -> some View {
        List {
            if !rarest.isEmpty {
                Section("Rarest unlocks") { ForEach(rarest) { UnlockRow(unlock: $0) } }
            }
            ForEach(UnlockGrouping.byDay(unlocks), id: \.day) { group in
                Section(group.day.formatted(date: .complete, time: .omitted)) {
                    ForEach(group.unlocks) { UnlockRow(unlock: $0) }
                }
            }
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            async let recent = api.recentAchievements(limit: 100)
            async let stats = api.stats()
            let (r, s) = try await (recent, stats)
            unlocks = r ?? []
            rarest = s.achievements?.rarest ?? []
            error = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            if unlocks == nil {
                self.error = error.userMessage
                unreachable = (error as? APIError)?.isUnreachable ?? false
            }
        }
    }
}
