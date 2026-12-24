import pytest
from aiproviders.memory import ConversationAccessError, InMemoryStore


def test_in_memory_store_keeps_ordered_messages_for_the_owner():
    store = InMemoryStore()
    scope = {"owner_id": 7, "scope": "tenant-a"}
    conversation = store.create_conversation(scope=scope, title="Facture")
    store.append_message(
        conversation["id"],
        {"role": "user", "content": "hello"},
        scope=scope,
    )
    store.append_message(
        conversation["id"],
        {"role": "assistant", "content": "hi"},
        scope=scope,
    )

    messages = store.load_messages(conversation["id"], scope=scope)
    assert [item["sequence"] for item in messages] == [1, 2]
    assert messages[1]["content"] == "hi"
    assert store.load_messages(conversation["id"], after_seq=1, scope=scope)[0][
        "role"
    ] == ("assistant")


def test_in_memory_store_hides_another_owner_and_ownerless_scope():
    store = InMemoryStore()
    owner = {"owner_id": 1, "scope": ""}
    conversation = store.create_conversation(scope=owner)
    store.append_message(
        conversation["id"], {"role": "user", "content": "secret"}, scope=owner
    )

    with pytest.raises(ConversationAccessError):
        store.load_messages(conversation["id"], scope={"owner_id": 2, "scope": ""})
    with pytest.raises(ConversationAccessError):
        store.create_conversation(scope={"owner_id": None, "scope": ""})
    with pytest.raises(ConversationAccessError):
        store.get_conversation(
            conversation["id"], scope={"owner_id": 1, "scope": "other"}
        )
