#!/usr/bin/env python3
"""Generate Swift and Rust types for the brain-to-client events from the protocol spec.

    python3 tools/protocol/wire_types.py           # rewrite the generated files
    python3 tools/protocol/wire_types.py --check   # exit 1 when they differ from the spec

The spec (spec/skydive-protocol.v1.json) is the source. The output is checked in:

- macos/Sources/SkyDiveCore/Protocol/Wire.swift   (namespace `Wire`)
- native/core/src/wire.rs                         (module `wire`)

These types sit beside the hand-written ones (Protocol.swift, protocol.rs). Tests decode every
brain example into both and compare them (T12.2), until the generated types replace the
hand-written ones. The generator handles only the schema forms the spec uses, and stops with an
error on any other form rather than guess.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "spec" / "skydive-protocol.v1.json"
SWIFT_OUT = ROOT / "macos" / "Sources" / "SkyDiveCore" / "Protocol" / "Wire.swift"
RUST_OUT = ROOT / "native" / "core" / "src" / "wire.rs"
B2C = "brain-to-client"
U32_MAX = 4294967295

# Validation-only keywords: they constrain values but do not change the type.
CONSTRAINTS = {
    "description",
    "examples",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "pattern",
    "x-swift",
    "x-direction",
    "x-events",
}

SWIFT_KEYWORDS = {
    "as", "associatedtype", "break", "case", "catch", "class", "continue", "default", "defer", "deinit",
    "do", "else", "enum", "extension", "fallthrough", "false", "final", "for", "func", "guard", "if",
    "import", "in", "init", "inout", "internal", "is", "let", "nil", "operator", "private", "protocol",
    "public", "repeat", "return", "self", "Self", "static", "struct", "subscript", "super", "switch",
    "throw", "throws", "true", "try", "typealias", "var", "where", "while",
}  # fmt: skip
RUST_KEYWORDS = {
    "as", "async", "await", "box", "break", "const", "continue", "crate", "dyn", "else", "enum", "extern",
    "false", "final", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut",
    "override", "pub", "ref", "return", "static", "struct", "super", "trait", "true", "type", "unsafe",
    "use", "where", "while", "yield",
}  # fmt: skip


class SpecError(ValueError):
    """A schema form the generator does not handle."""


def pascal(text: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[^0-9A-Za-z]+", text) if part)


def camel(text: str) -> str:
    p = pascal(text)
    return p[:1].lower() + p[1:]


def case_name(type_name: str) -> str:
    """A Swift case name for a type name: AXQuery -> axQuery, SayEvent -> sayEvent."""
    m = re.match(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]+$|[A-Z]", type_name)
    head = m.group(0) if m else ""
    return head.lower() + type_name[len(head) :]


def swift_ident(name: str) -> str:
    return f"`{name}`" if name in SWIFT_KEYWORDS else name


def rust_ident(name: str) -> str:
    return f"r#{name}" if name in RUST_KEYWORDS else name


# ------------------------------------------------------------------ the type model
@dataclass
class Ty:
    """A resolved type: its Swift and Rust spelling."""

    swift: str
    rust: str


@dataclass
class Field:
    wire: str
    ty: Ty
    optional: bool  # absent or null on the wire
    doc: str = ""


@dataclass
class Struct:
    name: str
    fields: list[Field]
    strict: bool  # additionalProperties: false
    doc: str = ""


@dataclass
class Enum:
    name: str
    values: list[str]


@dataclass
class Model:
    structs: dict[str, Struct] = field(default_factory=dict)
    enums: dict[str, Enum] = field(default_factory=dict)
    shared: set[str] = field(default_factory=set)  # IntOrString, StringOrStrings
    events: dict[str, str] = field(default_factory=dict)  # event -> type name


class Builder:
    def __init__(self, spec: dict):
        self.defs: dict = spec["$defs"]
        self.model = Model()

    # names: the x-swift name when the spec gives one, else the $defs name
    def def_name(self, name: str) -> str:
        return self.defs[name].get("x-swift", name)

    def build(self) -> Model:
        for name, d in self.defs.items():
            if d.get("x-direction") != B2C:
                continue
            type_name = self.struct_for(name)
            for ev in d.get("x-events", []):
                self.model.events[ev] = type_name
        return self.model

    def struct_for(self, def_name: str) -> str:
        name = self.def_name(def_name)
        if name not in self.model.structs:
            schema = self.defs[def_name]
            if schema.get("type") != "object" or "properties" not in schema:
                raise SpecError(f"{def_name}: a referenced payload must be an object with properties")
            self.add_struct(name, schema)
        return name

    def add_struct(self, name: str, schema: dict) -> None:
        if name in self.model.structs:
            raise SpecError(f"two types would be named {name}")
        self.model.structs[name] = Struct(name, [], schema.get("additionalProperties") is False)  # reserve
        known = CONSTRAINTS | {"type", "properties", "required", "additionalProperties", "oneOf"}
        extra = set(schema) - known
        if extra:
            raise SpecError(f"{name}: unsupported keywords {sorted(extra)}")
        if schema.get("additionalProperties") not in (None, False):
            raise SpecError(f"{name}: additionalProperties must be false or absent")
        # An object-level oneOf (RoutineStep) only constrains which fields go together.
        for branch in schema.get("oneOf", []):
            if set(branch) - {"properties", "required", "maxProperties"}:
                raise SpecError(f"{name}: object-level oneOf may only constrain fields")
        required = set(schema.get("required", []))
        fields = []
        for wire, prop in schema["properties"].items():
            ty, nullable = self.resolve(prop, name + pascal(wire))
            fields.append(Field(wire, ty, nullable or wire not in required, prop.get("description", "")))
        self.model.structs[name] = Struct(name, fields, schema.get("additionalProperties") is False)

    def resolve(self, schema: dict, hint: str) -> tuple[Ty, bool]:
        """The type for one schema, and whether null is allowed."""
        if "$ref" in schema:
            target = schema["$ref"].rsplit("/", 1)[-1]
            ref = self.defs[target]
            if ref.get("type") == "object":
                n = self.struct_for(target)
                return Ty(n, n), False
            return self.resolve(ref, hint)
        if "oneOf" in schema:
            return self.one_of(schema["oneOf"], hint)
        if "enum" in schema or "const" in schema:
            values = schema.get("enum", [schema.get("const")])
            if not all(isinstance(v, str) for v in values):
                raise SpecError(f"{hint}: only string enums are supported")
            self.model.enums.setdefault(hint, Enum(hint, list(values)))
            return Ty(hint, hint), False
        kind = schema.get("type")
        if kind is None:
            return Ty("JSONValue", "Value"), True
        if isinstance(kind, list):
            rest = [k for k in kind if k != "null"]
            nullable = len(rest) < len(kind)
            if sorted(rest) == ["integer", "string"]:
                self.model.shared.add("IntOrString")
                return Ty("IntOrString", "IntOrString"), nullable
            if len(rest) != 1:
                raise SpecError(f"{hint}: unsupported type union {kind}")
            ty, inner_null = self.resolve({**schema, "type": rest[0]}, hint)
            return ty, nullable or inner_null
        if kind == "string":
            return Ty("String", "String"), False
        if kind == "boolean":
            return Ty("Bool", "bool"), False
        if kind == "number":
            return Ty("Double", "f64"), False
        if kind == "integer":
            if schema.get("minimum") == 0 and schema.get("maximum") == U32_MAX:
                return Ty("UInt32", "u32"), False
            return Ty("Int", "i64"), False
        if kind == "array":
            if "items" not in schema:
                raise SpecError(f"{hint}: an array needs items")
            item, item_null = self.resolve(schema["items"], hint + "Item")
            if item_null:
                raise SpecError(f"{hint}: nullable array items are not supported")
            return Ty(f"[{item.swift}]", f"Vec<{item.rust}>"), False
        if kind == "object":
            if "properties" not in schema:
                return Ty("[String: JSONValue]", "Map<String, Value>"), False
            self.add_struct(hint, schema)
            return Ty(hint, hint), False
        if kind == "null":
            raise SpecError(f"{hint}: a bare null type is only supported inside oneOf")
        raise SpecError(f"{hint}: unsupported type {kind!r}")

    def one_of(self, branches: list, hint: str) -> tuple[Ty, bool]:
        real = [b for b in branches if b != {"type": "null"}]
        nullable = len(real) < len(branches)
        if len(real) == 1:
            ty, inner = self.resolve(real[0], hint)
            return ty, nullable or inner
        if sorted(json.dumps(b, sort_keys=True) for b in real) == sorted(
            [json.dumps({"type": "string"}), json.dumps({"type": "array", "items": {"type": "string"}}, sort_keys=True)]
        ):
            self.model.shared.add("StringOrStrings")
            return Ty("StringOrStrings", "StringOrStrings"), nullable
        raise SpecError(f"{hint}: unsupported oneOf {branches}")


# ------------------------------------------------------------------ Swift
SWIFT_SHARED = {
    "IntOrString": """
    /// A JSON value that is either an integer or a string (task ids).
    public enum IntOrString: Codable, Equatable, Sendable {
        case int(Int)
        case string(String)

        public init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            if let i = try? c.decode(Int.self) { self = .int(i); return }
            self = .string(try c.decode(String.self))
        }

        public func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            switch self {
            case .int(let i): try c.encode(i)
            case .string(let s): try c.encode(s)
            }
        }
    }""",
    "StringOrStrings": """
    /// A JSON value that is either one string or a list of strings (task notes).
    public enum StringOrStrings: Codable, Equatable, Sendable {
        case one(String)
        case many([String])

        public init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            if let s = try? c.decode(String.self) { self = .one(s); return }
            self = .many(try c.decode([String].self))
        }

        public func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            switch self {
            case .one(let s): try c.encode(s)
            case .many(let list): try c.encode(list)
            }
        }
    }""",
}


def swift_doc(text: str, indent: str) -> list[str]:
    return [f"{indent}/// {line}" if line else f"{indent}///" for line in text.splitlines()] if text else []


def swift(model: Model) -> str:
    out = [
        "// Generated by tools/protocol/wire_types.py from spec/skydive-protocol.v1.json. Do not edit.",
        "// Regenerate: python3 tools/protocol/wire_types.py",
        "",
        "import Foundation",
        "",
        "/// The brain-to-client payloads, generated from the protocol spec (T12.2). WireTypesTests",
        "/// decodes every spec example into these and into the hand-written types in Protocol.swift.",
        "public enum Wire {}",
        "",
        "extension Wire {",
    ]
    for name in sorted(model.shared):
        out.append(SWIFT_SHARED[name].lstrip("\n"))
        out.append("")
    for e in sorted(model.enums.values(), key=lambda e: e.name):
        out.append(f"    public enum {e.name}: String, Codable, CaseIterable, Sendable {{")
        for v in e.values:
            case = swift_ident(camel(v))
            out.append(f"        case {case}" if camel(v) == v else f'        case {case} = "{v}"')
        out.append("    }")
        out.append("")
    for s in sorted(model.structs.values(), key=lambda s: s.name):
        out.append(f"    public struct {s.name}: Codable, Equatable, Sendable {{")
        for f in s.fields:
            out.extend(swift_doc(f.doc, "        "))
            opt = "?" if f.optional else ""
            out.append(f"        public var {swift_ident(camel(f.wire))}: {f.ty.swift}{opt}")
        params = ", ".join(f"{camel(f.wire)}: {f.ty.swift}{'? = nil' if f.optional else ''}" for f in s.fields)
        out.append("")
        out.append(f"        public init({params}) {{")
        for f in s.fields:
            out.append(f"            self.{camel(f.wire)} = {swift_ident(camel(f.wire))}")
        out.append("        }")
        out.append("")
        out.append("        enum CodingKeys: String, CodingKey {")
        for f in s.fields:
            key = swift_ident(camel(f.wire))
            out.append(f"            case {key}" if camel(f.wire) == f.wire else f'            case {key} = "{f.wire}"')
        out.append("        }")
        out.append("    }")
        out.append("")
    out.append("    /// One decoded brain-to-client payload.")
    out.append("    public enum BrainData: Equatable, Sendable {")
    for name in sorted(set(model.events.values())):
        out.append(f"        case {swift_ident(case_name(name))}({name})")
    out.append("    }")
    out.append("")
    out.append("    /// Event name -> payload type name, for every brain-to-client event.")
    out.append("    public static let brainEvents: [String: String] = [")
    for ev, name in sorted(model.events.items()):
        out.append(f'        "{ev}": "{name}",')
    out.append("    ]")
    out.append("")
    out.append("    /// Decodes the `data` of a brain-to-client event; nil for any other event name.")
    out.append("    public static func decode(event: String, data: Data) throws -> BrainData? {")
    out.append("        let d = JSONDecoder()")
    out.append("        switch event {")
    by_type: dict[str, list[str]] = {}
    for ev, name in sorted(model.events.items()):
        by_type.setdefault(name, []).append(ev)
    for name, evs in sorted(by_type.items()):
        labels = ", ".join(f'"{e}"' for e in evs)
        out.append(
            f"        case {labels}: return .{swift_ident(case_name(name))}(try d.decode({name}.self, from: data))"
        )
    out.append("        default: return nil")
    out.append("        }")
    out.append("    }")
    out.append("}")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ Rust
RUST_SHARED = {
    "IntOrString": """
