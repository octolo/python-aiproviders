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
