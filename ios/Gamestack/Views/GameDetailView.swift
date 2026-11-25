import SwiftUI

struct GameDetailView: View {
    let igdbId: Int

    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library

    @State private var detail: GameDetail?
    @State private var loadError: String?
    @State private var unreachable = false
    @State private var achievements: [Achievement]?

    @State private var notes = ""
    @State private var savedNotes = ""
    @State private var hasFinishDate = false
    @State private var finishDate = Date()
    @State private var saving = false
    @State private var saveError: String?

    /// The live card from the board (so moves and edits show immediately), else what the detail call returned.
    private var entry: Entry? { library.card(igdbId: igdbId) }
    private var cardId: Int? { entry?.card.id ?? detail?.card?.id }

    var body: some View {
        Group {
            if let detail {
                content(detail)
            } else if let loadError {
                ErrorStateView(message: loadError, unreachable: unreachable) { Task { await load() } }
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .navigationTitle(detail?.game.name ?? entry?.card.game.name ?? "Game")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: igdbId) { await load() }
        .alert("Couldn't save", isPresented: Binding(get: { saveError != nil }, set: { if !$0 { saveError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(saveError ?? "") }
        .onDisappear { if notes != savedNotes { Task { await saveNotes() } } }
    }

    // MARK: content

    private func content(_ detail: GameDetail) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header(detail)
                if !detail.stores.isEmpty { storesSection(detail.stores) }
                if let cardId { cardSection(cardId) } else { notInLibrary }
                if let achievements, !achievements.isEmpty { AchievementsSection(achievements: achievements) }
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
        return HStack(alignment: .top, spacing: 16) {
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

    private func cardSection(_ cardId: Int) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            section("Status") {
                Menu {
                    ForEach(library.columns) { column in
                        Button {
                            Task { await library.move(cardId: cardId, to: column) }
                        } label: {
                            if column.id == entry?.column.id { Label(column.name, systemImage: "checkmark") } else { Text(column.name) }
                        }
                    }
                } label: {
                    HStack {
                        Text(entry?.column.name ?? "Choose status")
                        Spacer()
                        Image(systemName: "chevron.up.chevron.down").font(.footnote).foregroundStyle(.secondary)
                    }
                    .padding(12)
                    .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                .accessibilityLabel("Status, \(entry?.column.name ?? "none")")
            }
            section("Your rating") {
                HStack {
                    StarRating(rating: entry?.card.userRating ?? detail?.card?.userRating) { rating in
                        Task { await update(cardId, userRating: .some(rating)) }
                    }
                    .font(.title2)
                    Spacer()
                    if (entry?.card.userRating ?? detail?.card?.userRating) != nil {
                        Button("Clear") { Task { await update(cardId, userRating: .some(nil)) } }.font(.footnote)
                    }
                }
            }
            section("Finished") {
                Toggle("Finish date", isOn: $hasFinishDate)
                    .onChange(of: hasFinishDate) { _, on in
                        if !on, (entry?.card.finishDate ?? detail?.card?.finishDate) != nil {
                            Task { await update(cardId, finishDate: .some(nil)) }
                        } else if on, (entry?.card.finishDate ?? detail?.card?.finishDate) == nil {
                            Task { await update(cardId, finishDate: .some(DateParsing.dayString(finishDate))) }
                        }
                    }
                if hasFinishDate {
                    DatePicker("Finished on", selection: $finishDate, in: ...Date.now, displayedComponents: .date)
                        .onChange(of: finishDate) { _, date in
                            let day = DateParsing.dayString(date)
                            guard day != (entry?.card.finishDate ?? detail?.card?.finishDate) else { return }
                            Task { await update(cardId, finishDate: .some(day)) }
                        }
                }
            }
            section("Notes") {
                TextEditor(text: $notes)
                    .frame(minHeight: 120)
                    .scrollContentBackground(.hidden)
                    .padding(8)
                    .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                    .accessibilityLabel("Notes")
                HStack {
                    Spacer()
                    Button(saving ? "Saving…" : "Save notes") { Task { await saveNotes() } }
                        .buttonStyle(.bordered)
                        .disabled(notes == savedNotes || saving)
                }
            }
        }
    }

    private var notInLibrary: some View {
        section("Library") {
            Text("This game isn't in your library. Add it from the library's + button.").foregroundStyle(.secondary)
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
            Text(title).font(.headline)
            content()
        }
    }

    // MARK: data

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
            let finish = DateParsing.date(card?.finishDate ?? loaded.card?.finishDate)
            hasFinishDate = finish != nil
            finishDate = finish ?? .now
        } catch is CancellationError {
            return
        } catch {
            app.handle(error)
            loadError = error.userMessage
            unreachable = (error as? APIError)?.isUnreachable ?? false
        }
        // Per-achievement data comes from a newer endpoint; older servers 404 and the section stays hidden.
        achievements = try? await api.achievements(igdbId: igdbId)
    }

    private func update(_ cardId: Int, userRating: Int?? = nil, finishDate: String?? = nil) async {
        guard let api = app.api else { return }
        do {
            let result = try await api.updateCard(id: cardId, userRating: userRating, finishDate: finishDate)
            library.apply(result)
            if let detail, var card = detail.card, card.id == cardId {
                card.userRating = result.userRating
                card.finishDate = result.finishDate
                self.detail?.card = card
            }
        } catch {
            app.handle(error)
            saveError = error.userMessage
        }
    }

    private func saveNotes() async {
        guard let api = app.api, let cardId, notes != savedNotes else { return }
        saving = true
        defer { saving = false }
        let text = notes
        do {
            let result = try await api.updateCard(id: cardId, notes: .some(text))
            savedNotes = text
            library.apply(result)
        } catch {
            app.handle(error)
            saveError = error.userMessage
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

/// Shown only when the server provides per-achievement data (see `AchievementsProviding`).
struct AchievementsSection: View {
    let achievements: [Achievement]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Achievements").font(.headline)
            ForEach(Array(achievements.enumerated()), id: \.offset) { _, achievement in
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: achievement.earned == true ? "checkmark.seal.fill" : "seal")
                        .foregroundStyle(achievement.earned == true ? Color.green : Color.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(achievement.name ?? "Achievement").font(.subheadline.weight(.semibold))
                        if let text = achievement.description { Text(text).font(.footnote).foregroundStyle(.secondary) }
                    }
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}
