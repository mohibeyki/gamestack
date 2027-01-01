import SwiftUI

struct StatusesView: View {
    @Environment(LibraryStore.self) private var library

    @State private var editing: Column?
    @State private var renameText = ""
    @State private var creating = false
    @State private var newName = ""
    @State private var pendingDelete: Column?

    var body: some View {
        List {
            Section {
                ForEach(library.columns) { column in
                    HStack {
                        Text(column.name)
                        Spacer()
                        Text(countText(column)).foregroundStyle(.secondary).monospacedDigit()
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("status-row-\(column.name)")
                    .swipeActions(edge: .trailing) {
                        Button("Delete", role: .destructive) { pendingDelete = column }
                        Button("Rename") { renameText = column.name; editing = column }.tint(.accentColor)
                    }
                    .contextMenu {
                        Button("Rename", systemImage: "pencil") { renameText = column.name; editing = column }
                        Button("Delete", systemImage: "trash", role: .destructive) { pendingDelete = column }
                    }
                }
                .onMove { source, destination in
                    var ids = library.columns.map(\.id)
                    ids.move(fromOffsets: source, toOffset: destination)
                    Task { await library.reorderStatuses(ids) }
                }
            } footer: {
                Text("Drag to reorder (Edit on iPhone). Swipe or use the context menu to rename or delete. A status must be empty, hidden games included, to be deleted.")
            }
        }
        .navigationTitle("Statuses")
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                EditButton()
                Button { newName = ""; creating = true } label: { Label("Add status", systemImage: "plus") }
            }
        }
        .alert("New status", isPresented: $creating) {
            TextField("Name", text: $newName)
            Button("Cancel", role: .cancel) {}
            Button("Add") {
                let name = newName.trimmingCharacters(in: .whitespacesAndNewlines)
                if !name.isEmpty { Task { await library.createStatus(name: name) } }
            }
        }
        .alert("Rename status", isPresented: Binding(get: { editing != nil }, set: { if !$0 { editing = nil } })) {
            TextField("Name", text: $renameText)
            Button("Cancel", role: .cancel) {}
            Button("Rename") {
                let name = renameText.trimmingCharacters(in: .whitespacesAndNewlines)
                if let column = editing, !name.isEmpty, name != column.name {
                    Task { await library.renameStatus(id: column.id, name: name) }
                }
            }
        }
        .confirmationDialog(
            "Delete \(pendingDelete?.name ?? "status")?", isPresented: Binding(get: { pendingDelete != nil }, set: { if !$0 { pendingDelete = nil } }),
            titleVisibility: .visible
        ) {
            Button("Delete", role: .destructive) {
                if let column = pendingDelete { Task { await library.deleteStatus(column) } }
            }
        }
    }

    private func countText(_ column: Column) -> String {
        let hidden = library.hiddenCount(columnId: column.id)
        let total = (column.cards.count + hidden).formatted()
        return hidden == 0 ? total : "\(total), \(hidden) hidden"
    }
}
