import Observation

/// The syncs queued or running now. It looks when the app opens and when `check()` is called, then every 2 s while one runs.
@Observable @MainActor
final class SyncActivity {
    private let app: AppModel
    private(set) var running: [SyncRun] = []
    private var task: Task<Void, Never>?

    init(app: AppModel) { self.app = app }

    func check() {
        guard task == nil else { return }
        task = Task { [weak self] in
            while let self, !Task.isCancelled {
                if let runs = try? await app.api?.syncRuns() { running = runs.filter(\.isActive) }
                guard !running.isEmpty else { break }
                try? await Task.sleep(for: .seconds(2))
            }
            if !Task.isCancelled { self?.task = nil }
        }
    }

    func reset() {
        task?.cancel()
        task = nil
        running = []
        check()
    }
}
