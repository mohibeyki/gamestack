import Charts
import SwiftUI

struct GameDetailView: View {
    @State private var igdbId: Int
    @State private var matchedIgdbId: Int?

    init(igdbId: Int) { _igdbId = State(initialValue: igdbId) }

    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library

    @State private var detail: GameDetail?
    @State private var loadError: Error?

    @State private var notes = ""
    @State private var savedNotes = ""
    @State private var hasFinishDate = false
    @State private var finishDate = Date()
    @State private var savingNotes = false
    @State private var showSaved = false
    @State private var adding = false
    @State private var dlcNotice: String?
    @State private var confirmingRemove = false
    @State private var changingMatch = false
    @State private var targetPriceDraft: String?
    @FocusState private var editingTargetPrice: Bool
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    private var entry: Entry? { library.card(igdbId: igdbId) }
    private var cardId: Int? { entry?.card.id ?? detail?.card?.id }
    private var isHidden: Bool { entry?.card.hidden ?? detail?.card?.hidden ?? false }
    private var currentRating: Int? { entry.map { $0.card.userRating } ?? detail?.card?.userRating }
    private var currentTarget: String? { entry.map { $0.card.target } ?? detail?.card?.target }
    private var currentPrice: SteamPrice? { (entry.map { $0.card.price } ?? detail?.card?.price)?.current() }
    private var currentTargetPrice: Int? { entry.map { $0.card.targetPriceCents } ?? detail?.card?.targetPriceCents }
    private var currentFinishDate: String? { entry.map { $0.card.finishDate } ?? detail?.card?.finishDate }

