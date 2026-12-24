import time

import pytest
from aiproviders.exceptions import InvalidStructuredResponseError
from aiproviders.summarization import (
    ContextPolicy,
    pack_context,
    parse_summary_payload,
    render_summary_content,
)

CORPUS = [
    {
        "sequence": 1,
        "role": "user",
        "content": "Invoice INV-9 for Ada is unpaid. Do not contact the customer.",
        "status": "complete",
    },
    {
        "sequence": 2,
        "role": "assistant",
        "content": "Noted: INV-9 is unpaid and the customer must not be contacted.",
        "status": "complete",
    },
    {
        "sequence": 3,
        "role": "user",
        "content": "The due date is 12 January. Keep the receipt task open.",
        "status": "complete",
    },
    {
        "sequence": 4,
        "role": "assistant",
        "content": "Due date recorded. Receipt is still open.",
        "status": "complete",
    },
    {
        "sequence": 5,
        "role": "user",
        "content": "What is still open?",
        "status": "complete",
    },
    {
        "sequence": 6,
        "role": "assistant",
        "content": "The receipt still needs to be sent.",
        "status": "complete",
    },
]


def test_compacted_context_keeps_controlled_facts():
    payload = parse_summary_payload(
        {
            "objective": "Track invoice INV-9",
            "facts": [
                "Invoice INV-9 for Ada is unpaid",
                "Do not contact the customer",
                "Due date is 12 January",
            ],
            "decisions": ["Do not contact the customer"],
            "open_tasks": ["Send the receipt"],
        }
    )
    summary = {
        "covered_from_seq": 1,
        "covered_through_seq": 4,
        "content": render_summary_content(payload),
    }
    packed = pack_context(
        CORPUS,
        instruction="What is still open?",
        summary=summary,
        policy=ContextPolicy(
            min_recent_messages=2, context_window=400, system_tokens=16
        ),
    )
    blob = " ".join(item["content"] for item in packed.conversation)
    assert "INV-9" in blob
    assert "Do not contact the customer" in blob
    assert "receipt" in blob.lower()
    assert packed.conversation[0]["content"].startswith("[conversation summary")
    assert all(
        "Invoice INV-9 for Ada is unpaid. Do not contact" not in item["content"]
        for item in packed.conversation[1:]
    )


def test_facts_survive_two_compact_packs():
    first_payload = parse_summary_payload(
        {
            "objective": "Track invoice INV-9",
            "facts": ["Invoice INV-9 for Ada is unpaid", "Do not contact the customer"],
            "decisions": ["Do not contact the customer"],
            "open_tasks": ["Send the receipt"],
        }
    )
    first_summary = {
        "covered_from_seq": 1,
        "covered_through_seq": 2,
        "content": render_summary_content(first_payload),
    }
    policy = ContextPolicy(
        min_recent_messages=2, context_window=400, system_tokens=16, threshold=0.1
    )
    first_pack = pack_context(
        CORPUS,
        instruction="continue",
        summary=first_summary,
        policy=policy,
    )
    second_payload = parse_summary_payload(
        {
            "objective": first_payload["objective"],
            "facts": first_payload["facts"] + ["Due date is 12 January"],
            "decisions": first_payload["decisions"],
            "open_tasks": first_payload["open_tasks"],
        }
    )
    second_summary = {
        "covered_from_seq": 1,
        "covered_through_seq": 4,
        "content": render_summary_content(second_payload),
    }
    second_pack = pack_context(
        CORPUS,
        instruction="What is still open?",
        summary=second_summary,
        policy=policy,
    )
    blob = " ".join(item["content"] for item in second_pack.conversation)
    assert "INV-9" in blob
    assert "Do not contact the customer" in blob
    assert "12 January" in blob
    assert "INV-9" in " ".join(item["content"] for item in first_pack.conversation)

    padded = []
    for item in CORPUS:
        content = item["content"]
        if item["sequence"] <= 4:
            content = f"{content} {'context ' * 40}"
        padded.append({**item, "content": content})
    started = time.perf_counter()
    baseline = pack_context(
        padded,
        instruction="What is still open?",
        policy=policy,
    )
    compacted = pack_context(
        padded,
        instruction="What is still open?",
        summary=second_summary,
        policy=policy,
    )
    elapsed = time.perf_counter() - started
    assert compacted.estimated_tokens < baseline.estimated_tokens
    assert elapsed < 1

    with pytest.raises(InvalidStructuredResponseError):
        parse_summary_payload({"facts": []})
    parse_summary_payload(
        {
            "objective": "Track invoice INV-9",
            "facts": ["Invoice INV-9 for Ada is unpaid"],
            "decisions": [],
            "open_tasks": [],
        }
    )