/// A JSON value that is either an integer or a string (task ids).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(untagged)]
pub enum IntOrString {
    Int(i64),
    String(String),
}""",
    "StringOrStrings": """
/// A JSON value that is either one string or a list of strings (task notes).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(untagged)]
pub enum StringOrStrings {
    One(String),
    Many(Vec<String>),
}""",
}


def rust_doc(text: str, indent: str) -> list[str]:
    return [f"{indent}/// {line}" if line else f"{indent}///" for line in text.splitlines()] if text else []


def rust(model: Model) -> str:
    out = [
        "// Generated by tools/protocol/wire_types.py from spec/skydive-protocol.v1.json. Do not edit.",
        "// Regenerate: python3 tools/protocol/wire_types.py",
        "",
        "//! The brain-to-client payloads, generated from the protocol spec (T12.2). `tests/wire.rs`",
        "//! decodes every spec example into these and into the hand-written types in `protocol`.",
        "",
        "#![allow(clippy::all)]",
        "",
        "use serde::{Deserialize, Serialize};",
        "use serde_json::{Map, Value};",
    ]
    for name in sorted(model.shared):
        out.append(RUST_SHARED[name])
    for e in sorted(model.enums.values(), key=lambda e: e.name):
        out.append("")
        out.append("#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]")
        out.append(f"pub enum {e.name} {{")
        for v in e.values:
            variant = pascal(v)
            out.append(f'    #[serde(rename = "{v}")]')
            out.append(f"    {variant},")
        out.append("}")
    for s in sorted(model.structs.values(), key=lambda s: s.name):
        out.append("")
        out.append("#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]")
        if s.strict:
            out.append("#[serde(deny_unknown_fields)]")
        out.append(f"pub struct {s.name} {{")
        for f in s.fields:
            out.extend(rust_doc(f.doc, "    "))
            if f.optional:
                out.append('    #[serde(default, skip_serializing_if = "Option::is_none")]')
                out.append(f"    pub {rust_ident(f.wire)}: Option<{f.ty.rust}>,")
            else:
                out.append(f"    pub {rust_ident(f.wire)}: {f.ty.rust},")
        out.append("}")
    out.append("")
    out.append("/// One decoded brain-to-client payload.")
    out.append("#[derive(Debug, Clone, PartialEq)]")
    out.append("pub enum BrainData {")
    for name in sorted(set(model.events.values())):
        out.append(f"    {name}({name}),")
    out.append("}")
    out.append("")
    out.append("/// Event name and payload type name, for every brain-to-client event.")
    out.append(f"pub const BRAIN_EVENTS: [(&str, &str); {len(model.events)}] = [")
    for ev, name in sorted(model.events.items()):
        out.append(f'    ("{ev}", "{name}"),')
    out.append("];")
    out.append("")
    out.append("/// Decodes the `data` of a brain-to-client event; `Ok(None)` for any other event name.")
    out.append("pub fn decode(event: &str, data: &Value) -> Result<Option<BrainData>, String> {")
    out.append("    fn de<T: serde::de::DeserializeOwned>(event: &str, data: &Value) -> Result<T, String> {")
    out.append('        serde_json::from_value(data.clone()).map_err(|e| format!("bad {event} data: {e}"))')
    out.append("    }")
    out.append("    Ok(Some(match event {")
    by_type: dict[str, list[str]] = {}
    for ev, name in sorted(model.events.items()):
        by_type.setdefault(name, []).append(ev)
    for name, evs in sorted(by_type.items()):
        labels = " | ".join(f'"{e}"' for e in evs)
        out.append(f"        {labels} => BrainData::{name}(de(event, data)?),")
    out.append("        _ => return Ok(None),")
    out.append("    }))")
    out.append("}")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ entry point
def generate(spec: dict) -> dict[Path, str]:
    model = Builder(spec).build()
    return {SWIFT_OUT: swift(model), RUST_OUT: rust(model)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail when the checked-in files differ")
    args = ap.parse_args(argv)
    files = generate(json.loads(SPEC.read_text(encoding="utf-8")))
    stale = []
    for path, text in files.items():
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current == text:
            continue
        if args.check:
            stale.append(path)
            rel = path.relative_to(ROOT).as_posix()
            sys.stdout.writelines(difflib.unified_diff(current.splitlines(True), text.splitlines(True), rel, rel))
        else:
            with path.open("w", encoding="utf-8", newline="\n") as fh:  # LF on every OS
                fh.write(text)
            print(f"wrote {path.relative_to(ROOT).as_posix()}")
    if stale:
        print("generated wire types are stale: run python3 tools/protocol/wire_types.py", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
