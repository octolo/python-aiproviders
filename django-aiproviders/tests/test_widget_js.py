from pathlib import Path

JS_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "django_aiproviders"
    / "static"
    / "js"
    / "aiproviders.js"
)


def test_widget_js_escapes_errors_and_skips_passwords():
    source = JS_PATH.read_text(encoding="utf-8")
    assert "escapeHtml(r.error)" in source
    assert "password: true" in source
    assert "isSensitiveInput" in source
    assert 'r.error + "</div>"' not in source
    assert "WIDGET_CONTEXT_FIELDS" in source
    assert "value: inputEl.value" not in source
    assert "AIPROVIDERS_CONVERSATIONS_URL" in source
    assert "sessionStorage" in source
    assert "conversation: conversation" not in source
    assert "AIPROVIDERS_COMPARE_MODE" in source
    assert "first: !compareMode" in source
    assert "sending = true" in source
    assert "AIPROVIDERS_PROFILES_URL" in source
    assert "fillProfileControls(inline, profiles, null)" in source
    assert "assistant_profile" in source
    assert "skill_input" in source
    assert "requires_input" in source
    assert 'method: "PATCH"' in source
    assert "localStorage" not in source
