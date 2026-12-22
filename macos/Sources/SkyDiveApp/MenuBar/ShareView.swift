import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// The consent asked before any frame is sent: what SkyDive sends, and to
/// whom (`Disclosure.firstRun`, word for word), with a way to share one app
/// instead. Continue accepts it for everyone named; nothing connects before.
struct ShareConsent: View {
    @ObservedObject var state: AppState
    var accepted: () -> Void
    @ViewState var apps: [String] = []
    @Environment(\.uiSnapshot) var snapshot

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            Text(state.disclosureText)
                .font(T.body).foregroundStyle(P.text)
                .lineSpacing(2)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            if let new = state.disclosureNewLine {
                Label(new, systemImage: "exclamationmark.circle.fill")
                    .font(T.secondary.weight(.semibold)).foregroundStyle(P.text)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if state.captureMode == .app {
                Picker("App", selection: $state.privateApp) {
                    Text("Choose…").tag("")
                    ForEach(apps, id: \.self) { Text($0).tag($0) }
                }
                .fixedSize()
                .accessibilityLabel("App to share")
                Text(state.sendingText + ".").font(T.secondary).foregroundStyle(P.secondaryText)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text(OnboardingView.oneAppHint).font(T.secondary).foregroundStyle(P.secondaryText)
            }
            HStack(spacing: Theme.Space.m) {
                Button(state.captureMode == .screen ? "Use One App Instead" : "Share Whole Screen") {
                    state.captureMode = state.captureMode == .screen ? .app : .screen
                }
                .buttonStyle(LinkButton(color: P.accentText))
                Spacer()
                Button("Continue") {
                    state.acceptDisclosure()
                    accepted()
                }
                .buttonStyle(.primaryAction)
                .controlSize(.large)
                .keyboardShortcut(.defaultAction)
                .disabled(state.captureMode == .app && state.sharedApp == nil)
                .accessibilityHint("Agrees to what is sent and to whom. Nothing is sent before this.")
            }
            .padding(.top, Theme.Space.xs)
        }
        .onAppear { apps = snapshot ? [state.privateApp].filter { !$0.isEmpty } : SettingsView.appChoices(state.privateApp) }
    }
}

/// Standalone window for installs that finished onboarding before the
/// disclosure existed, or skipped it, and when a new company would receive
/// data: shown before the next connection.
struct DisclosureView: View {
    @ObservedObject var state: AppState
    var done: () -> Void = {}

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            Text("Before SkyDive Shares Your Screen")
                .font(T.title).foregroundStyle(P.text)
                .accessibilityAddTraits(.isHeader)
            ShareConsent(state: state, accepted: done)
        }
        .padding(Theme.Space.xl)
        .frame(width: 480, alignment: .topLeading)
        .fixedSize(horizontal: false, vertical: true)
        .background(P.windowBackground)
    }
}
