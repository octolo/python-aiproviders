from aiproviders.providers.scaleway import ScalewayProvider


def test_json_assets_are_packaged_next_to_providers():
    provider = ScalewayProvider()
    action = provider.get_action("planner")
    schema = provider.get_schema("classify")
    combined = provider.get_combined_schema("generate", "json")
    fmt = provider.get_output_type("json")

    assert "system" in action
    assert "classify" in schema["properties"]
    assert "content" in combined["properties"]
    assert fmt["id"] == "json"


def test_get_schema_accepts_short_and_suffixed_names():
    provider = ScalewayProvider()
    assert provider.get_schema("classify") == provider.get_schema("classify.schema")
    assert provider.get_schema("planner")["required"] == [
        "intent",
        "format",
        "confidence",
    ]


def test_classify_loads_schema_before_calling_the_model(monkeypatch):
    provider = ScalewayProvider()
    captured = {}

    def fake_chat(name, schema=None, **kwargs):
        captured["name"] = name
        captured["schema"] = schema
        return {"classify": "chat", "confidence": 0.9}

    monkeypatch.setattr(provider, "_chat_completion", fake_chat)
    result = provider._classify(instruction="hello", labels=["chat", "generate"])

    assert captured["name"] == "classify"
    assert captured["schema"]["properties"]["classify"]["enum"] == ["chat", "generate"]
    assert result["classify"] == "chat"
    assert result["confidence"] == 0.9
