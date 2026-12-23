import SkyDiveCore

/// After a dry run that planned actions, the one step that makes the same
/// request act: run it again in Background, or, with the Demo model (which
/// only ever plans), pick a real model. Shown under the ask field.
struct DryRunOffer: Equatable {
    enum Action: Equatable {
        /// Switch the mode to Background and ask the same request again.
        case background
        /// The Demo model runs in Dry Run whatever the mode: Settings > Agent.
        case chooseModel
    }

    /// The task it is about (its record id) and the request to ask again.
    let task: String
    let request: String
    let action: Action

    var text: String {
        action == .chooseModel ? "The Demo model only plans: nothing was done." : "Dry Run: nothing was done."
    }

    var button: String { action == .chooseModel ? "Choose Model…" : "Run in Background" }

    /// `latest`: the newest task record. Offered only when it is this
    /// session's, the user asked for it, it ran in Dry Run, ended done, and
    /// planned at least one line that acts (not only answers, points or
    /// waits), and SkyDive is still in Dry Run outside the first-run dry run.
    static func make(latest: TaskRecord?, session: String?, effective: InputMode, firstRun: Bool,
                     scripted: Bool) -> DryRunOffer? {
        guard let t = latest, effective == .dryRun, !firstRun,
              t.state == "done", t.origin == "user", t.mode == InputMode.dryRun.rawValue,
              t.ending?.status == "done",
              t.run?.hasPrefix(TaskBook.run(session: session, task: "")) ?? false,
              t.steps.contains(where: acts)
        else { return nil }
        let request = t.title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !request.isEmpty else { return nil }
        return DryRunOffer(task: t.id, request: request, action: scripted ? .chooseModel : .background)
    }

    /// A planned line that would act on an app (click, type, open…).
    static func acts(_ s: Step) -> Bool {
        guard s.ok, let c = CommandParser.parse(s.line)?.command else { return false }
        return !c.isGuideSafe
    }

    /// The ask field's placeholder, in the user's language: in Dry Run it
    /// says nothing will be done (the mode keeps the name the mode menu shows).
    static func placeholder(effective: InputMode, language: String = Strings.current) -> String {
        Strings.text(effective == .dryRun ? "Ask SkyDive (Dry Run)…" : "Ask SkyDive…", language: language)
    }
}

extension AppState {
    /// The dry-run offer for the popover, nil when there is none.
    var dryRunOffer: DryRunOffer? {
        DryRunOffer.make(latest: tasks.first, session: brainSession, effective: effectiveMode, firstRun: forcedMode != nil,
                         scripted: BrainLaunch.provider(named: provider).scripted)
    }

    /// Takes the offer: Background and the same request again (the mode
    /// change reconnects, and the request waits for the new session), or
    /// Settings > Agent to pick a real model.
    func take(_ offer: DryRunOffer) {
        switch offer.action {
        case .background:
            mode = .background
            ask(offer.request)
        case .chooseModel:
            openSettings(tab: .agent)
        }
    }
}
