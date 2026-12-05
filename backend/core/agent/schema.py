"""A small JSON Schema checker for tool arguments, standard library only.

It understands the keywords the tool schemas use: type (one name or a list), properties,
required, additionalProperties (false or a schema), enum, items, minItems, maxItems,
minLength, maxLength, minimum, maximum and pattern. An unknown keyword is ignored. The
answer is a list of problems; an empty list means the value fits.
"""
from __future__ import annotations

import re
from typing import Any, List, Mapping

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}
MAX_PROBLEMS = 20


def check(value: Any, schema: Mapping[str, Any]) -> List[str]:
    problems: List[str] = []
    _check(value, schema, "arguments", problems)
    return problems[:MAX_PROBLEMS]


def _check(value: Any, schema: Mapping[str, Any], where: str, problems: List[str]) -> None:
    if len(problems) >= MAX_PROBLEMS:
        return
    wanted = schema.get("type")
    if wanted is not None:
        names = [wanted] if isinstance(wanted, str) else list(wanted)
        if not any(_TYPES.get(name, lambda v: False)(value) for name in names):
            problems.append(f"{where} must be {' or '.join(names)}")
            return
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where} must be one of {list(schema['enum'])}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            problems.append(f"{where} is shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            problems.append(f"{where} is longer than {schema['maxLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            problems.append(f"{where} does not match the allowed pattern")
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{where} must be at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{where} must be at most {schema['maximum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            problems.append(f"{where} needs at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            problems.append(f"{where} allows at most {schema['maxItems']} items")
        if isinstance(schema.get("items"), Mapping):
            for number, item in enumerate(value):
                _check(item, schema["items"], f"{where}[{number}]", problems)
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for name in schema.get("required", ()):
            if name not in value:
                problems.append(f"{where}.{name} is required")
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            if name in properties:
                _check(item, properties[name], f"{where}.{name}", problems)
            elif extra is False:
                problems.append(f"{where}.{str(name)[:40]} is not an allowed argument")
            elif isinstance(extra, Mapping):
                _check(item, extra, f"{where}.{str(name)[:40]}", problems)
