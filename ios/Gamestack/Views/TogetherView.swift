import SwiftUI

struct TogetherView: View {
    @Environment(AppModel.self) private var app
    @State private var people: [Person] = []
    @State private var selected: [Int]?
    @State private var multiplayerOnly = false
    @State private var result: Together?
    @State private var loadError: Error?
    @State private var answered: Query?

    private struct Query: Equatable {
        let people: [Int]
        let multiplayerOnly: Bool
    }

    private var chosen: [Int] { selected ?? people.filter(\.me).map(\.id) }
    private var query: Query { Query(people: chosen, multiplayerOnly: multiplayerOnly) }
    private var updating: Bool { result != nil && loadError == nil && answered != query }

    var body: some View {
        Group {
            if let loadError, people.isEmpty { ErrorStateView(error: loadError) { Task { await loadPeople() } } }
            else if people.isEmpty { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
            else { content }
        }
        .navigationTitle("Play together")
        .task { await loadPeople() }
        .task(id: query) {
            guard !people.isEmpty else { return }
            try? await Task.sleep(for: .milliseconds(200))
            guard !Task.isCancelled else { return }
            await load()
        }
    }

    private var content: some View {
        List {
            Section {
                peopleChips
                Toggle("Multiplayer only", isOn: $multiplayerOnly).accessibilityIdentifier("together-multiplayer")
                if updating { Text("Updating…").font(.footnote).foregroundStyle(.secondary).accessibilityIdentifier("together-updating") }
            }
            if let loadError, result != nil {
                Text(loadError.userMessage).foregroundStyle(.red)
            }
            if let result {
                if result.games.isEmpty {
                    ContentUnavailableView {
                        Label("Nothing to play yet", systemImage: "person.2")
                    } description: {
                        Text(multiplayerOnly ? "No known multiplayer games for this group. Turn off Multiplayer only to see everything." : "These people have no games in their libraries yet.")
                    }
                    .listRowBackground(Color.clear)
                } else {
                    Section {
                        ForEach(result.games) { game in TogetherRow(game: game, people: people) }
                    } footer: {
                        if result.total > result.games.count { Text("Top \(result.games.count) of \(result.total)") }
                    }
                    .accessibilityIdentifier("together-list")
                }
            } else if let loadError {
                Text(loadError.userMessage).foregroundStyle(.secondary)
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
        .refreshable { await load() }
    }

    private var peopleChips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(people) { person in
                    let on = chosen.contains(person.id)
                    Button { toggle(person) } label: {
                        HStack(spacing: 6) {
                            PersonAvatar(person: person, size: 22).accessibilityHidden(true)
                            Text(person.me ? "\(person.name) (you)" : person.name).font(.subheadline.weight(.medium))
                        }
                        .padding(.vertical, 5).padding(.leading, 5).padding(.trailing, 12)
                        .background(on ? Color.accentColor.opacity(0.22) : Color.secondary.opacity(0.12), in: Capsule())
                        .overlay(Capsule().stroke(on ? Color.accentColor : .clear, lineWidth: 1))
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(on ? .isSelected : [])
                    .accessibilityIdentifier("together-person-\(person.id)")
                }
            }
            .padding(.vertical, 2)
        }
        .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
    }

    private func toggle(_ person: Person) {
        var ids = Set(chosen)
        if ids.contains(person.id) { ids.remove(person.id) } else { ids.insert(person.id) }
        if !ids.isEmpty { selected = people.map(\.id).filter(ids.contains) }
    }

    private func loadPeople() async {
        guard let api = app.api else { return }
        do {
            people = try await api.people()
            loadError = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            loadError = error
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        let requested = query
        loadError = nil
        do {
            let answer = try await api.together(people: requested.people, multiplayerOnly: requested.multiplayerOnly)
            result = answer
            answered = requested
            loadError = nil
        } catch is CancellationError {
        } catch {
            app.handle(error)
            loadError = error
        }
    }
}

private struct TogetherRow: View {
    let game: Together.Game
    let people: [Person]

    var body: some View {
        NavigationLink(value: game.igdbId) { row }
    }

    private var row: some View {
        HStack(alignment: .top, spacing: 12) {
            CoverImage(url: ServerURL.image(game.coverUrl, large: false), title: game.title, cornerRadius: 6).frame(width: 48)
            VStack(alignment: .leading, spacing: 4) {
                Text(game.title).font(.body.weight(.medium))
                Text(game.reason).font(.footnote).foregroundStyle(.secondary)
                HStack(spacing: 4) {
                    ForEach(game.people, id: \.id) { member in
                        if let person = people.first(where: { $0.id == member.id }) {
                            PersonAvatar(person: person, size: 20).opacity(member.owned ? 1 : 0.45)
                                .accessibilityLabel("\(person.name) \(member.status)")
                        }
                    }
                    if !game.platforms.isEmpty {
                        Text(game.platforms.joined(separator: ", ")).font(.caption).foregroundStyle(.secondary).padding(.leading, 4)
                    }
                }
            }
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("together-row-\(game.igdbId)")
    }
}

private struct PersonAvatar: View {
    let person: Person
    let size: CGFloat

    var body: some View {
        Group {
            if let url = ServerURL.image(person.avatarUrl, large: false) {
                AsyncImage(url: url) { $0.resizable().scaledToFill() } placeholder: { initial }
            } else {
                initial
            }
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
    }

    private var initial: some View {
        Text(String(person.name.prefix(1)).uppercased())
            .font(.system(size: size * 0.5, weight: .bold))
            .frame(width: size, height: size)
            .background(Color.accentColor.opacity(0.25))
    }
}
