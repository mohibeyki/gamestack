import SwiftUI

/// Search IGDB and add a game to the status being viewed.
struct AddGameView: View {
    /// The status the library is showing; nil (All) lets the server choose its default.
    let columnId: Int?

    @Environment(AppModel.self) private var app
    @Environment(LibraryStore.self) private var library
    @Environment(\.dismiss) private var dismiss

    @State private var query = ""
    @State private var results: [IGDBSearchResult] = []
    @State private var searching = false
    @State private var searched = false
    @State private var error: String?
    @State private var adding: Int?
    @State private var added: Set<Int> = []
    /// Added games that IGDB lists as DLC: the server links them to their base game instead of making a card.
    @State private var addedAsDLC: Set<Int> = []

    private var targetName: String { library.column(columnId)?.name ?? "your library" }

    var body: some View {
        NavigationStack {
            List {
                if let error, !results.isEmpty {
                    Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                        .accessibilityIdentifier("add-game-error")
                }
                ForEach(results) { result in
                    HStack(spacing: 12) {
                        CoverImage(url: ServerURL.image(result.coverUrl), title: result.name, cornerRadius: 6).frame(width: 44)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(result.name).font(.body.weight(.medium))
                            if let year = result.releaseDate?.prefix(4) { Text(String(year)).font(.footnote).foregroundStyle(.secondary) }
                        }
                        Spacer()
                        if addedAsDLC.contains(result.igdbId) {
                            Label("Added as DLC", systemImage: "checkmark.circle.fill").foregroundStyle(.green).font(.footnote)
                        } else if added.contains(result.igdbId) {
                            Label("Added", systemImage: "checkmark.circle.fill").labelStyle(.iconOnly).foregroundStyle(.green)
                        } else if adding == result.igdbId {
                            ProgressView()
                        } else {
                            Button("Add") { Task { await add(result) } }
                                .buttonStyle(.bordered)
                                .accessibilityLabel("Add \(result.name) to \(targetName)")
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .overlay {
                if searching { ProgressView() }
                else if let error, results.isEmpty {
                    ContentUnavailableView {
                        Label("Search failed", systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(error)
                    } actions: {
                        if !query.trimmingCharacters(in: .whitespaces).isEmpty {
                            Button("Try again") { Task { await search() } }
                        }
                    }
                    .accessibilityIdentifier("add-game-error")
                } else if searched && results.isEmpty && error == nil {
                    ContentUnavailableView.search(text: query)
                } else if !searched {
                    ContentUnavailableView("Find a game", systemImage: "magnifyingglass",
                                           description: Text("Search IGDB by title. The game is added to \(targetName)."))
                }
            }
            .navigationTitle("Add game")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Game title")
            .onSubmit(of: .search) { Task { await search() } }
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }.accessibilityIdentifier("add-game-done")
                }
            }
        }
        .presentationDetents([.large])
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, let api = app.api else { return }
        searching = true
        error = nil
        defer { searching = false }
        do {
            results = try await api.searchIGDB(text)
            searched = true
        } catch is CancellationError {
        } catch {
            app.handle(error)
            results = []
            searched = true
            self.error = Self.friendly(error.userMessage)
        }
    }

    /// The server tells you to use its Sync tab for IGDB credentials; this app has no such screen, the web app does.
    private static func friendly(_ message: String) -> String {
        message.localizedCaseInsensitiveContains("credentials")
            ? "IGDB isn't set up on this server. Add its credentials in the web app, then search again."
            : message
    }

    private func add(_ result: IGDBSearchResult) async {
        adding = result.igdbId
        defer { adding = nil }
        do {
            let response = try await library.addGame(igdbId: result.igdbId, columnId: columnId)
            added.insert(result.igdbId)
            if response.isDlc { addedAsDLC.insert(result.igdbId) }
        } catch {
            self.error = error.userMessage
        }
    }
}
