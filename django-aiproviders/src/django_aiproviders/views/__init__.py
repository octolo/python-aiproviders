"""Views for django_aiproviders."""

from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie

from .prompt import prompt


@staff_member_required
def widget(request):
    """Return widget HTML fragment for AJAX."""
    return render(request, "aiproviders/widget.html")


@staff_member_required
@ensure_csrf_cookie
def assistant(request):
    """Test page for the widget (inputs + text area to trigger the icon)."""
    return render(request, "aiproviders/assistant.html")


__all__ = ["assistant", "prompt", "widget"]
