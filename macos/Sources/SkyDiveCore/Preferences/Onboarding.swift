import Foundation

/// The first-run flow as a pure state machine, so its gates are tested.
///
/// Four pages: Agent, What gets shared, Allow access, Try it. The share page
/// comes right after the agent, because who receives data depends on it.
/// Voice has no page: speech goes to the cloud (`speechModel = ""`) and
/// spoken replies stay off, both changeable in Settings > Voice.
///
/// Two pages are gates that Skip never passes:
/// - `share`: the disclosure (what is sent, and to whom). Nothing moves past
///   it until the consent covers every company that would receive data.
/// - `permissions`: Accessibility, Screen Recording, Microphone. Continue works
///   without a grant, because macOS cannot be forced and each one can be
///   turned on later. When all three are already allowed it is passed over
///   (counted as shown): finished setup is never asked again.
/// The only thing that may send a frame (the dry run on your own screen on
/// the last page) comes after both, and needs the consent at that moment.
public enum OnboardingStep: Int, CaseIterable, Sendable, Comparable {
    case agent, share, permissions, practice

    public static func < (a: Self, b: Self) -> Bool { a.rawValue < b.rawValue }

    /// The short name of the page.
    public var name: String {
        switch self {
        case .agent: return "Agent"
        case .share: return "What gets shared"
        case .permissions: return "Access"
        case .practice: return "Try it"
        }
    }

    /// 1-based, for the page dots ("Step 2 of 4").
    public var number: Int { rawValue + 1 }

    /// Saved between launches (`OnboardingFlow.resume`). Stable words, not raw values.
    public var key: String {
        switch self {
        case .agent: return "agent"
        case .share: return "share"
        case .permissions: return "permissions"
        case .practice: return "practice"
        }
    }

    /// A saved key. "voice" is the page this version dropped: it resumes on
    /// the page that now follows the permissions.
    public init?(key: String) {
        if key == "voice" { self = .practice; return }
        guard let s = Self.allCases.first(where: { $0.key == key }) else { return nil }
        self = s
    }

    /// Skip never moves past a gate.
    public var isGate: Bool { self == .share || self == .permissions }
}

public struct OnboardingFlow: Equatable, Sendable {
    /// What the app knows right now. Read fresh on every move.
    public struct Facts: Equatable, Sendable {
        /// The accepted consent covers everyone who would receive data now
        /// (`AppState.disclosureAccepted`).
        public var consentCovered: Bool
        /// Accessibility, Screen Recording and Microphone are all allowed now.
        public var permissionsGranted: Bool
        public init(consentCovered: Bool, permissionsGranted: Bool = false) {
            self.consentCovered = consentCovered
            self.permissionsGranted = permissionsGranted
        }
    }

    public private(set) var step: OnboardingStep
    /// Pages shown at least once (or passed over because they were already done).
    public private(set) var seen: Set<OnboardingStep>
    public private(set) var finished = false

    public init(step: OnboardingStep = .agent) {
        self.step = step
        seen = [step]
    }

    /// How many page dots there are.
    public static let pageCount = OnboardingStep.allCases.count

    /// "Step 2 of 4".
    public var position: String { "Step \(step.number) of \(Self.pageCount)" }

    public var canGoBack: Bool { step != .agent && !finished }

    /// Skip is offered only on the agent page (it lands on the disclosure).
    /// Never on a gate, and not on the last page, whose button already finishes.
    public var canSkip: Bool { step == .agent && !finished }

    /// May the user leave this page forward?
    public func canContinue(_ f: Facts) -> Bool {
        guard !finished else { return false }
        switch step {
        case .share: return f.consentCovered
        case .practice: return canFinish(f)
        default: return true
        }
    }

    /// May anything be sent (a frame, audio, a request to the model)? Only
    /// after the share page was shown and with the consent covering everyone.
    public func maySend(_ f: Facts) -> Bool {
        f.consentCovered && seen.contains(.share) && step > .share
    }

    /// Done needs the consent and the permissions page shown (or passed over
    /// because everything was already allowed).
    public func canFinish(_ f: Facts) -> Bool {
        f.consentCovered && seen.contains(.share) && seen.contains(.permissions)
    }

    /// Can a page be entered from here with these facts? Everything after the
    /// share page needs the consent.
    public func canEnter(_ s: OnboardingStep, _ f: Facts) -> Bool {
        s <= .share || (f.consentCovered && seen.contains(.share))
    }

    private mutating func go(_ s: OnboardingStep) {
        step = s
        seen.insert(s)
    }

    /// Continue. On the last page it finishes. Returns false when refused.
    /// Leaving the disclosure with every permission already allowed goes
    /// straight to Try it: the permissions page has nothing left to do.
    @discardableResult
    public mutating func next(_ f: Facts) -> Bool {
        guard canContinue(f) else { return false }
        guard var n = OnboardingStep(rawValue: step.rawValue + 1) else {
            finished = true
            return true
        }
        guard canEnter(n, f) else { return false }
        if n == .permissions && f.permissionsGranted {
            seen.insert(.permissions)
            n = .practice
        }
        go(n)
        return true
    }

    @discardableResult
    public mutating func back() -> Bool {
        guard canGoBack, let p = OnboardingStep(rawValue: step.rawValue - 1) else { return false }
        go(p)
        return true
    }

    /// Where Skip goes: the next gate, else the last page. Never past a gate.
    public func skipTarget(_ f: Facts) -> OnboardingStep? {
        guard canSkip else { return nil }
        return OnboardingStep.allCases.first { $0 > step && $0.isGate } ?? .practice
    }

    @discardableResult
    public mutating func skip(_ f: Facts) -> Bool {
        guard let target = skipTarget(f), canEnter(target, f) else { return false }
        go(target)
        return true
    }

    /// A flow that reached `step` through every page before it, with the
    /// consent given (screenshots and previews).
    public static func walked(to step: OnboardingStep) -> OnboardingFlow {
        var f = OnboardingFlow()
        while f.step < step, f.next(Facts(consentCovered: true)) {}
        return f
    }

    /// Where a first run left off (`saved` is `OnboardingStep.key`), reached
    /// through the same moves and gates as by hand: without the consent it
    /// stops at the disclosure, and allowed permissions are passed over. A
    /// relaunch after macOS asked to quit and reopen (Screen Recording) lands
    /// back on the page the user was on, with nothing finished asked again.
    public static func resume(saved: String?, _ f: Facts) -> OnboardingFlow {
        var flow = OnboardingFlow()
        guard let target = saved.flatMap(OnboardingStep.init(key:)) else { return flow }
        while flow.step < target, flow.next(f) {}
        return flow
    }
}

/// The permissions page: allowed ones fold into one line, the first missing
/// one is open with its button, the rest wait below it.
public enum PermissionFocus: Equatable, Sendable {
    case done, current, waiting

    /// One row per permission, in page order (Accessibility, Screen Recording, Microphone).
    public static func rows(_ granted: [Bool]) -> [PermissionFocus] {
        let first = granted.firstIndex(of: false)
        return granted.indices.map { i in granted[i] ? .done : (i == first ? .current : .waiting) }
    }
}
