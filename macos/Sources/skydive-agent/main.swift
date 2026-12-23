import AppKit
import SkyDiveDesktop
import SkyDiveCore

// skydive-client: headless SkyDive client. Same stack as the app, no menu-bar UI.
//
//   skydive-agent connect [--brain URL] [--mode background|dry-run|drive|guide] [--target-app NAME] [--capture screen|app]
//               [--confirmations on|off] [--fps 4] [--text "task"] [--requests FILE] [--queue-restore] [--overlay] [--drive-consent] [--once SECONDS]
//               [--tts system|openai|off]
//               [--live [--live-provider gemini-live:gemini-4-live] [--speak]]
//   skydive-agent act [--mode ...] [--target-app NAME] LINE...      run lines locally (no brain)
//   skydive-agent ax --app NAME [--depth N]                         print the AX tree
//   skydive-agent locate --app NAME --id IDENT [--in-app-frame] [--rect]   element center (or x y w h) in frame pixels
//   skydive-agent read --app NAME --id IDENT                        element value or title
//   skydive-agent elements --app NAME [--mode ...] [LINE...]        the element table; run `press #N` lines on it
//   skydive-agent overlay-demo [--seconds N] [--state all|...]      show the overlay states
//   skydive-agent draw-shots --fixture PNG [--fixture-dark PNG] --out DIR   render every drawing offscreen
//   skydive-agent doctor                                            permissions and displays
//   skydive-agent update check|install|brain|rollback --app APP [--profile DIR] [--python PY]   built-in updates, no UI

typealias Args = AgentArgs

extension AgentArgs {
    func mode(default d: InputMode = .dryRun) -> InputMode {
        guard let m = options["mode"] else { return d }
        guard let mode = InputMode(rawValue: m) else { fail("unknown mode '\(m)' (dry-run|background|drive|guide)") }
        return mode
    }
}

let usage = """
usage: skydive-agent <command> [options]
  connect       stream to a brain and execute its commands
  act           run command lines locally, no brain
  ax            print an app's accessibility tree
  locate        print an element's center in frame pixels
  read          print an element's value
  elements      print the element table the client sends; act on it by id
  overlay-demo  show the overlay states (companion, bubble, pill, ink)
  draw-shots    render every drawing over FixtureApp offscreen (PNG files)
  doctor       check permissions and displays
  update       check, download, install or roll back an update
"""

/// Each command's options, for `skydive-agent COMMAND --help`.
let commandUsage: [String: String] = [
    "connect": """
    usage: skydive-agent connect [--brain URL] [--mode background|dry-run|drive|guide] [--target-app NAME]
                   [--capture screen|app] [--confirmations on|off] [--confirm yes|no] [--fps 4] [--text "task"]
                   [--requests FILE] [--queue-restore] [--overlay] [--drive-consent] [--once SECONDS] [--tts system|openai|off]
                   [--live [--live-provider gemini-live:gemini-4-live] [--speak]]
      Without --brain it connects to the app's brain (ws://127.0.0.1:8765).
    """,
    "act": "usage: skydive-agent act [--mode dry-run|background|guide] [--target-app NAME] [--no-ax] LINE...",
    "ax": "usage: skydive-agent ax --app NAME [--depth N]",
    "locate": "usage: skydive-agent locate --app NAME --id IDENT [--in-app-frame] [--rect]",
    "read": "usage: skydive-agent read --app NAME --id IDENT",
    "hit": "usage: skydive-agent hit --app NAME X Y",
    "elements": "usage: skydive-agent elements --app NAME [--mode dry-run|background] [LINE...]",
    "overlay-demo": "usage: skydive-agent overlay-demo [--seconds N] [--state all|...]",
    "draw-shots": "usage: skydive-agent draw-shots --fixture PNG [--fixture-dark PNG] --out DIR",
    "doctor": "usage: skydive-agent doctor",
    "update": "usage: skydive-agent update check|install|brain|rollback --app APP [--profile DIR] [--python PY]",
]

var argv = Array(CommandLine.arguments.dropFirst())
guard let sub = argv.first else {
    print(usage)
    exit(2)
}
argv.removeFirst()
let args = Args(argv)

// `skydive-agent COMMAND --help`: the usage, and nothing runs (no brain, no capture).
if args.wantsHelp {
    print(commandUsage[sub] ?? usage)
    exit(0)
}

switch sub {
case "ax":
    guard let app = args.app else { fail("ax needs --app") }
    Probe.dump(app: app, depth: Int(args.options["depth"] ?? "12") ?? 12)
case "locate":
    guard let app = args.app, let id = args.options["id"] else { fail("locate needs --app and --id") }
    let appFrame = args.flags.contains("in-app-frame")
    if args.flags.contains("rect") {
        let r = Probe.locateRect(app: app, id: id, appFrame: appFrame)
        print("\(r.x) \(r.y) \(r.w) \(r.h)")
    } else {
        let r = Probe.locate(app: app, id: id, appFrame: appFrame)
        print("\(r.x) \(r.y)")
    }
case "read":
    guard let app = args.app, let id = args.options["id"] else { fail("read needs --app and --id") }
    print(Probe.read(app: app, id: id))
case "act":
    if args.positional.isEmpty { fail("act needs at least one command line") }
    let mode = args.mode()
    if mode == .drive { fail("act refuses drive mode; use the app with explicit consent") }
    Probe.act(lines: args.positional, mode: mode, app: args.app, preferAX: !args.flags.contains("no-ax"))
case "hit":
    // skydive-agent hit --app NAME X Y (frame pixels): what AX sees at a point.
    guard let app = args.app, args.positional.count == 2, let x = Double(args.positional[0]), let y = Double(args.positional[1]) else {
        fail("hit needs --app NAME X Y")
    }
    let root = AXNode.application(pid: Probe.app(app).processIdentifier)
    let g = Displays.mapping(for: Displays.main).toGlobal(x, y)
    let p = CGPoint(x: g.x, y: g.y)
    print("global \(Probe.fmt(p))")
    print("hit test: \(root.element(at: p)?.description ?? "nil")")
    if let n = root.elementOrDeepest(at: p) {
        print("refined:  \(n.description) actions=\(n.actions) focusSettable=\(n.isSettable(kAXFocusedAttribute))")
    }
case "elements":
    // skydive-agent elements --app NAME [--mode dry-run|background] ['press #2' ...]
    guard let app = args.app else { fail("elements needs --app") }
    let mode = args.mode()
    if mode == .drive { fail("elements refuses drive mode") }
    Probe.elements(app: app, lines: args.positional, mode: mode)
case "doctor":
    Doctor.run()
case "connect":
    Connect.run(args)
case "overlay-demo":
    OverlayDemo.run(args)
case "draw-shots":
    DrawShotsCommand.run(args)
case "update":
    UpdateCommand.run(args)
case "-h", "--help", "help":
    print(usage)
default:
    print(usage)
    exit(2)
}
