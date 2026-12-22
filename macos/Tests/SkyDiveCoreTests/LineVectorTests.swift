import Foundation
import Testing
@testable import SkyDiveCore

/// spec/line-vectors.json (generated from the Python grammar by
/// tools/protocol/line_vectors.py): the Swift parser accepts, refuses and
/// ignores as prose the same lines. Vectors with a `swift` skip (`use` lines,
/// the brain's pointer lane, links OpenTarget refuses when it opens) do not
/// apply. engine/tests/control/test_line_vectors.py and
/// native/core/tests/line_vectors.rs read the same file.
@Suite struct LineVectorTests {
    static func vectors() throws -> [[String: Any]] {
        var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<6 {
            let candidate = dir.appendingPathComponent("spec/line-vectors.json")
            if FileManager.default.fileExists(atPath: candidate.path) {
                let doc = try JSONSerialization.jsonObject(with: Data(contentsOf: candidate)) as? [String: Any]
                return doc?["vectors"] as? [[String: Any]] ?? []
            }
            dir = dir.deletingLastPathComponent()
        }
        throw CocoaError(.fileNoSuchFile)
    }

    /// The command in the grammar's terms: Python's verb and the arguments the
    /// Swift case keeps.
    static func grammar(_ c: Command) -> (verb: String, args: [String: Any]) {
        switch c {
        case .move(let x, let y): return ("move", ["x": x, "y": y])
        case .double(let x, let y): return ("double", ["x": x, "y": y])
        case .click(let x, let y, let b, let n): return ("click", ["x": x, "y": y, "button": b.rawValue, "count": n])
        case .drag(let x1, let y1, let x2, let y2): return ("drag", ["x1": x1, "y1": y1, "x2": x2, "y2": y2])
        case .scroll(let x, let y, let dx, let dy): return ("scroll", ["x": x, "y": y, "dx": dx, "dy": dy])
        case .type(let t): return ("type", ["text": t])
        case .press(let keys): return ("press", ["keys": keys])
        case .hold(let k): return ("hold", ["key": k, "modifier": Keys.isModifier(k)])
        case .release(let k): return ("release", k == "all" ? ["key": k] : ["key": k, "modifier": Keys.isModifier(k)])
        case .holdMouse(let b): return ("hold", ["key": "mouse", "button": b.rawValue, "modifier": false])
        case .releaseMouse: return ("release", ["key": "mouse", "modifier": false])
        case .wait(let ms): return ("wait", ["ms": ms])
        case .inspect(let x, let y, let w, let h): return ("inspect", ["x": x, "y": y, "w": w, "h": h])
        case .say(let t): return ("say", ["text": t])
        case .done(let t): return ("done", ["text": t])
        case .note(let t): return ("note", ["text": t])
        case .taskAdd(let t): return ("task", ["op": "add", "text": t])
        case .taskActivate(let id): return ("task", ["op": "activate", "id": id])
        case .taskDone(let id): return ("task", ["op": "done", "id": id])
        case .pressElement(let n): return ("el_press", ["el": n])
        case .typeElement(let n, let t): return ("el_type", ["el": n, "text": t])
        case .focusElement(let n): return ("el_focus", ["el": n])
        case .open(let t): return ("open", ["text": t])
        case .copyRegion(let x, let y, let w, let h): return ("copy", ["x": x, "y": y, "w": w, "h": h])
        case .pointAt(let x, let y, let l): return ("point_at", ["x": x, "y": y, "label": l])
        case .pointElement(let n, let l): return ("el_point", ["el": n, "label": l])
        case .clearInk: return ("clear", [:])
        case .draw(let d):
            if let n = d.element { return ("el_" + d.shape.rawValue, ["el": n]) }
            let keys: [String]
            switch d.shape {
            case .circle: keys = ["x", "y", "r"]
            case .arrow, .line: keys = ["x1", "y1", "x2", "y2"]
            case .box, .highlight, .ellipse: keys = ["x", "y", "w", "h"]
            default: keys = []
            }
            var args: [String: Any] = [:]
            for (k, v) in zip(keys, d.nums) { args[k] = v }
            return (d.shape.rawValue, args)
        }
    }

    @Test func theSwiftParserAgreesWithThePythonGrammar() throws {
        let vectors = try Self.vectors()
        #expect(vectors.count > 300)
        var failures: [String] = []
        var checked = 0
        for v in vectors {
            if let skip = v["skip"] as? [String: Any], skip["swift"] != nil { continue }
            checked += 1
            let line = v["line"] as? String ?? ""
            let parsed = CommandParser.parse(line)
            let got: String
            switch parsed?.result {
            case nil: got = "prose"
            case .rejected(let r)?: got = "reject (\(r))"
            case .command(let c)?: got = "\(c)"
            }
            switch v["expect"] {
            case let want as String where want == "prose":
                if parsed != nil { failures.append("\(line.debugDescription): want prose, got \(got)") }
            case let want as String where want == "reject":
                if parsed?.command != nil || parsed == nil {
                    failures.append("\(line.debugDescription): want reject, got \(got)")
                }
            case let want as [String: Any]:
                guard let c = parsed?.command else {
                    failures.append("\(line.debugDescription): want \(want), got \(got)")
                    continue
                }
                let (verb, args) = Self.grammar(c)
                let wantArgs = want["args"] as? [String: Any] ?? [:]
                // Every argument the Swift case keeps has Python's value.
                let same = verb == want["verb"] as? String
                    && args.allSatisfy { k, val in (wantArgs[k] as AnyObject?)?.isEqual(val) == true }
                if !same { failures.append("\(line.debugDescription): want \(want), got \(got)") }
            default:
                failures.append("\(line.debugDescription): bad vector")
            }
        }
        #expect(checked > 300)
        #expect(failures.isEmpty, "\(failures.count) of \(checked) lines disagree:\n\(failures.joined(separator: "\n"))")
    }

    /// The links the line parser leaves to OpenTarget are refused there.
    @Test func openTargetRefusesTheLinksTheParserLeavesToIt() throws {
        for v in try Self.vectors() {
            guard let skip = v["skip"] as? [String: String], skip["swift"]?.hasPrefix("OpenTarget") == true,
                  let line = v["line"] as? String, case .open(let target)? = CommandParser.parse(line)?.command
            else { continue }
            #expect(throws: OpenTarget.LinkError.self, "\(line)") { try OpenTarget.linkURL(target) }
        }
    }
}