    var body: some View {
        Group {
            if let detail {
                content(detail)
            } else if let loadError {
                ErrorStateView(error: loadError) { Task { await load() } }
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .navigationTitle(detail?.game.name ?? entry?.card.game.name ?? "Game")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: igdbId) { await load() }
        .task(id: notes) {
            guard notes != savedNotes else { return }
            try? await Task.sleep(for: .seconds(1))
            if !Task.isCancelled { await saveNotes() }
        }
        .onChange(of: currentFinishDate) { _, day in
            hasFinishDate = day != nil
            finishDate = DateParsing.date(day) ?? .now
        }
        .onChange(of: editingTargetPrice) { _, editing in
            if !editing { saveTargetPrice() }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active {
                saveTargetPrice()
                Task { await saveNotes() }
            }
        }
        .onDisappear {
            saveTargetPrice()
            Task { await saveNotes() }
        }
        .sheet(isPresented: $changingMatch, onDismiss: showChangedMatch) {
            IGDBGamePicker(navigationTitle: "Change match", subject: detail?.game.name ?? "This game",
                           detail: "Pick the IGDB game this entry should be. Your status, rating and notes stay.",
                           initialQuery: detail?.game.name ?? "", choose: changeMatch) { _, _ in }
        }
    }

    private func content(_ detail: GameDetail) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header(detail)
                if isHidden, let card = entry?.card { hiddenNote(card) }
                if let price = currentPrice { priceSection(price) }
                if !detail.stores.isEmpty { storesSection(detail.stores) }
                PlaytimeHistorySection(igdbId: igdbId)
                if let cardId { cardSection(cardId) } else { notInLibrary }
                AchievementsSection(igdbId: igdbId)
                if !detail.dlc.isEmpty { dlcSection(detail.dlc) }
                if let summary = detail.igdbData?.summary, !summary.isEmpty {
                    section("About") { Text(summary).font(.body) }
                }
            }
            .padding()
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .scrollDismissesKeyboard(.interactively)
    }

    private func header(_ detail: GameDetail) -> some View {
        let url = ServerURL.image(detail.game.coverUrl) ?? entry?.card.coverURL
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 16)) : AnyLayout(HStackLayout(alignment: .top, spacing: 16))
        return layout {
            CoverImage(url: url, title: detail.game.name, cornerRadius: 14)
                .frame(width: 140)
                .shadow(radius: 6, y: 3)
            VStack(alignment: .leading, spacing: 8) {
                Text(detail.game.name).font(.title2.bold())
                if let date = detail.game.releaseDate { Text("Released \(formatted(date))").foregroundStyle(.secondary) }
                if let data = detail.igdbData {
                    if !data.developerNames.isEmpty { Text(Format.joinList(Array(data.developerNames.prefix(3)))).foregroundStyle(.secondary) }
                    if !data.genreNames.isEmpty { Text(data.genreNames.joined(separator: " · ")).font(.subheadline).foregroundStyle(.secondary) }
                }
                if let beat = Format.timeToBeat(detail.game.timeToBeat) {
                    Label(beat, systemImage: "hourglass").font(.subheadline).foregroundStyle(.secondary)
                }
                if let score = detail.game.aggregatedRating {
                    Label("IGDB \(Int(score.rounded()))/100", systemImage: "chart.bar.fill")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func storesSection(_ stores: [StoreSource]) -> some View {
        section("Stores") {
            VStack(spacing: 0) {
                ForEach(Array(stores.enumerated()), id: \.element.id) { index, store in
                    if index > 0 { Divider() }
                    StoreRow(store: store).padding(.vertical, 10)
                }
            }
        }
    }

    private func priceSection(_ price: SteamPrice) -> some View {
        section("Steam price") {
            Text(PriceText.summary(price)).accessibilityIdentifier("steam-price")
            if price.lowestSeen { Text("Lowest price seen").font(.footnote).foregroundStyle(.secondary) }
            if let url = URL(string: price.url) { Link("Open in Steam", destination: url).font(.subheadline) }
            Text("Target price").font(.footnote).foregroundStyle(.secondary).padding(.top, 4).accessibilityHidden(true)
            TextField("No target price", text: Binding(get: { targetPriceDraft ?? PriceText.field(currentTargetPrice) }, set: { targetPriceDraft = $0 }))
                .keyboardType(.decimalPad)
                .focused($editingTargetPrice)
                .padding(12)
                .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .accessibilityLabel("Target price")
                .accessibilityIdentifier("target-price")
                .accessibilityHint(Self.targetPriceHint)
                .toolbar {
                    ToolbarItemGroup(placement: .keyboard) {
                        if editingTargetPrice {
                            Spacer()
                            Button("Done") { editingTargetPrice = false }
                        }
                    }
                }
            Text(Self.targetPriceHint).font(.footnote).foregroundStyle(.secondary)
        }
    }

    private static let targetPriceHint = "With a target price, a sale counts only at or below it."

    private func saveTargetPrice() {
        guard let cardId, let draft = targetPriceDraft else { return }
        targetPriceDraft = nil
        library.setTargetPrice(cardId: cardId, PriceText.cents(draft))
    }

    private func cardSection(_ cardId: Int) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            section("Status") {
                Menu {
                    ColumnChoices(current: entry?.columnId) { column in Task { await library.move(cardId: cardId, toColumn: column.id) } }
                } label: {
                    HStack {
                        Text(entry?.columnName ?? "Choose status")
                        Spacer()
                        Image(systemName: "chevron.up.chevron.down").font(.footnote).foregroundStyle(.secondary)
                    }
                    .padding(12)
                    .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                .accessibilityLabel("Status, \(entry?.columnName ?? "none")")
            }
            section("Your rating") {
                HStack {
                    StarRating(rating: currentRating) { rating in
                        library.setRating(cardId: cardId, rating)
                    }
                    .font(.title2)
                    Spacer()
                    if (currentRating) != nil {
                        Button("Clear") { library.setRating(cardId: cardId, nil) }.font(.footnote)
                    }
                }
            }
            section("Finished") {
                Toggle("Finish date", isOn: $hasFinishDate)
                    .onChange(of: hasFinishDate) { _, on in
                        if !on, currentFinishDate != nil {
                            library.setFinishDate(cardId: cardId, nil)
                        } else if on, currentFinishDate == nil {
                            library.setFinishDate(cardId: cardId, DateParsing.dayString(finishDate))
                        }
                    }
                if hasFinishDate {
                    DatePicker("Finished on", selection: $finishDate, in: ...Date.now, displayedComponents: .date)
                        .onChange(of: finishDate) { _, date in
                            let day = DateParsing.dayString(date)
                            guard day != currentFinishDate else { return }
                            library.setFinishDate(cardId: cardId, day)
                        }
                }
            }
            section("Target") {
                Picker("Target", selection: Binding(get: { currentTarget }, set: { library.setTarget(cardId: cardId, $0) })) {
                    Text("None").tag(String?.none)
                    Text("Beat it").tag(String?.some("beat"))
                    Text("100% it").tag(String?.some("complete"))
                    Text("Endless").tag(String?.some("endless"))
                }
                .pickerStyle(.menu)
                .labelsHidden()
                .accessibilityIdentifier("target-picker")
            }
            section("Notes") {
                TextEditor(text: $notes)
                    .frame(minHeight: 120)
                    .scrollContentBackground(.hidden)
                    .padding(8)
                    .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                    .accessibilityLabel("Notes")
                    .accessibilityIdentifier("notes-editor")
                HStack {
                    Spacer()
                    if savingNotes {
                        Text("Saving…").font(.footnote).foregroundStyle(.secondary)
                    } else if showSaved && notes == savedNotes {
                        Label("Saved", systemImage: "checkmark").font(.footnote).foregroundStyle(.secondary)
                            .transition(.opacity)
                            .accessibilityIdentifier("notes-saved")
                    }
                }
                .animation(.default, value: showSaved)
                .animation(.default, value: savingNotes)
            }
            VStack(spacing: 0) {
                if let card = entry?.card, !isHidden {
                    let queueFull = card.upNextPosition == nil && library.upNext.count >= LibraryStore.upNextLimit
                    Button(upNextTitle(card, full: queueFull), systemImage: card.upNextPosition == nil ? "text.badge.plus" : "text.badge.minus") { Task { await library.toggleUpNext(card) } }
                        .disabled(library.savingUpNext || queueFull)
                        .accessibilityIdentifier("toggle-up-next")
                    Divider().padding(.leading, 48)
                    Button("Hide", systemImage: "eye.slash") { Task { await library.setHidden([card], true) } }
                        .accessibilityHint("Leave this game out of your lists and stats")
                        .accessibilityIdentifier("hide-game")
                    Divider().padding(.leading, 48)
                }
                Button("Wrong game? Change match", systemImage: "arrow.triangle.2.circlepath") { changingMatch = true }
                    .accessibilityIdentifier("change-match")
                Divider().padding(.leading, 48)
                Button("Remove from library", systemImage: "trash", role: .destructive) { confirmingRemove = true }
                    .accessibilityIdentifier("remove-from-library")
                    .removeConfirmation(of: detail?.game.name ?? "this game", isPresented: $confirmingRemove) { Task { await removeFromLibrary(cardId) } }
            }
            .buttonStyle(ActionRowButtonStyle())
            .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
    }

    private func hiddenNote(_ card: Card) -> some View {
        ReflowStack(spacing: 10) {
            Label("Hidden: left out of your lists, stats and Home.", systemImage: "eye.slash").font(.subheadline)
            Spacer(minLength: 4)
            Button("Unhide", systemImage: "eye") { Task { await library.setHidden([card], false) } }
                .buttonStyle(.bordered)
                .accessibilityIdentifier("unhide-game")
        }
        .padding(12)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .accessibilityElement(children: .contain)
    }

    private var notInLibrary: some View {
        section("Library") {
            Menu {
                ColumnChoices { column in Task { await addToLibrary(column) } }
            } label: {
                HStack {
                    Label(adding ? "Adding…" : "Add to library", systemImage: "plus.circle.fill")
                    Spacer()
                    Image(systemName: "chevron.up.chevron.down").font(.footnote).foregroundStyle(.secondary)
                }
                .padding(12)
                .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
            .disabled(adding || library.columns.isEmpty)
            .accessibilityHint("Choose the status to add this game to")
            if let dlcNotice { Text(dlcNotice).font(.footnote).foregroundStyle(.secondary) }
        }
    }

    private func dlcSection(_ dlc: [GameSummary]) -> some View {
        section("DLC and expansions") {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(dlc) { Text($0.name) }
            }
        }
    }

    private func section<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            content()
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        do {
            let loaded = try await api.game(igdbId: igdbId)
            detail = loaded
            loadError = nil
            let card = entry?.card
            let remoteNotes = card?.notes ?? loaded.card?.notes ?? ""
            notes = remoteNotes
            savedNotes = remoteNotes
            showSaved = false
            let finish = DateParsing.date(card?.finishDate ?? loaded.card?.finishDate)
            hasFinishDate = finish != nil
            finishDate = finish ?? .now
        } catch is CancellationError {
            return
        } catch {
            app.handle(error)
            loadError = error
        }
    }

    private func addToLibrary(_ column: Column) async {
        adding = true
        defer { adding = false }
        do {
            let response = try await library.addGame(igdbId: igdbId, columnId: column.id)
            if response.isDlc { dlcNotice = "This is DLC, so it is listed under its base game instead of getting a card of its own." }
            await load()
        } catch is CancellationError {
        } catch {
            library.actionError = error.userMessage
        }
    }

    private func upNextTitle(_ card: Card, full: Bool) -> String {
        if full { return "Up Next is full (\(LibraryStore.upNextLimit) games)" }
        return card.upNextPosition == nil ? "Add to Up Next" : "Remove from Up Next"
    }

    private func changeMatch(_ ref: MatchRef) async throws {
        guard let api = app.api else { return }
        await saveNotes()
        let changed = try await api.changeMatch(igdbId: igdbId, ref)
        await library.load(.background)
        matchedIgdbId = changed.game.igdbId
    }

    private func showChangedMatch() {
        guard let matchedIgdbId else { return }
        detail = nil
        loadError = nil
        igdbId = matchedIgdbId
        self.matchedIgdbId = nil
    }

    private func removeFromLibrary(_ cardId: Int) async {
        notes = savedNotes
        if await library.remove(cardIds: [cardId]) { await load() }
    }

    private func saveNotes() async {
        guard let cardId, !savingNotes else { return }
        savingNotes = true
        defer { savingNotes = false }
        while notes != savedNotes {
            let text = notes
            guard await library.saveNotes(cardId: cardId, text) else { return }
            savedNotes = text
            showSaved = true
        }
    }

    private func formatted(_ day: String) -> String {
        guard let date = DateParsing.date(day) else { return day }
        return date.formatted(date: .long, time: .omitted)
    }
}

private struct StoreRow: View {
    let store: StoreSource

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(store.platform).font(.subheadline.weight(.semibold))
                if store.psPlus == true { Badge(text: "PS Plus", tint: .blue.opacity(0.9)) }
                if store.platinum == true { Badge(text: "Platinum", systemImage: "trophy.fill", tint: .indigo.opacity(0.9)) }
                else if store.perfect == true { Badge(text: "100%", systemImage: "trophy.fill", tint: .indigo.opacity(0.9)) }
                Spacer()
                if let minutes = store.playtimeForever {
                    Text(minutes > 0 ? Format.playtime(minutes: minutes) : "Unplayed").foregroundStyle(.secondary)
                } else {
                    Text("Playtime unknown").foregroundStyle(.secondary)
                }
            }
            if let title = store.title, !title.isEmpty { Text(title).font(.footnote).foregroundStyle(.secondary) }
            if let total = store.achievementsTotal, total > 0 {
                progress("Achievements", "\(store.achievementsEarned ?? 0) of \(total)", store.trophyProgress)
            } else if let progress = store.trophyProgress {
                self.progress("Trophies", "\(progress)%", progress)
            }
            if let platforms = store.platforms, !platforms.isEmpty {
                Text(platforms.joined(separator: ", ")).font(.footnote).foregroundStyle(.secondary)
            }
            if store.platform == "PlayStation", store.owned == false {
                Text("Played, not purchased").font(.footnote).foregroundStyle(.secondary)
            }
            if let last = DateParsing.date(store.lastPlayedAt) {
                Text("Last played \(last.formatted(date: .abbreviated, time: .omitted))").font(.footnote).foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .combine)
    }

    private func progress(_ label: String, _ text: String, _ percent: Int?) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack { Text(label).font(.footnote); Spacer(); Text(text).font(.footnote.monospacedDigit()) }
            ProgressView(value: Double(percent ?? 0), total: 100)
        }
    }
}

