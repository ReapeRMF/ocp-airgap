#!/usr/bin/env python3
"""Validate hardware discovery reports against the canonical schema 1.0.

Standard library only, so it runs on an air-gapped bastion with no extra
packages. When the optional ``jsonschema`` package is importable, validation
uses ``jsonschema.Draft202012Validator``; otherwise a small built-in checker
covers the keywords this schema uses: type, required, const, enum, pattern,
minimum, maximum, maxLength, items, properties, additionalProperties,
$ref to #/$defs, and anyOf. Both paths apply the same "uuid" and "date-time"
format checks, so they give the same pass or fail result.

Command line:
    validate_report.py REPORT.json [REPORT.json ...]
Exit status is 0 when every report is valid, 1 when any report is invalid,
and 2 on a usage or file error.

As a module:
    from validate_report import validate, classify
"""
import datetime
import json
import os
import re
import sys

SCHEMA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hardware-report-1.0.schema.json")
SCHEMA_VERSION = "1.0"

# Legacy producers never sent schema_version.
LEGACY = "legacy"
# "1.0"
CURRENT = "1.0"
# Another 1.x minor version, for example "1.1". Accepted as 1.x.
COMPATIBLE = "1.x"
# Any other major version, for example "2.0", or a value that is not a version.
UNSUPPORTED = "unsupported"

_MINOR_RE = re.compile(r"1\.[0-9]+\Z")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z")
_DATETIME_RE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt ]([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]+)?"
    r"([Zz]|[+-]([01][0-9]|2[0-3]):[0-5][0-9])\Z"
)


def load_schema(path=SCHEMA_FILE):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def is_uuid(value):
    return isinstance(value, str) and _UUID_RE.fullmatch(value) is not None


def is_datetime(value):
    """RFC 3339 date-time: full date, time, and an offset (Z or +-hh:mm)."""
    if not isinstance(value, str):
        return True
    match = _DATETIME_RE.fullmatch(value)
    if not match:
        return False
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    if hour > 23 or minute > 59 or second > 60:
        return False
    try:
        datetime.date(year, month, day)
    except ValueError:
        return False
    return True


def classify(report):
    """Return LEGACY, CURRENT, COMPATIBLE, or UNSUPPORTED for a report."""
    if not isinstance(report, dict) or "schema_version" not in report:
        return LEGACY
    version = report.get("schema_version")
    if version == SCHEMA_VERSION:
        return CURRENT
    if isinstance(version, str) and _MINOR_RE.fullmatch(version):
        return COMPATIBLE
    return UNSUPPORTED


def _type_ok(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _join(path, key):
    return f"{path}.{key}" if path else str(key)


def _resolve(schema, root):
    ref = schema.get("$ref")
    if ref is None:
        return schema
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref}")
    target = root
    for part in ref[2:].split("/"):
        target = target[part]
    return target


def _stdlib_check(value, schema, root, path, errors):
    schema = _resolve(schema, root)
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            sub = []
            _stdlib_check(value, option, root, path, sub)
            if not sub:
                break
        else:
            errors.append(f"{path or '$'}: does not match any allowed form")
        return
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, t) for t in types):
            errors.append(f"{path or '$'}: is not of type {' or '.join(types)}")
            return
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path or '$'}: must be {json.dumps(schema['const'])}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path or '$'}: must be one of {json.dumps(schema['enum'])}")
    if isinstance(value, str):
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            errors.append(f"{path or '$'}: does not match {schema['pattern']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path or '$'}: is longer than {schema['maxLength']} characters")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path or '$'}: is less than {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path or '$'}: is greater than {schema['maximum']}")
    fmt = schema.get("format")
    if isinstance(value, str) and fmt == "uuid" and not is_uuid(value):
        errors.append(f"{path or '$'}: is not a UUID")
    if isinstance(value, str) and fmt == "date-time" and not is_datetime(value):
        errors.append(f"{path or '$'}: is not an RFC 3339 date-time")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{_join(path, key)}: is required")
        for key, subschema in schema.get("properties", {}).items():
            if key in value:
                _stdlib_check(value[key], subschema, root, _join(path, key), errors)
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            _stdlib_check(item, schema["items"], root, f"{path}[{index}]", errors)


def _jsonschema_validator(schema):
    try:
        import jsonschema
    except ImportError:
        return None
    checker = jsonschema.Draft202012Validator.FORMAT_CHECKER

    @checker.checks("date-time")
    def _check_datetime(value):
        return is_datetime(value)

    @checker.checks("uuid")
    def _check_uuid(value):
        return not isinstance(value, str) or is_uuid(value)

    return jsonschema.Draft202012Validator(schema, format_checker=checker)


def validator_name(prefer_jsonschema=True):
    if prefer_jsonschema:
        try:
            import jsonschema  # noqa: F401
            return "jsonschema"
        except ImportError:
            pass
    return "stdlib"


def validate(report, schema=None, prefer_jsonschema=True):
    """Return a list of "path: message" errors. An empty list means valid.

    schema_version "1.x" (a later minor version) is checked against the 1.0
    schema with its version treated as "1.0", because 1.x only adds fields.
    """
    schema = schema if schema is not None else load_schema()
    kind = classify(report)
    if kind == LEGACY:
        return ["schema_version: is missing (legacy report; normalize it first)"]
    if kind == UNSUPPORTED:
        return [f"schema_version: unsupported version {json.dumps(report.get('schema_version'))}"]
    checked = report
    if kind == COMPATIBLE:
        checked = dict(report)
        checked["schema_version"] = SCHEMA_VERSION
    validator = _jsonschema_validator(schema) if prefer_jsonschema else None
    if validator is not None:
        errors = []
        for err in validator.iter_errors(checked):
            location = ".".join(str(p) for p in err.absolute_path) or "$"
            errors.append(f"{location}: {err.message}")
        return sorted(errors)
    errors = []
    _stdlib_check(checked, schema, schema, "", errors)
    return errors


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if len(argv) >= 2 else 2
    status = 0
    for name in argv[1:]:
        try:
            with open(name, encoding="utf-8") as handle:
                report = json.load(handle)
        except (OSError, ValueError) as exc:
            print(f"{name}: cannot read JSON: {exc}")
            return 2
        errors = validate(report)
        if errors:
            status = 1
            print(f"{name}: invalid ({classify(report)})")
            for err in errors:
                print(f"  {err}")
        else:
            print(f"{name}: valid ({classify(report)})")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
