import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// Settings > Voice: the microphone and language, who turns speech into
/// text, hands-free, and spoken replies.
struct VoiceSettings: View {
    @ObservedObject var state: AppState
    @StateObject private var models: SpeechModels
    @ViewState private var microphones: [AudioInputDevice] = []
    @Environment(\.uiSnapshot) private var snapshot

    init(state: AppState, speechPreview: SpeechInstall? = nil) {
        _state = ObservedObject(wrappedValue: state)
        _models = StateObject(wrappedValue: SpeechModels(preview: speechPreview))
    }

    var body: some View {
        Form {
            Section {
                Picker("Microphone", selection: Binding(get: { state.companion.microphoneUID ?? "" },
                                                        set: { state.companion.microphoneUID = $0.isEmpty ? nil : $0 })) {
                    Text("System Default").tag("")
                    ForEach(microphones) { Text($0.name).tag($0.uid) }
                    if let uid = state.companion.microphoneUID, MicrophoneChoice.resolve(uid: uid, in: microphones) == nil {
                        Text("Unplugged (System Default)").tag(uid)
                    }
                }
                Picker("Language", selection: Binding(get: { state.voiceLanguage }, set: { code in
                    state.voiceLanguage = code
                    state.brainSettingsChanged()
                })) {
                    ForEach(BrainLaunch.Voice.languages, id: \.code) { Text($0.name).tag($0.code) }
                }
                .help("The language you speak, for speech to text and for reading your request.")
                SpeechModelPicker(state: state, models: models)
            } header: {
                Text("Listening")
            } footer: {
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    footerLine(state.voiceKeptLocal ? "Your voice stays on this Mac." : "Your voice goes to the cloud.")
                    if !models.available || models.needsRuntime {
                        footerLine("On-device speech needs the SkyDive app build.")
                            .help(models.needsRuntime
                                  ? "This brain has no on-device speech. SkyDive.dmg includes it; from source (Python 3.12 or 3.13), run make app in the SkyDive folder."
                                  : "Needs Python 3.12 or 3.13: install Python 3.13, delete the .venv folder in the SkyDive folder, then run make app.")
                    }
                }
            }
            Section {
                Toggle("Only after “SkyDive”", isOn: $state.handsFreeWakeWord)
                    .help("Hands-free starts from the menu bar and is off whenever SkyDive starts. With this on, a request must start with “SkyDive”. It also turns off when the screen locks and on Esc.")
            } header: {
                Text("Hands-Free")
            } footer: {
                footerLine("Turns off after 10 minutes of quiet.")
            }
            Section {
                Toggle("Read answers aloud", isOn: $state.voiceOn)
                if state.voiceOn {
                    LabeledContent("Voice") {
                        HStack(spacing: Theme.Space.xs) {
                            Picker("Voice", selection: voice) {
                                Section("On This Mac") {
                                    Text("Default").tag(Self.tag(.system, ""))
                                    ForEach(snapshot ? [] : SystemSpeech.voices, id: \.id) { v in
                                        Text(v.name).tag(Self.tag(.system, v.id))
                                    }
                                }
                                Section("OpenAI") {
                                    ForEach(SpeechSettings.cloudVoices, id: \.self) { Text($0.capitalized).tag(Self.tag(.openai, $0)) }
                                }
                            }
                            .labelsHidden()
                            .fixedSize()
                            IconButton("speaker.wave.2", help: "Play sample") { state.playTestReply() }
                        }
                        .frame(height: SettingsView.rowControl)  // as tall as the form's own picker rows
                    }
                    LabeledContent("Rate") {
                        Slider(value: $state.voiceRate, in: 0...1)
                            .frame(width: 180)
                            .accessibilityLabel("Speech rate")
                            .help("Slower to the left, faster to the right.")
                    }
                }
            } header: {
                Text("Spoken Replies")
            } footer: {
                if state.voiceOn { footerLine(engineLine) }
            }
        }
        .onAppear {
            microphones = state.microphones.inputDevices()
            if !snapshot { models.refresh() }
        }
    }

    /// The engine and voice as one picker value: "system|<id>" or "openai|<name>".
    static func tag(_ engine: SpeechSettings.Engine, _ name: String) -> String { "\(engine.rawValue)|\(name)" }

    var voice: Binding<String> {
        Binding(get: {
            state.voiceEngine == .openai && !SpeechSettings.cloudVoices.contains(state.voiceName)
                ? Self.tag(.openai, SpeechSettings.cloudVoices[0])  // what the cloud voice plays with no choice
                : Self.tag(state.voiceEngine, state.voiceName)
        }, set: { value in
            let parts = value.split(separator: "|", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
            guard parts.count == 2, let engine = SpeechSettings.Engine(rawValue: parts[0]) else { return }
            state.voiceName = parts[1]
            state.voiceEngine = engine
        })
    }

    /// Where spoken answers are made: one line (the OpenAI line is a disclosure).
    var engineLine: String {
        guard state.voiceEngine == .openai else { return "Spoken on this Mac." }
        return state.keyIsSaved("OPENAI_API_KEY") ? "Answer text goes to OpenAI." : "Needs an OpenAI key. Using this Mac until then."
    }
}
