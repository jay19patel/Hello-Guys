"""Writes renderer/src/types.gen.ts, schema.gen.ts (Zod) and theme.gen.ts from schema.py and theme.py, so Python and
TypeScript never drift.
Handles the JSON-schema subset pydantic emits for our models; anything else is an error, not a silent `any`."""

import json
from pathlib import Path
from typing import Any

from app.modules.creative_studio.kinetic.schema import Timeline
from app.modules.creative_studio.kinetic.theme import THEME

HEADER = "// Generated from backend/creative_studio/kinetic/{src} (python -c 'from app.modules.creative_studio.kinetic import codegen; codegen.write()'). Do not edit.\n"
RENDERER_SRC = Path(__file__).resolve().parents[3] / "remotion" / "src" / "kinetic"


def ts_type(s: dict[str, Any]) -> str:
    if "$ref" in s:
        return s["$ref"].rsplit("/", 1)[1]
    if "const" in s:
        return json.dumps(s["const"])
    if "enum" in s:
        return " | ".join(json.dumps(v) for v in s["enum"])
    for key in ("anyOf", "oneOf"):
        if key in s:
            return " | ".join(ts_type(x) for x in s[key])
    t = s.get("type")
    if t == "array":
        inner = ts_type(s["items"])
        return f"({inner})[]" if "|" in inner else f"{inner}[]"
    if t == "object" and "additionalProperties" in s:
        return f"Record<string, {ts_type(s['additionalProperties'])}>"
    simple = {"string": "string", "number": "number", "integer": "number", "boolean": "boolean", "null": "null"}
    if t in simple:
        return simple[t]
    raise ValueError(f"codegen does not handle this schema: {s}")


def ts_object(name: str, s: dict[str, Any]) -> str:
    required = set(s.get("required", []))
    lines = [f"export type {name} = {{"]
    for prop, sub in s["properties"].items():
        lines.append(f"  {prop}{'' if prop in required else '?'}: {ts_type(sub)};")
    return "\n".join([*lines, "};"])


def types_ts() -> str:
    schema = Timeline.model_json_schema(mode="serialization")
    parts = [ts_object(n, d) for n, d in sorted(schema.get("$defs", {}).items())]
    parts.append(ts_object("Timeline", schema))
    names = [
        d["properties"]["type"]["const"] for d in schema["$defs"].values() if "const" in d["properties"].get("type", {})
    ]
    parts.append(f"export type ElementType = {' | '.join(json.dumps(n) for n in sorted(names))};")
    return HEADER.format(src="schema.py") + "\n\n".join(parts) + "\n"


def zod_type(s: dict[str, Any]) -> str:
    """The same JSON-schema subset as `ts_type`, as a Zod expression. Shapes only: Python already checked the ranges."""
    if "$ref" in s:
        return s["$ref"].rsplit("/", 1)[1] + "Schema"
    if "const" in s:
        return f"z.literal({json.dumps(s['const'])})"
    if "enum" in s:
        return f"z.enum({json.dumps(s['enum'])})"
    for key in ("anyOf", "oneOf"):
        if key in s:
            return f"z.union([{', '.join(zod_type(x) for x in s[key])}])"
    t = s.get("type")
    if t == "array":
        return f"z.array({zod_type(s['items'])})"
    if t == "object" and "additionalProperties" in s:
        return f"z.record(z.string(), {zod_type(s['additionalProperties'])})"
    simple = {"string": "z.string()", "number": "z.number()", "integer": "z.number().int()", "boolean": "z.boolean()",
              "null": "z.null()"}  # fmt: skip
    if t in simple:
        return simple[t]
    raise ValueError(f"codegen does not handle this schema: {s}")


def _refs(s: Any) -> set[str]:
    if isinstance(s, dict):
        own = {s["$ref"].rsplit("/", 1)[1]} if "$ref" in s else set()
        return own.union(*(_refs(v) for v in s.values()))
    return set().union(*(_refs(v) for v in s)) if isinstance(s, list) else set()


def zod_ts() -> str:
    schema = Timeline.model_json_schema(mode="serialization")
    defs = {**schema.get("$defs", {}), "Timeline": {k: v for k, v in schema.items() if k != "$defs"}}
    done: list[str] = []

    def visit(name: str) -> None:  # a schema is declared after the ones it uses
        if name not in done:
            for dep in sorted(_refs(defs[name]) - {name}):
                visit(dep)
            done.append(name)

    for name in sorted(defs):
        visit(name)
    parts = []
    for name in done:
        d, required = defs[name], set(defs[name].get("required", []))
        fields = [f"  {p}: {zod_type(sub)}{'' if p in required else '.optional()'}," for p, sub in d["properties"].items()]
        parts.append(f"export const {name}Schema = z.object({{\n" + "\n".join(fields) + "\n});")
    return HEADER.format(src="schema.py") + "import {z} from 'zod';\n\n" + "\n\n".join(parts) + "\n"


def theme_ts() -> str:
    return HEADER.format(src="theme.py") + f"export const THEME = {json.dumps(THEME, indent=2)} as const;\n"


def outputs() -> dict[Path, str]:
    return {
        RENDERER_SRC / "types.gen.ts": types_ts(),
        RENDERER_SRC / "schema.gen.ts": zod_ts(),
        RENDERER_SRC / "theme.gen.ts": theme_ts(),
    }


def write() -> list[Path]:
    for path, text in outputs().items():
        path.write_text(text, encoding="utf-8")
    return list(outputs())
