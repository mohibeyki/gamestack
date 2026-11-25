import SwiftUI

/// "Who's playing?": pick, add, rename or delete a profile.
struct ProfilePickerView: View {
    @Environment(AppModel.self) private var app

    @State private var profiles: [Profile] = []
    @State private var loading = true
    @State private var error: String?
    @State private var unreachable = false
    @State private var showingNew = false
    @State private var renaming: Profile?
    @State private var deleting: Profile?
    @State private var showingServer = false

    var body: some View {
        NavigationStack {
            Group {
                if loading && profiles.isEmpty {
                    ProgressView("Loading profiles…").frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let error, profiles.isEmpty {
                    ErrorStateView(message: error, unreachable: unreachable) { Task { await load() } }
                } else {
                    grid
                }
            }
            .navigationTitle("Who's playing?")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { showingServer = true } label: { Label("Server", systemImage: "server.rack") }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { showingNew = true } label: { Label("Add profile", systemImage: "plus") }
                }
            }
            .task { await load() }
            .refreshable { await load() }
            .sheet(isPresented: $showingServer) { ServerSetupView(onDone: { Task { await load() } }) }
            .alert("New profile", isPresented: $showingNew) { NameAlert(title: "Create") { name in await create(name) } }
            .alert("Rename profile", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
                NameAlert(title: "Rename", initial: renaming?.name ?? "") { name in await rename(name) }
            }
            .confirmationDialog(
                "Delete \(deleting?.name ?? "profile")?",
                isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                titleVisibility: .visible
            ) {
                Button("Delete profile and its library", role: .destructive) {
                    if let profile = deleting { Task { await delete(profile) } }
                }
            } message: { Text("This removes the profile's library, ratings, notes and store connections from the server.") }
        }
    }

    private var grid: some View {
        ScrollView {
            if let notice = app.notice {
                Text(notice).font(.footnote).foregroundStyle(.secondary).padding(.top)
            }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 130, maximum: 180), spacing: 20)], spacing: 20) {
                ForEach(profiles) { profile in
                    Button { app.select(profile: profile) } label: {
                        VStack(spacing: 10) {
                            ZStack {
                                RoundedRectangle(cornerRadius: 22, style: .continuous)
                                    .fill(Color(hue: Double(profile.name.unicodeScalars.reduce(0) { ($0 * 31 + Int($1.value)) % 360 }) / 360, saturation: 0.45, brightness: 0.8).gradient)
                                Text(profile.name.prefix(1).uppercased())
                                    .font(.system(size: 52, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                            }
                            .frame(width: 110, height: 110)
                            Text(profile.name).font(.headline).lineLimit(1)
                        }
                        .padding(8)
                        .contentShape(.hoverEffect, RoundedRectangle(cornerRadius: 26, style: .continuous))
                        .hoverEffect(.lift)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Play as \(profile.name)")
                    .contextMenu {
                        Button("Rename", systemImage: "pencil") { renaming = profile }
                        Button("Delete", systemImage: "trash", role: .destructive) { deleting = profile }
                    }
                }
            }
            .padding()
            if let error {
                Text(error).font(.footnote).foregroundStyle(.red).padding()
            }
            if profiles.isEmpty {
                ContentUnavailableView("No profiles yet", systemImage: "person.crop.circle.badge.plus",
                                       description: Text("Add a profile to start your library."))
            }
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        loading = true
        defer { loading = false }
        do {
            profiles = try await api.profiles()
            error = nil
        } catch is CancellationError {
        } catch {
            self.error = error.userMessage
            unreachable = (error as? APIError)?.isUnreachable ?? false
        }
    }

    private func create(_ name: String) async {
        guard let api = app.api else { return }
        do {
            let profile = try await api.createProfile(name: name)
            profiles.append(profile)
            profiles.sort { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
            error = nil
        } catch { self.error = error.userMessage }
    }

    private func rename(_ name: String) async {
        guard let api = app.api, let profile = renaming else { return }
        do {
            let updated = try await api.renameProfile(id: profile.id, name: name)
            if let i = profiles.firstIndex(of: profile) { profiles[i] = updated }
            error = nil
        } catch { self.error = error.userMessage }
        renaming = nil
    }

    private func delete(_ profile: Profile) async {
        guard let api = app.api else { return }
        do {
            try await api.deleteProfile(id: profile.id)
            profiles.removeAll { $0.id == profile.id }
            error = nil
        } catch { self.error = error.userMessage }
        deleting = nil
    }
}

/// A text field with Cancel and an action button, for use inside `.alert`.
struct NameAlert: View {
    let title: String
    var initial = ""
    let action: (String) async -> Void
    @State private var name = ""

    var body: some View {
        TextField("Name", text: $name)
            .onAppear { name = initial }
        Button(title) {
            let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return }
            Task { await action(trimmed) }
        }
        Button("Cancel", role: .cancel) {}
    }
}
