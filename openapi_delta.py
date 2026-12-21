#!/usr/bin/env python3
"""Compare a documented subset of OpenAPI 3.0/3.1 JSON contracts, locally."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
LOCATIONS = {"query", "header", "path", "cookie"}
IGNORED_HEADERS = {"accept", "content-type", "authorization"}
BODY_METHODS = {"post", "put", "patch"}
OAS_VERSION = re.compile(r"3\.[01]\.\d+(?:[-+][\w.+-]+)?")
MAX_BYTES = 32 * 1024 * 1024
MISSING = object()


class BadInput(ValueError):
    """The document could not be read as OpenAPI JSON."""


class Unknown(ValueError):
    """The tool cannot safely compare a declaration."""


@dataclass(frozen=True)
class Finding:
    level: str
    code: str
    operation: str
    detail: str


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise BadInput(f"duplicate JSON key {safe(key)}")
        result[key] = value
    return result


def no_constant(value):
    raise BadInput(f"non-JSON constant {value}")


def safe(value):
    """Keep arbitrary strings single-line and safe for terminal output."""
    return json.dumps(value, ensure_ascii=True)


def read_spec(file: Path) -> dict:
    try:
        if not file.is_file():
            raise BadInput("expected a regular file")
        with file.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise BadInput("file exceeds the 32 MiB limit")
        document = json.loads(
            data, object_pairs_hook=unique_object, parse_constant=no_constant
        )
        if not isinstance(document, dict):
            raise BadInput("expected a JSON object")
        version = document.get("openapi")
        if not isinstance(version, str) or not OAS_VERSION.fullmatch(version):
            raise BadInput("expected an OpenAPI 3.0.x or 3.1.x document")
        if not isinstance(document.get("paths"), dict):
            raise BadInput("'paths' must be an object")
        return document
    except (OSError, ValueError, RecursionError) as err:
        raise BadInput(f"{safe(str(file))}: {err}") from err


def resolve_component(spec: dict, value, section: str) -> dict:
    """Resolve only a same-file reference to an expected component kind."""
    seen: set[str] = set()
    while isinstance(value, dict) and "$ref" in value:
        ref = value["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise Unknown("component reference is not local to this file")
        if set(value) - {"$ref", "summary", "description"}:
            raise Unknown("component reference has unsupported sibling fields")
        try:
            # A URI fragment is decoded before JSON Pointer tokens are split.
            pointer = unquote(ref[1:], errors="strict")
        except UnicodeError as err:
            raise Unknown("component reference has invalid URL encoding") from err
        if pointer in seen or len(seen) >= 64:
            raise Unknown("component references are cyclic or exceed 64 links")
        seen.add(pointer)
        tokens = pointer.split("/")[1:]
        if len(tokens) != 3 or tokens[:2] != ["components", section]:
            raise Unknown(f"reference does not point to a {section} component")
        name = tokens[2]
        if re.search(r"~(?![01])", name):
            raise Unknown("component reference has invalid JSON Pointer escaping")
        name = name.replace("~1", "/").replace("~0", "~")
        components = spec.get("components")
        group = components.get(section) if isinstance(components, dict) else None
        if not isinstance(group, dict) or name not in group:
            raise Unknown(f"local {section} component was not found")
        value = group[name]
    if not isinstance(value, dict):
        raise Unknown(f"{section} declaration must be an object")
    return value


def parameter_layer(spec: dict, owner: dict) -> dict[tuple[str, str], bool]:
    raw = owner.get("parameters", [])
    if not isinstance(raw, list):
        raise Unknown("parameters declaration must be an array")
    result = {}
    for entry in raw:
        parameter = resolve_component(spec, entry, "parameters")
        loc, name = parameter.get("in"), parameter.get("name")
        if not isinstance(loc, str) or loc not in LOCATIONS:
            raise Unknown("parameter location is missing or unsupported")
        if not isinstance(name, str) or not name:
            raise Unknown("parameter name is missing or invalid")
        if loc == "header" and name.lower() in IGNORED_HEADERS:
            continue
        required = parameter.get("required", False)
        if type(required) is not bool or (loc == "path" and not required):
            raise Unknown("parameter required flag is invalid")
        # Header field names are case-insensitive, unlike query/cookie names.
        key = (loc, name.lower() if loc == "header" else name)
        if key in result:
            raise Unknown("duplicate parameter identity within one declaration")
        result[key] = required
    return result


def effective_parameters(spec: dict, path_item: dict, operation: dict):
    # Operation-level parameters override identical path-level identities.
    return parameter_layer(spec, path_item) | parameter_layer(spec, operation)


def body_is_required(spec: dict, operation: dict) -> bool:
    if "requestBody" not in operation:
        return False
    body = resolve_component(spec, operation["requestBody"], "requestBodies")
    required = body.get("required", False)
    if type(required) is not bool:
        raise Unknown("request body required flag is invalid")
    return required


def compare(before: dict, after: dict) -> list[Finding]:
    findings: list[Finding] = []

    def emit(level, code, target, detail):
        findings.append(Finding(level, code, target, detail))

    def facet(fn, subject, code, target):
        try:
            return fn()
        except Unknown as err:
            emit("REVIEW", code, target, f"{subject}: {err}")
            return MISSING

    def path_item(value):
        if not isinstance(value, dict):
            raise Unknown("path item must be an object")
        if "$ref" in value:
            raise Unknown("path item references are not compared")
        return value

    old_paths, new_paths = before["paths"], after["paths"]
    template_shape = re.compile(r"\{[^{}]+\}")
    new_shapes = {template_shape.sub("{}", p) for p in new_paths if p.startswith("/")}
    for path in sorted(key for key in old_paths if key.startswith("/")):
        old_item = facet(lambda: path_item(old_paths[path]), "baseline", "path-item", path)
        if old_item is MISSING:
            continue
        if path not in new_paths and template_shape.sub("{}", path) in new_shapes:
            emit("REVIEW", "path-template-renamed", path,
                 "candidate has the same route shape with different template names")
            continue
        new_item = facet(lambda: path_item(new_paths.get(path, {})), "candidate", "path-item", path)
        if new_item is MISSING:
            continue
        for method in METHODS:
            if method not in old_item:
                continue
            target = f"{method.upper()} {path}"
            old_op = old_item[method]
            if not isinstance(old_op, dict) or "$ref" in old_op:
                emit("REVIEW", "operation", target, "baseline operation is not an inline object")
                continue
            if method not in new_item:
                emit("BREAK", "operation-removed", target, "operation is missing from candidate")
                continue
            new_op = new_item[method]
            if not isinstance(new_op, dict) or "$ref" in new_op:
                emit("REVIEW", "operation", target, "candidate operation is not an inline object")
                continue

            old_params = facet(
                lambda: effective_parameters(before, old_item, old_op),
                "baseline", "parameters", target,
            )
            new_params = facet(
                lambda: effective_parameters(after, new_item, new_op),
                "candidate", "parameters", target,
            )
            if old_params is not MISSING and new_params is not MISSING:
                for (location, name), required in sorted(new_params.items()):
                    if required and not old_params.get((location, name)):
                        code = "parameter-now-required" if (location, name) in old_params else "required-parameter-added"
                        emit("BREAK", code, target, f"{location} parameter {safe(name)}")

            if method not in BODY_METHODS:
                if "requestBody" in old_op or "requestBody" in new_op:
                    emit("REVIEW", "request-body-method", target,
                         "body requirement is compared only on POST, PUT and PATCH")
                continue
            old_body = facet(
                lambda: body_is_required(before, old_op), "baseline", "request-body", target,
            )
            new_body = facet(
                lambda: body_is_required(after, new_op), "candidate", "request-body", target,
            )
            if old_body is False and new_body is True:
                emit("BREAK", "request-body-now-required", target, "candidate requires a request body")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--json", action="store_true", help="emit a versioned JSON result")
    args = parser.parse_args(argv)
    try:
        findings = compare(read_spec(args.baseline), read_spec(args.candidate))
    except BadInput as err:
        # Even invalid input cannot write raw terminal controls.
        print("openapi-delta: " + ascii(str(err)), file=sys.stderr)
        return 2
    breaks = sum(item.level == "BREAK" for item in findings)
    reviews = sum(item.level == "REVIEW" for item in findings)
    status = "breaking" if breaks else "review" if reviews else "clear"
    if args.json:
        print(json.dumps({"schema": 1, "status": status, "findings": [asdict(x) for x in findings]},
                         indent=2))
    else:
        for item in findings:
            print(f"{item.level} {item.code} {safe(item.operation)}: {item.detail}")
        print(f"{breaks} breaking change(s), {reviews} uncomparable declaration(s) in checked scope.")
    return 1 if breaks else 3 if reviews else 0


if __name__ == "__main__":
    raise SystemExit(main())
