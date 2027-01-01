import SwiftUI

struct PlayNextRoute: Hashable {}

struct PlayNextView: View {
    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(WindowState.self) private var window
    @State private var query = PlayNext.Query()
    @State private var result: PlayNext?
    @State private var answered: Request?
    @State private var loadError: Error?
    @State private var acting = false

    private struct Request: Equatable {
        let query: PlayNext.Query
        let board: Int
        let snoozes: Int
    }

    private struct Suggestion: Identifiable {
        let option: PlayNext.Option
        let card: Card
        var id: Int { option.cardId }
    }

    private var request: Request { Request(query: query, board: library.boardVersion, snoozes: library.playNextVersion) }
    private var busy: Bool { acting || answered?.query != query || answered?.snoozes != library.playNextVersion || library.isOffline }
    private var filtered: Bool { query.maxHours != nil || query.store != nil }

    private var suggestions: [Suggestion] {
        (result?.options ?? []).compactMap { option in
            library.card(igdbId: option.igdbId).flatMap { entry in
                option.fits(entry) ? Suggestion(option: option, card: entry.card) : nil
            }
        }
    }

    var body: some View {
        Group {
            if result == nil, let loadError {
                ErrorStateView(error: loadError) { Task { await load() } }
            } else if result == nil {
                ProgressView("Looking through your library…").frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                content
            }
        }
        .navigationTitle("What to play next")
        .task(id: request) { await load() }
        .onDisappear { Task { await library.refreshPlayNext() } }
    }

    private var content: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                OfflineBanner()
                Text("A few games from your library, each for a different reason.")
                    .font(.subheadline).foregroundStyle(.secondary)
                    .padding(.horizontal)
                filters
                if let loadError {
                    Text(loadError.userMessage).foregroundStyle(.red).padding(.horizontal)
                }
                if !suggestions.isEmpty {
                    ForEach(suggestions) { row($0) }
                    more
                } else if answered == request {
                    emptyState
                }
            }
            .padding(.vertical, 8)
            .frame(maxWidth: 720)
            .frame(maxWidth: .infinity)
        }
        .refreshable { await load() }
    }

    private var filters: some View {
        VStack(alignment: .leading, spacing: 8) {
            chipRow {
                ForEach(PlayNext.timeLimits, id: \.self) { hours in
                    chip(hours.map { "Up to \($0) h" } ?? "Any length", on: query.maxHours == hours, id: "length-\(hours.map(String.init) ?? "any")") {
                        query = PlayNext.Query(maxHours: hours, store: query.store)
                    }
                }
            }
            if let stores = result?.stores, stores.count > 1 {
                chipRow {
                    chip("All stores", on: query.store == nil, id: "store-any") { query = PlayNext.Query(maxHours: query.maxHours) }
                    ForEach(stores) { store in
                        chip(store.name, on: query.store == store.key, id: "store-\(store.key)") {
                            query = PlayNext.Query(maxHours: query.maxHours, store: store.key)
                        }
                    }
                }
            }
        }
    }

    private func chipRow<Chips: View>(@ViewBuilder _ chips: () -> Chips) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) { chips() }.padding(.horizontal).padding(.vertical, 1)
        }
    }

    private func chip(_ title: String, on: Bool, id: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).font(.subheadline.weight(.medium))
                .padding(.vertical, 7).padding(.horizontal, 14)
                .background(on ? Color.accentColor.opacity(0.22) : Color.secondary.opacity(0.12), in: Capsule())
                .overlay(Capsule().stroke(on ? Color.accentColor : .clear, lineWidth: 1))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
        .accessibilityIdentifier(id)
    }

    private func row(_ suggestion: Suggestion) -> some View {
        let option = suggestion.option
        let card = suggestion.card
        return VStack(alignment: .leading, spacing: 12) {
            Button { window.path.append(option.igdbId) } label: {
                ReflowStack(alignment: .top, spacing: 12) {
                    CoverImage(url: card.coverURL, title: option.name, cornerRadius: 8).frame(width: 72)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(option.label).textCase(.uppercase)
                            .font(.caption.weight(.semibold)).foregroundStyle(Color.accentColor).tracking(0.8)
                        Text(option.name).font(.headline).foregroundStyle(.primary)
                        Text(PlayNext.keepHours(option.reason)).font(.subheadline).foregroundStyle(.primary)
                        Text(PlayNext.keepHours(option.details)).font(.caption).foregroundStyle(.secondary)
                    }
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("suggestion-\(option.igdbId)")
            ReflowStack(spacing: 10) {
                if let playing = result?.playingStatus {
                    Button("Start playing") { act { await library.move(cardId: card.id, toColumn: playing.id) } }
                        .buttonStyle(.borderedProminent)
                        .accessibilityIdentifier("suggestion-start")
                }
                Button("Not now") { act { await library.snooze(card) } }
                    .buttonStyle(.bordered)
                    .accessibilityIdentifier("suggestion-not-now")
                Menu {
                    Button("Add to Up Next", systemImage: "text.badge.plus") { act { await library.addToUpNext(card) } }
                    if let skip = result?.skipStatus {
                        Button("Not interested", systemImage: "nosign") { act { await library.move(cardId: card.id, toColumn: skip.id) } }
                    }
                } label: {
                    Text("More")
                }
                .buttonStyle(.bordered)
                .accessibilityIdentifier("suggestion-more")
            }
            .disabled(busy)
        }
        .padding(12)
        .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .padding(.horizontal)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder private var more: some View {
        if let result, result.hasMore || query.round > 0 {
            Button { query.round = result.hasMore ? query.round + 1 : 0 } label: {
                Label(result.hasMore ? "Show others" : "Start over", systemImage: "dice").frame(maxWidth: .infinity)
            }
            .buttonStyle(.bordered)
            .controlSize(.large)
            .disabled(busy)
            .padding(.horizontal)
            .accessibilityIdentifier("show-others")
        }
    }

    private var emptyState: some View {
        ContentUnavailableView {
            Label(filtered ? "Nothing fits" : "Nothing to suggest yet", systemImage: "dice")
        } description: {
            Text(filtered ? "No game fits these choices. Try more time or another store."
                          : "Add games or connect a store. Games you own and did not finish show up here.")
        } actions: {
            if filtered {
                Button("Clear choices") { query = PlayNext.Query() }.buttonStyle(.borderedProminent)
            } else {
                Button("Go to your library") {
                    window.path = NavigationPath()
                    window.destination = .library(columnId: nil)
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }

    private func act(_ change: @escaping () async -> Void) {
        acting = true
        Task {
            await change()
            acting = false
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        let asked = request
        do {
            let answer = try await api.playNext(asked.query)
            guard asked == request else { return }
            if answer.options.isEmpty, asked.query.round > 0 {
                query.round = 0
                return
            }
            result = answer
            loadError = nil
            answered = asked
        } catch is CancellationError {
        } catch {
            app.handle(error)
            loadError = error
            answered = asked
        }
    }
}
