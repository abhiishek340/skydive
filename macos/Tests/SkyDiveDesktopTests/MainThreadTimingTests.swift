import Testing

/// Suites that time work on the main thread, or hold it on purpose. They run
/// one after another, so one never slows the other; every other suite still
/// runs alongside them. Stop holds the main thread up to 20 ms (B-M1), which
/// once made the 150 ms flight check fail on CI.
@Suite(.serialized) enum MainThreadTimingTests {}
