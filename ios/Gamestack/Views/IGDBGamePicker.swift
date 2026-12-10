import SwiftUI

/// Pick the IGDB game for a store title or a library entry: search IGDB, or type an IGDB ID or an igdb.com link.
struct IGDBGamePicker<Extra: View>: View {
    let navigationTitle: String
    let subject: String
    var detail: String?
    let initialQuery: String
    var loadSuggestions: () async -> [GameSummary] = { [] }
    let choose: (MatchRef) async throws -> Void
    @ViewBuilder var extra: (_ working: Bool, _ run: @escaping (@escaping () async throws -> Void) async -> Void) -> Extra

    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    @State private var query = ""
    @State private var reference = ""
    @State private var results: [GameSummary] = []
    @State private var suggestions: [GameSummary] = []
    @State private var searching = false
    @State private var working = false
    @State private var error: String?

    private var trimmedReference: String { reference.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(subject).font(.headline)
                    if let detail { Text(detail).font(.footnote).foregroundStyle(.secondary) }
                }
                if let error { Section { StatusMessage(error, .error).accessibilityIdentifier("picker-error") } }
                Section {
                    TextField("IGDB ID or link", text: $reference)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .submitLabel(.go)
                        .onSubmit { submitReference() }
                        .accessibilityIdentifier("igdb-ref-field")
                    Button("Use this ID or link") { submitReference() }
                        .disabled(trimmedReference.isEmpty || working)
                        .accessibilityIdentifier("igdb-ref-submit")
                } header: { Text("IGDB ID or link") } footer: { Text("For example 1942, or a link from igdb.com/games.") }
                if !suggestions.isEmpty {
                    Section("Suggestions") { ForEach(suggestions) { gameRow($0) } }
                }
                Section("IGDB search") {
                    if searching { ProgressView() }
                    ForEach(results) { gameRow($0) }
                    if results.isEmpty && !searching { Text("Search for the right title above.").foregroundStyle(.secondary) }
                }
                extra(working, run)
            }
            .navigationTitle(navigationTitle)
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search IGDB")
            .onSubmit(of: .search) { Task { await search() } }
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() }.disabled(working) } }
            .interactiveDismissDisabled(working)
            .task {
                query = initialQuery
                suggestions = await loadSuggestions()
                await search()
            }
        }
    }

    private func gameRow(_ game: GameSummary) -> some View {
        Button { Task { await run { try await choose(.id(game.igdbId)) } } } label: {
            HStack(spacing: 10) {
                CoverImage(url: ServerURL.image(game.coverUrl), title: game.name, cornerRadius: 4).frame(width: 36)
                VStack(alignment: .leading) {
                    Text(game.name).foregroundStyle(.primary)
                    if let year = game.releaseDate?.prefix(4) { Text(String(year)).font(.footnote).foregroundStyle(.secondary) }
                }
                Spacer()
            }
        }
        .disabled(working)
        .accessibilityLabel("Link to \(game.name)")
    }

    private func submitReference() {
        let text = trimmedReference
        guard !text.isEmpty else { return }
        Task { await run { try await choose(.text(text)) } }
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, let api = app.api else { return }
        searching = true
        defer { searching = false }
        do {
            results = try await api.searchIGDB(text).map {
                GameSummary(igdbId: $0.igdbId, name: $0.name, slug: $0.slug, coverUrl: $0.coverUrl,
                            aggregatedRating: $0.aggregatedRating, releaseDate: $0.releaseDate)
            }
            error = nil
        } catch is CancellationError {
        } catch { self.error = error.userMessage }
    }

    /// Runs one action; the sheet closes when it works and shows the server's message when it fails.
    private func run(_ action: @escaping () async throws -> Void) async {
        guard !working else { return }
        working = true
        defer { working = false }
        do {
            try await action()
            dismiss()
        } catch is CancellationError {
        } catch {
            app.handle(error)
            self.error = error.userMessage
        }
    }
}
