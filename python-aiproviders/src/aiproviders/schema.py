"""Local JSON Schema checks for structured model output."""

from __future__ import annotations

import math
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from aiproviders.exceptions import InvalidStructuredResponseError

_ALLOWED_KEYWORDS = {
    "$anchor",
    "$comment",
    "$defs",
    "$dynamicAnchor",
    "$dynamicRef",
    "$id",
    "$ref",
    "$schema",
    "$vocabulary",
    "additionalProperties",
    "allOf",
    "anyOf",
    "const",
    "contains",
    "contentEncoding",
    "contentMediaType",
    "contentSchema",
    "default",
    "dependentRequired",
    "dependentSchemas",
    "deprecated",
    "description",
    "else",
    "enum",
    "examples",
    "exclusiveMaximum",
    "exclusiveMinimum",
    "format",
    "if",
    "items",
    "maxContains",
    "maximum",
    "maxItems",
    "maxLength",
    "maxProperties",
    "minContains",
    "minimum",
    "minItems",
    "minLength",
    "minProperties",
    "multipleOf",
    "not",
    "oneOf",
    "pattern",
    "patternProperties",
    "prefixItems",
    "properties",
    "propertyNames",
    "readOnly",
    "required",
    "then",
    "title",
    "type",
    "unevaluatedItems",
    "unevaluatedProperties",
    "uniqueItems",
    "writeOnly",
}


def validate_json_schema(instance: Any, schema: dict[str, Any] | None) -> None:
    """Raise InvalidStructuredResponseError when *instance* does not match *schema*."""
    if not schema:
        return
    _ensure_supported_schema(schema, "$")
    _ensure_finite_numbers(instance, "$")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise InvalidStructuredResponseError(
            f"Invalid JSON Schema: {exc.message}"
        ) from exc
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda item: list(item.path))
    if not errors:
        return
    error = errors[0]
    path = "$" + "".join(
        f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.path
    )
    keyword = error.validator
    if keyword == "maxLength":
        raise InvalidStructuredResponseError(
            f"{path}: string is longer than maxLength {error.validator_value}"
        )
    raise InvalidStructuredResponseError(f"{path}: {error.message}")


def _ensure_supported_schema(schema: Any, path: str) -> None:
    if isinstance(schema, bool) or schema is None:
        return
    if not isinstance(schema, dict):
        raise InvalidStructuredResponseError(f"{path}: schema must be an object")
    for key, value in schema.items():
        if key not in _ALLOWED_KEYWORDS:
            raise InvalidStructuredResponseError(
                f"{path}: unsupported schema keyword {key!r}"
            )
        if key in {"properties", "patternProperties", "dependentSchemas", "$defs"}:
            if isinstance(value, dict):
                for child_name, child in value.items():
                    _ensure_supported_schema(child, f"{path}.{child_name}")
        elif key in {
            "items",
            "additionalProperties",
            "unevaluatedProperties",
            "contains",
            "propertyNames",
            "not",
            "if",
            "then",
            "else",
            "contentSchema",
        }:
            _ensure_supported_schema(value, f"{path}.{key}")
        elif key in {"allOf", "anyOf", "oneOf", "prefixItems"} and isinstance(
            value, list
        ):
            for index, child in enumerate(value):
                _ensure_supported_schema(child, f"{path}.{key}[{index}]")
        elif key == "$ref" and isinstance(value, str) and not value.startswith("#"):
            raise InvalidStructuredResponseError(
                f"{path}: remote schema references are not allowed"
            )


def _ensure_finite_numbers(instance: Any, path: str) -> None:
    if isinstance(instance, float) and not math.isfinite(instance):
        raise InvalidStructuredResponseError(f"{path}: number must be finite")
    if isinstance(instance, dict):
        for key, value in instance.items():
            _ensure_finite_numbers(value, f"{path}.{key}")
    elif isinstance(instance, list):
        for index, value in enumerate(instance):
            _ensure_finite_numbers(value, f"{path}[{index}]")
