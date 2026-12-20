import AppIntents

struct StartJARVISTrackingIntent: AppIntent {
    static var title: LocalizedStringResource = "Start JARVIS tracking"
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        let status = LocationTracker.shared.startFromSavedConfiguration()
        return .result(dialog: "\(status)")
    }
}

struct StopJARVISTrackingIntent: AppIntent {
    static var title: LocalizedStringResource = "Stop JARVIS tracking"
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        LocationTracker.shared.stop()
        return .result(dialog: "JARVIS tracking is off.")
    }
}

struct JARVISShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: StartJARVISTrackingIntent(),
            phrases: ["Start tracking with \(.applicationName)"],
            shortTitle: "Start Tracking",
            systemImageName: "location.fill"
        )
        AppShortcut(
            intent: StopJARVISTrackingIntent(),
            phrases: ["Stop tracking with \(.applicationName)"],
            shortTitle: "Stop Tracking",
            systemImageName: "location.slash"
        )
    }
}
