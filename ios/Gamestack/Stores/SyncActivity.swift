import Observation

enum SyncSchedule {
    static let pollInterval: Duration = .seconds(2)
    static let afterProgress: Duration = .milliseconds(300)
    static let maxBackoff: Duration = .seconds(30)

    static func nextDelay(reply: SyncStep?, askedAgain: Bool, failureDelay: Duration) -> Duration? {
        guard let reply else { return max(pollInterval, failureDelay) }
        guard askedAgain || reply.pending else { return nil }
        return askedAgain || reply.advanced != nil ? afterProgress : pollInterval
    }

    static func backoff(after failureDelay: Duration) -> Duration { min(max(failureDelay * 2, pollInterval), maxBackoff) }
}

@Observable @MainActor
final class SyncActivity {
    private let app: AppModel
    private(set) var running: [SyncRun] = []
    private var driver: Task<Void, Never>?
    private var askedAgain = false

    init(app: AppModel) { self.app = app }

    func check() {
        guard driver == nil else { askedAgain = true; return }
        driver = Task { [weak self] in
            await self?.drive()
            if !Task.isCancelled { self?.driver = nil }
        }
    }

    func stop() {
        driver?.cancel()
        driver = nil
    }

    func reset() {
        stop()
        running = []
        check()
    }

    private func drive() async {
        var failureDelay: Duration = .zero
        while !Task.isCancelled, let api = app.api {
            askedAgain = false
            let progress = Task { await pollProgress(api) }
            let reply: SyncStep?
            do {
                reply = try await api.syncStep()
            } catch {
                progress.cancel()
                if error is CancellationError || Task.isCancelled { return }
                app.handle(error)
                if let apiError = error as? APIError, apiError.isSignInRequired || apiError == .unsupported { return }
                reply = nil
            }
            progress.cancel()
            if let reply {
                running = reply.runs.filter(\.isActive)
                failureDelay = .zero
            } else {
                failureDelay = SyncSchedule.backoff(after: failureDelay)
            }
            guard let delay = SyncSchedule.nextDelay(reply: reply, askedAgain: askedAgain, failureDelay: failureDelay) else { return }
            try? await Task.sleep(for: delay)
        }
    }

    private func pollProgress(_ api: APIClient) async {
        while !Task.isCancelled {
            try? await Task.sleep(for: SyncSchedule.pollInterval)
            guard !Task.isCancelled, let runs = try? await api.syncRuns() else { continue }
            if !Task.isCancelled { running = runs.filter(\.isActive) }
        }
    }
}
