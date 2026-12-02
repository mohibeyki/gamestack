import SwiftUI

struct SessionErrorView: View {
    @Environment(AppModel.self) private var app
    let message: String

    var body: some View {
        ContentUnavailableView {
            Label("Can't reach the server", systemImage: "wifi.exclamationmark")
        } description: {
            Text(message)
        } actions: {
            Button("Try again") { Task { await app.refreshSession() } }.buttonStyle(.borderedProminent)
            Button("Change server") { app.disconnect() }
        }
    }
}
