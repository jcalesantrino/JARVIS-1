import AVFoundation
import Combine
import Foundation
import Speech

@MainActor
final class SpeechRecognitionController: ObservableObject {
    @Published private(set) var isListening = false
    @Published private(set) var isFinishing = false
    @Published private(set) var status = "Tap Speak to talk to JARVIS."

    private let audioEngine = AVAudioEngine()
    private let recognizer = SFSpeechRecognizer(locale: Locale.current)
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var completion: ((String) -> Void)?
    private var tapInstalled = false

    func start(onFinal: @escaping (String) -> Void) {
        guard !isListening, !isFinishing else { return }
        guard let recognizer, recognizer.isAvailable else {
            status = "Speech recognition is unavailable on this iPhone."
            return
        }
        guard recognizer.supportsOnDeviceRecognition else {
            status = "On-device speech recognition is unavailable for this language."
            return
        }
        completion = onFinal
        status = "Requesting speech access…"

        SFSpeechRecognizer.requestAuthorization { [weak self] authorization in
            Task { @MainActor [weak self] in
                guard let self else { return }
                guard authorization == .authorized else {
                    self.status = "Allow speech recognition in iPhone Settings."
                    return
                }
                AVAudioSession.sharedInstance().requestRecordPermission {
                    [weak self] allowed in
                    Task { @MainActor [weak self] in
                        guard let self else { return }
                        guard allowed else {
                            self.status = "Allow microphone access in iPhone Settings."
                            return
                        }
                        self.beginRecognition()
                    }
                }
            }
        }
    }

    func stop() {
        stopAudioEngine()
        recognitionRequest?.endAudio()
        recognitionTask?.cancel()
        recognitionRequest = nil
        recognitionTask = nil
        completion = nil
        isListening = false
        isFinishing = false
        try? AVAudioSession.sharedInstance().setActive(
            false,
            options: .notifyOthersOnDeactivation
        )
        status = "Listening stopped."
    }

    func finish() {
        guard isListening else { return }
        stopAudioEngine()
        recognitionRequest?.endAudio()
        isListening = false
        isFinishing = true
        status = "Finishing transcription…"
    }

    private func stopAudioEngine() {
        if audioEngine.isRunning {
            audioEngine.stop()
        }
        if tapInstalled {
            audioEngine.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
    }

    private func beginRecognition() {
        guard let recognizer, recognizer.isAvailable else {
            status = "Speech recognition is unavailable on this iPhone."
            return
        }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.requiresOnDeviceRecognition = true
        recognitionRequest = request

        let inputNode = audioEngine.inputNode
        let format = inputNode.outputFormat(forBus: 0)
        guard format.channelCount > 0 else {
            recognitionRequest = nil
            completion = nil
            status = "The microphone is unavailable."
            return
        }

        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true)
            inputNode.installTap(
                onBus: 0,
                bufferSize: 1024,
                format: format
            ) { buffer, _ in
                request.append(buffer)
            }
            tapInstalled = true
            audioEngine.prepare()
            try audioEngine.start()
        } catch {
            stop()
            status = "Could not start speech recognition."
            return
        }

        isListening = true
        status = "Listening… say a command or ask a question."
        recognitionTask = recognizer.recognitionTask(with: request) {
            [weak self] result, error in
            Task { @MainActor [weak self] in
                guard let self else { return }
                guard self.recognitionTask != nil else { return }
                if let result, result.isFinal {
                    let recognizedText = result.bestTranscription.formattedString
                    let onFinal = self.completion
                    self.stop()
                    if !recognizedText.isEmpty {
                        onFinal?(recognizedText)
                    }
                } else if error != nil {
                    self.stop()
                    self.status = "Speech recognition failed. Try again."
                } else if let result {
                    self.status = result.bestTranscription.formattedString
                }
            }
        }
    }
}
