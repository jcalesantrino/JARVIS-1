import AppIntents
import AVFoundation
import Combine
import CoreLocation
import EventKit
import Foundation
import MapKit
import Security
import SwiftUI
import UIKit

private struct LocationUploadResponse: Decodable {
    let stored: Bool
}

@main
struct JARVISLocationTrackerApp: App {
    var body: some Scene {
        WindowGroup {
            TrackerView()
        }
    }
}

@MainActor
final class LocationTracker: NSObject, ObservableObject, CLLocationManagerDelegate {
    static let shared = LocationTracker()

    @Published private(set) var isEnabled = UserDefaults.standard.bool(
        forKey: "locationTrackingEnabled"
    )
    @Published private(set) var status = "Tracking is off."
    @Published private(set) var driveStatus = "Drive alerts are not configured."
    @Published private(set) var speakAlerts = UserDefaults.standard.object(
        forKey: "speakAlerts"
    ) as? Bool ?? true
    @Published private(set) var speakReplies = UserDefaults.standard.object(
        forKey: "speakReplies"
    ) as? Bool ?? true

    private let manager = CLLocationManager()
    private let eventStore = EKEventStore()
    private let speechSynthesizer = AVSpeechSynthesizer()
    private var endpoint = UserDefaults.standard.string(
        forKey: "locationServerURL"
    ) ?? ""
    private var token = KeychainToken.load()
    private var ntfyServerURL = UserDefaults.standard.string(
        forKey: "ntfyServerURL"
    ) ?? "https://ntfy.sh"
    private var ntfyTopic = UserDefaults.standard.string(forKey: "ntfyTopic") ?? ""
    private var ntfyToken = KeychainToken.load(account: "ntfy")
    private var departureBufferMinutes = UserDefaults.standard.object(
        forKey: "departureBufferMinutes"
    ) == nil ? 10 : UserDefaults.standard.integer(forKey: "departureBufferMinutes")
    private var lastUpload = UserDefaults.standard.object(
        forKey: "lastLocationUpload"
    ) as? Date ?? .distantPast
    private var locationCheckInProgress = false
    private var alertedDepartures = Set(
        UserDefaults.standard.stringArray(forKey: "alertedDepartures") ?? []
    )

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
        manager.distanceFilter = kCLDistanceFilterNone
        manager.pausesLocationUpdatesAutomatically = false
        manager.allowsBackgroundLocationUpdates = true
        if isEnabled {
            updateAuthorization()
        }
    }

    func start(
        serverURL: String,
        token: String,
        ntfyServerURL: String,
        ntfyTopic: String,
        ntfyToken: String,
        departureBufferMinutes: Int
    ) -> Bool {
        let trimmedURL = serverURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedNtfyServer = ntfyServerURL.trimmingCharacters(
            in: .whitespacesAndNewlines
        )
        let trimmedNtfyTopic = ntfyTopic.trimmingCharacters(
            in: .whitespacesAndNewlines
        )
        let trimmedNtfyToken = ntfyToken.trimmingCharacters(
            in: .whitespacesAndNewlines
        )
        guard let url = URL(string: trimmedURL),
              url.scheme?.lowercased() == "https",
              url.host != nil else {
            status = "Enter the HTTPS address of your JARVIS server."
            return false
        }
        guard trimmedToken.count >= 32 else {
            status = "Enter the private location token from your server settings."
            return false
        }
        guard let ntfyURL = URL(string: trimmedNtfyServer),
              ntfyURL.scheme?.lowercased() == "https",
              ntfyURL.host != nil else {
            driveStatus = "Enter an HTTPS ntfy server URL."
            return false
        }
        guard !trimmedNtfyTopic.isEmpty,
              !trimmedNtfyTopic.contains("/") else {
            driveStatus = "Enter a valid ntfy topic."
            return false
        }
        guard (0...60).contains(departureBufferMinutes) else {
            driveStatus = "Departure buffer must be between 0 and 60 minutes."
            return false
        }
        guard KeychainToken.save(trimmedToken) else {
            status = "Could not securely save the location token on this iPhone."
            return false
        }
        if trimmedNtfyToken.isEmpty {
            KeychainToken.delete(account: "ntfy")
        } else if !KeychainToken.save(trimmedNtfyToken, account: "ntfy") {
            driveStatus = "Could not securely save the ntfy token on this iPhone."
            return false
        }

        endpoint = trimmedURL
        self.token = trimmedToken
        self.ntfyServerURL = trimmedNtfyServer
        self.ntfyTopic = trimmedNtfyTopic
        self.ntfyToken = trimmedNtfyToken
        self.departureBufferMinutes = departureBufferMinutes
        UserDefaults.standard.set(endpoint, forKey: "locationServerURL")
        UserDefaults.standard.set(ntfyServerURL, forKey: "ntfyServerURL")
        UserDefaults.standard.set(ntfyTopic, forKey: "ntfyTopic")
        UserDefaults.standard.set(
            departureBufferMinutes,
            forKey: "departureBufferMinutes"
        )
        UserDefaults.standard.set(true, forKey: "locationTrackingEnabled")
        isEnabled = true
        updateAuthorization()
        return true
    }

    func startFromSavedConfiguration() -> String {
        let previousStatus = status
        let started = start(
            serverURL: endpoint,
            token: token,
            ntfyServerURL: ntfyServerURL,
            ntfyTopic: ntfyTopic,
            ntfyToken: ntfyToken,
            departureBufferMinutes: departureBufferMinutes
        )
        if started || status != previousStatus {
            return status
        }
        return driveStatus
    }

    func stop() {
        manager.stopUpdatingLocation()
        UserDefaults.standard.set(false, forKey: "locationTrackingEnabled")
        isEnabled = false
        status = "Tracking is off."
        driveStatus = "Drive tracking is off."
    }

    func setSpeakAlerts(_ enabled: Bool) {
        speakAlerts = enabled
        UserDefaults.standard.set(enabled, forKey: "speakAlerts")
    }

    func setSpeakReplies(_ enabled: Bool) {
        speakReplies = enabled
        UserDefaults.standard.set(enabled, forKey: "speakReplies")
    }

    func speakAssistantReply(_ text: String) {
        guard speakReplies, UIApplication.shared.applicationState == .active else {
            return
        }
        speechSynthesizer.speak(AVSpeechUtterance(string: text))
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard isEnabled else { return }
        switch manager.authorizationStatus {
        case .authorizedAlways:
            manager.startUpdatingLocation()
            status = "Tracking is enabled. iOS may delay background updates."
            requestCalendarAccess()
        case .authorizedWhenInUse:
            status = "Change Location Access to Always in iPhone Settings."
        case .notDetermined:
            manager.requestAlwaysAuthorization()
            status = "Allow JARVIS to access location Always."
        case .denied, .restricted:
            status = "Location access is disabled. Change it in iPhone Settings."
        @unknown default:
            status = "Unable to determine location permission."
        }
    }

    func locationManager(
        _ manager: CLLocationManager,
        didUpdateLocations locations: [CLLocation]
    ) {
        guard isEnabled,
              !locationCheckInProgress,
              let location = locations.last,
              Date().timeIntervalSince(lastUpload) >= 300 else {
            return
        }
        locationCheckInProgress = true
        let latitude = location.coordinate.latitude
        let longitude = location.coordinate.longitude
        let accuracy = location.horizontalAccuracy
        let capturedAt = ISO8601DateFormatter().string(from: location.timestamp)
        Task {
            defer { locationCheckInProgress = false }
            await upload(
                latitude: latitude,
                longitude: longitude,
                accuracy: accuracy,
                capturedAt: capturedAt
            )
            await checkNextAppointment(from: location)
        }
    }

    func locationManager(
        _ manager: CLLocationManager,
        didFailWithError error: Error
    ) {
        status = "Could not get a location fix. Check location access and signal."
    }

    private func updateAuthorization() {
        switch manager.authorizationStatus {
        case .notDetermined:
            manager.requestAlwaysAuthorization()
        case .authorizedAlways:
            manager.startUpdatingLocation()
            status = "Tracking is enabled. iOS may delay background updates."
            requestCalendarAccess()
        case .authorizedWhenInUse:
            manager.requestAlwaysAuthorization()
            status = "Allow Always location access in the permission prompt."
        case .denied, .restricted:
            status = "Enable Always location access in iPhone Settings."
        @unknown default:
            status = "Unable to determine location permission."
        }
    }

    private func upload(
        latitude: Double,
        longitude: Double,
        accuracy: Double,
        capturedAt: String
    ) async {
        guard !endpoint.isEmpty, !token.isEmpty else {
            status = "Set the JARVIS server address and private token."
            return
        }
        guard let url = URL(string: endpoint)?.appending(path: "api/location") else {
            status = "The JARVIS server address is invalid."
            return
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: [
            "latitude": latitude,
            "longitude": longitude,
            "accuracy_meters": max(0, accuracy),
            "captured_at": capturedAt
        ])

        do {
            let (data, response) = try await URLSession.shared.data(for: request)
            guard let httpResponse = response as? HTTPURLResponse,
                  (200..<300).contains(httpResponse.statusCode) else {
                status = "JARVIS rejected the location update. Check server settings."
                return
            }
            let result = try JSONDecoder().decode(
                LocationUploadResponse.self,
                from: data
            )
            guard result.stored else {
                status = "JARVIS has a newer location. Check the iPhone's date and time."
                return
            }
            lastUpload = Date()
            UserDefaults.standard.set(lastUpload, forKey: "lastLocationUpload")
            status = "Location updated at \(Date.now.formatted(date: .omitted, time: .shortened))."
        } catch {
            status = "Could not reach JARVIS. The next location update will retry."
        }
    }

    private func requestCalendarAccess() {
        Task {
            let authorization = EKEventStore.authorizationStatus(for: .event)
            if authorization == .fullAccess {
                driveStatus = "Calendar access is enabled."
                return
            }
            guard authorization == .notDetermined else {
                driveStatus = "Allow full Calendar access in iPhone Settings for drive alerts."
                return
            }
            do {
                let granted = try await eventStore.requestFullAccessToEvents()
                driveStatus = granted
                    ? "Calendar access is enabled."
                    : "Allow full Calendar access in iPhone Settings for drive alerts."
            } catch {
                driveStatus = "Could not request Calendar access."
            }
        }
    }

    private func checkNextAppointment(from location: CLLocation) async {
        guard !ntfyTopic.isEmpty else {
            driveStatus = "Set an ntfy topic to enable drive alerts."
            return
        }
        guard EKEventStore.authorizationStatus(for: .event) == .fullAccess else {
            driveStatus = "Allow full Calendar access to calculate drive time."
            return
        }

        let now = Date()
        let predicate = eventStore.predicateForEvents(
            withStart: now,
            end: now.addingTimeInterval(48 * 60 * 60),
            calendars: nil
        )
        guard let event = eventStore.events(matching: predicate)
            .filter({
                !$0.isAllDay &&
                $0.endDate > now &&
                !($0.location ?? "").trimmingCharacters(
                    in: .whitespacesAndNewlines
                ).isEmpty
            })
            .min(by: { $0.startDate < $1.startDate }),
              let destinationText = event.location else {
            driveStatus = "No upcoming calendar event with a location."
            return
        }

        do {
            guard let destination = try await findDestination(
                destinationText,
                near: location
            ) else {
                driveStatus = "Could not find the event location in Maps."
                return
            }
            let request = MKDirections.Request()
            request.source = MKMapItem(
                placemark: MKPlacemark(coordinate: location.coordinate)
            )
            request.destination = destination
            request.transportType = .automobile
            request.departureDate = now
            let response = try await MKDirections(request: request).calculate()
            guard let route = response.routes.min(
                by: { $0.expectedTravelTime < $1.expectedTravelTime }
            ) else {
                driveStatus = "Maps found no driving route to the next event."
                return
            }

            let departureTime = event.startDate.addingTimeInterval(
                -(route.expectedTravelTime + Double(departureBufferMinutes * 60))
            )
            let driveMinutes = Int(ceil(route.expectedTravelTime / 60))
            let updatedAt = Date.now.formatted(date: .omitted, time: .shortened)
            if event.startDate <= now {
                driveStatus = "Updated \(updatedAt): \(event.title), \(driveMinutes) min to current event."
                return
            }
            driveStatus = "Updated \(updatedAt): \(event.title), \(driveMinutes) min drive. Leave by \(departureTime.formatted(date: .omitted, time: .shortened))."

            guard isEnabled, Date() >= departureTime else { return }
            let eventKey =
                "\(event.eventIdentifier ?? event.title)|\(event.startDate.timeIntervalSince1970)"
            guard !alertedDepartures.contains(eventKey) else { return }
            try await sendDepartureAlert(
                title: event.title,
                destination: destinationText,
                mapItem: destination,
                driveMinutes: driveMinutes,
                departureTime: departureTime,
                eventStart: event.startDate
            )
            alertedDepartures.insert(eventKey)
            UserDefaults.standard.set(
                Array(alertedDepartures),
                forKey: "alertedDepartures"
            )
            driveStatus = "Departure alert sent for \(event.title)."
            speakDepartureAlert(
                title: event.title,
                driveMinutes: driveMinutes,
                departureTime: departureTime
            )
        } catch {
            driveStatus = "Could not calculate the next drive time. Will retry."
        }
    }

    private func speakDepartureAlert(
        title: String,
        driveMinutes: Int,
        departureTime: Date
    ) {
        guard speakAlerts,
              UIApplication.shared.applicationState == .active else {
            return
        }
        let utterance = AVSpeechUtterance(
            string: "It's time to leave for \(title). The drive is about \(driveMinutes) minutes. Leave by \(departureTime.formatted(date: .omitted, time: .shortened))."
        )
        utterance.voice = AVSpeechSynthesisVoice(language: Locale.current.identifier)
        speechSynthesizer.speak(utterance)
    }

    private func findDestination(
        _ query: String,
        near location: CLLocation
    ) async throws -> MKMapItem? {
        let request = MKLocalSearch.Request()
        request.naturalLanguageQuery = query
        request.region = MKCoordinateRegion(
            center: location.coordinate,
            latitudinalMeters: 100_000,
            longitudinalMeters: 100_000
        )
        let response = try await MKLocalSearch(request: request).start()
        return response.mapItems.first
    }

    private func sendDepartureAlert(
        title: String,
        destination: String,
        mapItem: MKMapItem,
        driveMinutes: Int,
        departureTime: Date,
        eventStart: Date
    ) async throws {
        guard var components = URLComponents(string: ntfyServerURL) else {
            throw URLError(.badURL)
        }
        components.path = components.path.trimmingCharacters(
            in: CharacterSet(charactersIn: "/")
        ) + "/" + ntfyTopic
        guard let url = components.url else { throw URLError(.badURL) }

        let coordinate = mapItem.placemark.coordinate
        var waze = URLComponents()
        waze.scheme = "https"
        waze.host = "waze.com"
        waze.path = "/ul"
        waze.queryItems = [
            URLQueryItem(
                name: "ll",
                value: "\(coordinate.latitude),\(coordinate.longitude)"
            ),
            URLQueryItem(name: "navigate", value: "yes")
        ]
        guard let wazeURL = waze.url else { throw URLError(.badURL) }

        let formatter = DateFormatter()
        formatter.timeStyle = .short
        formatter.dateStyle = .none
        let body = """
        Leave now for \(title). Estimated drive: \(driveMinutes) minutes. \
        Appointment: \(formatter.string(from: eventStart)). \
        Destination: \(destination). \
        Calculated departure time was \(formatter.string(from: departureTime)).
        """
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        request.setValue("JARVIS Drive Alert", forHTTPHeaderField: "Title")
        request.setValue("default", forHTTPHeaderField: "Priority")
        request.setValue("car", forHTTPHeaderField: "Tags")
        request.setValue(wazeURL.absoluteString, forHTTPHeaderField: "Click")
        request.setValue("text/plain; charset=utf-8", forHTTPHeaderField: "Content-Type")
        if !ntfyToken.isEmpty {
            request.setValue(
                "Bearer \(ntfyToken)",
                forHTTPHeaderField: "Authorization"
            )
        }
        request.httpBody = body.data(using: .utf8)

        let (_, response) = try await URLSession.shared.data(for: request)
        guard let httpResponse = response as? HTTPURLResponse,
              (200..<300).contains(httpResponse.statusCode) else {
            throw URLError(.badServerResponse)
        }
    }
}

