"""Canonical JSON and content digests for immutable definitions."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from aiproviders.definitions.contracts import thaw_value


def canonical_json(payload: Any) -> str:
    return json.dumps(
        thaw_value(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def content_digest(payload: Any) -> str:
    encoded = canonical_json(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def canonical_bytes(payload: Any) -> bytes:
    return canonical_json(payload).encode("utf-8")
