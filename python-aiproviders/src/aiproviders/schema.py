"""Local JSON Schema checks for structured model output."""

from __future__ import annotations

from typing import Any

from aiproviders.exceptions import InvalidStructuredResponseError


def validate_json_schema(instance: Any, schema: dict[str, Any] | None) -> None:
    """Raise InvalidStructuredResponseError when *instance* does not match *schema*."""
    if not schema:
        return
    _validate(instance, schema, "$")


def _validate(instance: Any, schema: dict[str, Any], path: str) -> None:
    expected = schema.get("type")
    if expected is not None and not _matches_type(instance, expected):
        raise InvalidStructuredResponseError(
            f"{path}: expected type {expected}, got {_type_name(instance)}"
        )

    if "enum" in schema and instance not in schema["enum"]:
        raise InvalidStructuredResponseError(
            f"{path}: {instance!r} is not one of {schema['enum']!r}"
        )

    if isinstance(instance, dict):
        _validate_object(instance, schema, path)
    elif isinstance(instance, list) and "items" in schema:
        item_schema = schema["items"]
        if isinstance(item_schema, dict):
            for index, item in enumerate(instance):
                _validate(item, item_schema, f"{path}[{index}]")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and instance < minimum:
            raise InvalidStructuredResponseError(
                f"{path}: {instance} is less than minimum {minimum}"
            )
        if maximum is not None and instance > maximum:
            raise InvalidStructuredResponseError(
                f"{path}: {instance} is greater than maximum {maximum}"
            )

    min_length = schema.get("minLength")
    if (
        isinstance(instance, str)
        and min_length is not None
        and len(instance) < min_length
    ):
        raise InvalidStructuredResponseError(
            f"{path}: string is shorter than minLength {min_length}"
        )


def _validate_object(
    instance: dict[str, Any], schema: dict[str, Any], path: str
) -> None:
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    for key in required:
        if key not in instance:
            raise InvalidStructuredResponseError(
                f"{path}: missing required property {key!r}"
            )

    additional = schema.get("additionalProperties", True)
    for key, value in instance.items():
        child = f"{path}.{key}"
        if key in properties:
            prop_schema = properties[key]
            if isinstance(prop_schema, dict):
                _validate(value, prop_schema, child)
            continue
        if additional is False:
            raise InvalidStructuredResponseError(f"{path}: unexpected property {key!r}")
        if isinstance(additional, dict):
            _validate(value, additional, child)


def _matches_type(instance: Any, expected: Any) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    return any(_matches_one_type(instance, name) for name in names)


def _matches_one_type(instance: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(instance, dict)
    if expected == "array":
        return isinstance(instance, list)
    if expected == "string":
        return isinstance(instance, str)
    if expected == "boolean":
        return isinstance(instance, bool)
    if expected == "null":
        return instance is None
    if expected == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if expected == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    return True


def _type_name(instance: Any) -> str:
    if instance is None:
        return "null"
    if isinstance(instance, bool):
        return "boolean"
    if isinstance(instance, dict):
        return "object"
    if isinstance(instance, list):
        return "array"
    if isinstance(instance, str):
        return "string"
    if isinstance(instance, int):
        return "integer"
    if isinstance(instance, float):
        return "number"
    return type(instance).__name__
