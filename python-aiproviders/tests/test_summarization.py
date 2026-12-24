from aiproviders.summarization import (
    ContextPolicy,
    compaction_slice,
    pack_context,
    parse_summary_payload,
    recent_suffix,
    render_summary_content,
    summary_covers_without_gap,
)


def _messages(count: int) -> list[dict]:
    items = []
    for index in range(1, count + 1):
        role = "user" if index % 2 else "assistant"
        items.append(
            {
                "sequence": index,
                "role": role,
                "content": f"message {index} " + ("x" * 80),
                "status": "complete",
            }
        )
    return items


def test_recent_suffix_keeps_complete_turns():
    recent = recent_suffix(_messages(10), min_recent=3)
    assert recent[0]["role"] == "user"
    assert recent[-1]["sequence"] == 10


def test_pack_context_uses_summary_and_recent_suffix_only():
    messages = _messages(12)
    packed = pack_context(
        messages,
        instruction="continue",
        summary={
            "covered_from_seq": 1,
            "covered_through_seq": 6,
            "content": "Objective: keep Ada's invoice id INV-9",
        },
        policy=ContextPolicy(min_recent_messages=4, context_window=400, threshold=0.1),
    )
    sequences = [
        item["content"]
        for item in packed.conversation
        if item["content"].startswith("message ")
    ]
    assert packed.conversation[0]["content"].startswith("[conversation summary")
    assert all("message 1 " not in text for text in sequences)
    assert any("INV-9" in packed.conversation[0]["content"] for _ in [0])
    slice_messages = compaction_slice(messages, packed)
    assert slice_messages
    assert slice_messages[0]["sequence"] == 7
    assert slice_messages[-1]["sequence"] < packed.recent_from_seq


def test_summary_payload_keeps_facts_and_coverage_without_gap():
    payload = parse_summary_payload(
        {
            "objective": "Track invoice INV-9",
            "facts": ["Customer is Ada", "Invoice INV-9 is unpaid"],
            "decisions": ["Use provider scaleway"],
            "open_tasks": ["Send the receipt"],
        }
    )
    rendered = render_summary_content(payload)
    assert "INV-9" in rendered
    assert "Ada" in rendered
    assert summary_covers_without_gap(0, 1, 6)
    assert summary_covers_without_gap(6, 1, 10)
    assert not summary_covers_without_gap(6, 8, 10)
