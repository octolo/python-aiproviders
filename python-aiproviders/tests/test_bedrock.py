import os

from aiproviders.providers.bedrock import BedrockProvider


def test_bedrock_api_key_does_not_mutate_process_environment(monkeypatch):
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
    first = BedrockProvider()
    second = BedrockProvider()
    first.configure({"API_KEY": "key-one", "REGION": "us-east-1"})
    second.configure({"API_KEY": "key-two", "REGION": "eu-west-1"})

    first_kwargs = first._client_kwargs()
    second_kwargs = second._client_kwargs()

    assert "AWS_BEARER_TOKEN_BEDROCK" not in os.environ
    assert first_kwargs["region_name"] == "us-east-1"
    assert second_kwargs["region_name"] == "eu-west-1"
    assert first._api_key_value() == "key-one"
    assert second._api_key_value() == "key-two"


def test_bedrock_client_cache_rebuilds_when_identity_changes(monkeypatch):
    provider = BedrockProvider()
    provider.configure({"API_KEY": "key-one", "REGION": "us-east-1"})
    created: list[dict[str, object]] = []

    class FakeBoto3:
        def client(self, service, **kwargs):
            created.append({"service": service, **kwargs})
            return {"service": service, "n": len(created)}

    monkeypatch.setattr(
        provider,
        "_create_client",
        lambda service: FakeBoto3().client(service, region_name=provider._region()),
    )

    first = provider._client("bedrock-runtime")
    again = provider._client("bedrock-runtime")
    provider.configure({"API_KEY": "key-two", "REGION": "us-east-1"})
    rebuilt = provider._client("bedrock-runtime")

    assert first is again
    assert rebuilt is not first
    assert len(created) == 2
