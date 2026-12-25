"""Reads a specification from JSON or YAML. Both give the same values, and nothing surprising gets through.

YAML can grow without limit through aliases, create objects through tags, and turns `no` into false and `1e-3`
into a text. So aliases and tags are refused, and plain values follow the rules of YAML 1.2, like JSON.
"""

import json
import math
import re
from typing import Any

import yaml

from nexus.platform.errors import MalformedRequest

LARGEST = 128 * 1024
DEEPEST = 20


def parse(body: bytes, content_type: str) -> Any:
    kind = content_type.partition(";")[0].strip().lower()
    if kind not in ("application/json", "application/yaml"):
        raise MalformedRequest("Send application/json or application/yaml")
    if len(body) > LARGEST:
        raise MalformedRequest(f"A specification may have at most {LARGEST // 1024} KiB")
    try:
        text = body.decode("utf-8")
        tree = _json(text) if kind == "application/json" else _yaml(text)
        _check(tree)
    except yaml.MarkedYAMLError as error:
        place = f" in line {error.problem_mark.line + 1}" if error.problem_mark else ""
        raise MalformedRequest(f"The YAML is not valid{place}") from None
    except (ValueError, yaml.YAMLError, RecursionError) as error:
        # json and yaml quote the text in their messages, so only the own ones are shown.
        detail = str(error) if isinstance(error, _Refused) else f"The {kind[12:].upper()} is not valid"
        raise MalformedRequest(detail) from None
    return tree


class _Refused(ValueError):
    pass


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) < len(pairs):
        raise _Refused("A field is given twice")
    return found


def _json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_once)


def _check(tree: Any) -> None:
    """What the database cannot store, or what no JSON has."""
    waiting = [(tree, 1)]
    while waiting:
        value, depth = waiting.pop()
        if depth > DEEPEST:
            raise _Refused(f"More than {DEEPEST} levels")
        if isinstance(value, dict):
            waiting += [(k, depth) for k in value] + [(v, depth + 1) for v in value.values()]
            if not all(isinstance(k, str) for k in value):
                raise _Refused("The name of a field must be a text")
        elif isinstance(value, list):
            waiting += [(v, depth + 1) for v in value]
        elif isinstance(value, str):
            if "\x00" in value or re.search("[\ud800-\udfff]", value):
                raise _Refused("A text contains a character that is not allowed")
        elif isinstance(value, float) and not math.isfinite(value):
            raise _Refused("A number is not finite")


class _Loader(yaml.CSafeLoader):
    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        found: dict[Any, Any] = super().construct_mapping(node, deep)
        if len(found) < len(node.value):
            raise _Refused("A field is given twice")
        return found


_Loader.yaml_implicit_resolvers = {}  # without the rules of YAML 1.1


def _number(loader: Any, node: Any) -> float:
    text = node.value.lower()
    return float(text.replace(".inf", "inf").replace(".nan", "nan"))


for tag, pattern, first in (
    ("null", r"~|null|Null|NULL|", "~nN"),
    ("bool", r"true|True|TRUE|false|False|FALSE", "tTfF"),
    ("int", r"[-+]?[0-9]+", "-+0123456789"),
    (
        "float",
        r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?|[-+]?\.(inf|Inf|INF)|\.(nan|NaN|NAN)",
        "-+.0123456789",
    ),
):
    _Loader.add_implicit_resolver(
        f"tag:yaml.org,2002:{tag}", re.compile(f"^(?:{pattern})$"), [*first] + [""] * (tag == "null")
    )
_Loader.add_constructor("tag:yaml.org,2002:int", lambda _, node: int(node.value))
_Loader.add_constructor("tag:yaml.org,2002:float", _number)


def _yaml(text: str) -> Any:
    depth = 0
    for event in yaml.parse(text, Loader=yaml.CSafeLoader):  # one by one, so it stops at the first problem
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
            raise _Refused("Anchors and aliases are not supported")
        if getattr(event, "tag", None):
            raise _Refused("Tags are not supported")
        depth += isinstance(event, yaml.CollectionStartEvent) - isinstance(event, yaml.CollectionEndEvent)
        if depth > DEEPEST:
            raise _Refused(f"More than {DEEPEST} levels")
    loader = _Loader(text)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()