struct PlaytimeHistorySection: View {
    let igdbId: Int
    @Environment(AppModel.self) private var app
    @State private var points: [GameActivity.Point] = []

    private struct Sample: Identifiable { let date: Date; let hours: Double; var id: Date { date } }
    private var samples: [Sample] {
        points.compactMap { point in DateParsing.date(point.date).map { Sample(date: $0, hours: Double(point.minutes) / 60) } }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if points.count >= 2 {
                Text("Playtime history").font(.headline)
                let samples = self.samples
                Chart(samples) { sample in
                    AreaMark(x: .value("Date", sample.date), y: .value("Hours", sample.hours))
                        .foregroundStyle(.tint.opacity(0.15))
                    LineMark(x: .value("Date", sample.date), y: .value("Hours", sample.hours))
                        .foregroundStyle(.tint)
                        .lineStyle(StrokeStyle(lineWidth: 2.5, lineCap: .round, lineJoin: .round))
                    if sample.id == samples.last?.id {
                        PointMark(x: .value("Date", sample.date), y: .value("Hours", sample.hours)).foregroundStyle(.tint)
                    }
                }
                .chartYAxis { AxisMarks(position: .leading) { AxisGridLine(); AxisValueLabel() } }
                .chartYScale(domain: .automatic(includesZero: false))
                .frame(height: 110)
                .accessibilityLabel("Playtime history")
                .accessibilityValue(ActivityLogic.historyCaption(points) ?? "")
                if let caption = ActivityLogic.historyCaption(points) {
                    Text(caption).font(.footnote).foregroundStyle(.secondary)
                }
            }
        }
        .accessibilityIdentifier("playtime-history")
        .task(id: igdbId) {
            guard let api = app.api else { return }
            points = (try? await api.gameActivity(igdbId: igdbId))?.playtimeHistory ?? []
        }
    }
}