struct TrackerView: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var tracker = LocationTracker.shared
    @StateObject private var speech = SpeechRecognitionController()
    @State private var serverURL = UserDefaults.standard.string(
        forKey: "locationServerURL"
    ) ?? ""
    @State private var token = KeychainToken.load()
    @State private var ntfyServerURL = UserDefaults.standard.string(
        forKey: "ntfyServerURL"
    ) ?? "https://ntfy.sh"
    @State private var ntfyTopic = UserDefaults.standard.string(
        forKey: "ntfyTopic"
    ) ?? ""
    @State private var ntfyToken = KeychainToken.load(account: "ntfy")
    @State private var departureBufferMinutes = UserDefaults.standard.object(
        forKey: "departureBufferMinutes"
    ) == nil ? 10 : UserDefaults.standard.integer(forKey: "departureBufferMinutes")
    @State private var chatMessages: [ConversationMessage] = []
    @State private var chatInput = ""
    @State private var chatStatus = ""
    @State private var isSendingChat = false

    var body: some View {
        NavigationStack {
            Form {
                Section("JARVIS server") {
                    TextField("https://your-server.example", text: $serverURL)
                        .textInputAutocapitalization(.never)
                        .keyboardType(.URL)
                        .autocorrectionDisabled()
                    SecureField("Private location token", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("ntfy server URL", text: $ntfyServerURL)
                        .textInputAutocapitalization(.never)
                        .keyboardType(.URL)
                        .autocorrectionDisabled()
                    TextField("ntfy topic", text: $ntfyTopic)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("ntfy token (optional)", text: $ntfyToken)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Stepper(
                        "Arrival buffer: \(departureBufferMinutes) minutes",
                        value: $departureBufferMinutes,
                        in: 0...60
                    )
                }

                Section("Tracking") {
                    Text(tracker.status)
                    Text(tracker.driveStatus)
                    Toggle(
                        "Speak departure alerts when JARVIS is open",
                        isOn: Binding(
                            get: { tracker.speakAlerts },
                            set: { tracker.setSpeakAlerts($0) }
                        )
                    )
                    if tracker.isEnabled {
                        Button("Stop tracking", role: .destructive) {
                            tracker.stop()
                        }
                    } else {
                        Button("Start tracking") {
                            tracker.start(
                                serverURL: serverURL,
                                token: token,
                                ntfyServerURL: ntfyServerURL,
                                ntfyTopic: ntfyTopic,
                                ntfyToken: ntfyToken,
                                departureBufferMinutes: departureBufferMinutes
                            )
                        }
                    }
                    Text("Updates are best-effort about every 5 minutes while enabled. iOS controls background timing and this may use extra battery.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }

                Section("Voice assistant") {
                    Toggle(
                        "Speak Gemini replies",
                        isOn: Binding(
                            get: { tracker.speakReplies },
                            set: { tracker.setSpeakReplies($0) }
                        )
                    )

                    if !chatMessages.isEmpty {
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 10) {
                                ForEach(chatMessages) { message in
                                    HStack {
                                        if message.role == .model {
                                            Text(message.text)
                                                .padding(10)
                                                .background(Color.gray.opacity(0.15))
                                                .clipShape(RoundedRectangle(cornerRadius: 12))
                                            Spacer(minLength: 32)
                                        } else {
                                            Spacer(minLength: 32)
                                            Text(message.text)
                                                .padding(10)
                                                .background(Color.blue.opacity(0.15))
                                                .clipShape(RoundedRectangle(cornerRadius: 12))
                                        }
                                    }
                                }
                            }
                        }
                        .frame(maxHeight: 220)
                    }

                    HStack(alignment: .bottom) {
                        TextField("Ask JARVIS", text: $chatInput, axis: .vertical)
                            .lineLimit(1...4)
                        Button("Send") {
                            sendChatMessage(chatInput)
                        }
                        .disabled(isSendingChat || chatInput.trimmingCharacters(
                            in: .whitespacesAndNewlines
                        ).isEmpty)
                    }

                    Button(
                        speech.isFinishing
                            ? "Transcribing…"
                            : speech.isListening
                                ? "Finish speaking"
                                : "Speak to JARVIS"
                    ) {
                        if speech.isListening {
                            speech.finish()
                        } else {
                            speech.start(onFinal: handleVoiceInput)
                        }
                    }
                    .disabled(isSendingChat || speech.isFinishing)

                    Text(chatStatus.isEmpty ? speech.status : chatStatus)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    Text("Say “start tracking” or “stop tracking,” or ask a question. Voice commands work while this app is open.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("JARVIS Location")
            .onChange(of: scenePhase) { _, phase in
                if phase != .active, speech.isListening || speech.isFinishing {
                    speech.stop()
                }
            }
        }
    }

    private func handleVoiceInput(_ text: String) {
        let command = text.lowercased()
            .components(separatedBy: CharacterSet.letters.inverted)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        switch command {
        case "start tracking", "turn tracking on", "turn on tracking",
             "start jarvis tracking", "jarvis start tracking":
            tracker.start(
                serverURL: serverURL,
                token: token,
                ntfyServerURL: ntfyServerURL,
                ntfyTopic: ntfyTopic,
                ntfyToken: ntfyToken,
                departureBufferMinutes: departureBufferMinutes
            )
            chatStatus = tracker.status
            tracker.speakAssistantReply(chatStatus)
        case "stop tracking", "turn tracking off", "turn off tracking",
             "stop jarvis tracking", "jarvis stop tracking":
            tracker.stop()
            chatStatus = tracker.status
            tracker.speakAssistantReply(chatStatus)
        default:
            sendChatMessage(text)
        }
    }

    private func sendChatMessage(_ rawText: String) {
        let text = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !isSendingChat else { return }
        guard text.count <= 2000 else {
            chatStatus = "Keep each message under 2,000 characters."
            return
        }
        chatInput = ""
        chatStatus = "JARVIS is thinking…"
        isSendingChat = true

        var history = chatMessages.suffix(14).map {
            ["role": $0.role.rawValue, "text": $0.text]
        }
        if history.first?["role"] == ConversationMessage.Role.model.rawValue {
            history.removeFirst()
        }
        if history.last?["role"] == ConversationMessage.Role.user.rawValue {
            history.removeLast()
        }
        var boundedHistory: [[String: String]] = []
        var remainingCharacters = 5000
        for var message in history.reversed() {
            guard let priorText = message["text"] else { continue }
            let boundedText = String(
                priorText.prefix(min(priorText.count, min(2000, remainingCharacters)))
            )
            guard !boundedText.isEmpty else { break }
            message["text"] = boundedText
            boundedHistory.insert(message, at: 0)
            remainingCharacters -= boundedText.count
            if remainingCharacters == 0 { break }
        }
        if boundedHistory.first?["role"] == ConversationMessage.Role.model.rawValue {
            boundedHistory.removeFirst()
        }
        history = boundedHistory
        history.append(["role": ConversationMessage.Role.user.rawValue, "text": text])
        chatMessages.append(ConversationMessage(role: .user, text: text))

        Task {
            defer { isSendingChat = false }
            do {
                let reply = try await requestGeminiReply(messages: history)
                chatMessages.append(ConversationMessage(role: .model, text: reply))
                chatStatus = ""
                tracker.speakAssistantReply(reply)
            } catch {
                chatStatus = error.localizedDescription
            }
        }
    }

    private func requestGeminiReply(
        messages: [[String: String]]
    ) async throws -> String {
        let trimmedURL = serverURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let baseURL = URL(string: trimmedURL),
              baseURL.scheme?.lowercased() == "https",
              baseURL.host != nil,
              let url = URL(string: trimmedURL)?.appending(path: "api/chat") else {
            throw VoiceAssistantError.invalidServer
        }
        guard token.trimmingCharacters(in: .whitespacesAndNewlines).count >= 32 else {
            throw VoiceAssistantError.invalidToken
        }

        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 35
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(
            withJSONObject: ["messages": messages]
        )
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let httpResponse = response as? HTTPURLResponse else {
            throw VoiceAssistantError.invalidResponse
        }
        let result = try? JSONDecoder().decode(GeminiChatResponse.self, from: data)
        guard (200..<300).contains(httpResponse.statusCode) else {
            throw VoiceAssistantError.server(
                result?.error ?? "Gemini request failed (HTTP \(httpResponse.statusCode))."
            )
        }
        guard let text = result?.text?.trimmingCharacters(
            in: .whitespacesAndNewlines
        ), !text.isEmpty else {
            throw VoiceAssistantError.invalidResponse
        }
        return text
    }
}

private struct ConversationMessage: Identifiable {
    enum Role: String {
        case user
        case model
    }

    let id = UUID()
    let role: Role
    let text: String
}

private struct GeminiChatResponse: Decodable {
    let text: String?
    let error: String?
}

private enum VoiceAssistantError: LocalizedError {
    case invalidServer
    case invalidToken
    case invalidResponse
    case server(String)

    var errorDescription: String? {
        switch self {
        case .invalidServer:
            return "Set a valid HTTPS JARVIS server address first."
        case .invalidToken:
            return "Enter the private JARVIS server token first."
        case .invalidResponse:
            return "JARVIS received an invalid response from its server."
        case .server(let message):
            return message
        }
    }
}

private enum KeychainToken {
    private static let service = "com.jarvis.location-tracker"

    static func load(account: String = "location-webhook") -> String {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data,
              let token = String(data: data, encoding: .utf8) else {
            return ""
        }
        return token
    }

    static func save(
        _ token: String,
        account: String = "location-webhook"
    ) -> Bool {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
        var item = query
        item[kSecValueData as String] = Data(token.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    static func delete(account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
    }
}
