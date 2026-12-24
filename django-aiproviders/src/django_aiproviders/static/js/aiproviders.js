var data_ignore = "data-aiproviders-ignore";
var WIDGET_CONTEXT_FIELDS = ["name", "id", "placeholder", "type", "label"];
var skipped_input_types = {
    password: true,
    hidden: true,
    checkbox: true,
    radio: true,
    file: true,
    submit: true,
    button: true,
    reset: true,
    image: true,
};

function iconUrl() {
    return window.AIPROVIDERS_ICON_URL || "/static/img/ai-icon.svg";
}

function escapeHtml(value) {
    return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

var CONVERSATION_STORAGE_KEY = "aiproviders_conversation_id";

function conversationUrl(conversationId, suffix) {
    const base = window.AIPROVIDERS_CONVERSATIONS_URL || "";
    if (!base) return "";
    if (!conversationId) return base;
    return base.replace(/\/?$/, "/") + conversationId + "/" + (suffix || "");
}

function loadConversationMessages(conversationId) {
    const collected = [];
    function page(afterSeq) {
        const params = new URLSearchParams({ limit: "50" });
        if (afterSeq) params.set("after_seq", String(afterSeq));
        return fetch(conversationUrl(conversationId, "messages/") + "?" + params.toString(), {
            credentials: "same-origin",
        }).then(function (response) {
            return response.ok ? response.json() : { messages: [] };
        }).then(function (data) {
            const batch = data.messages || [];
            collected.push.apply(collected, batch);
            if (batch.length === 50 && data.next_after_seq) {
                return page(data.next_after_seq);
            }
            return collected;
        });
    }
    return page(0);
}

function csrfHeaders() {
    const csrfEl = document.querySelector("[name=csrfmiddlewaretoken]");
    const csrf = (csrfEl && csrfEl.value) || (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
    return { "Content-Type": "application/json", "X-CSRFToken": csrf };
}

function renderHistory(overlay, messages) {
    const historyEl = overlay.querySelector(".aiproviders-widget-history");
    if (!historyEl) return;
    historyEl.innerHTML = (messages || []).map(function (item) {
        return "<div class=\"aiproviders-widget-history-item\"><strong>" + escapeHtml(item.role) + "</strong>: " + escapeHtml(item.content || "") + "</div>";
    }).join("");
}

function closeWidget() {
    const overlay = document.getElementById("aiproviders-widget-overlay");
    if (overlay) {
        overlay.remove();
        document.removeEventListener("keydown", handleWidgetEsc);
    }
}

function handleWidgetEsc(e) {
    if (e.key === "Escape") closeWidget();
}

function isSensitiveInput(inputEl) {
    if (!inputEl || !(inputEl instanceof HTMLElement)) return true;
    if (inputEl.hasAttribute(data_ignore)) return true;
    const type = (inputEl.getAttribute("type") || "").toLowerCase();
    return Boolean(skipped_input_types[type]);
}

function getInputContext(inputEl) {
    if (!inputEl || !(inputEl instanceof HTMLElement) || isSensitiveInput(inputEl)) return {};
    const labelEl = inputEl.id ? document.querySelector('label[for="' + CSS.escape(inputEl.id) + '"]') : null;
    const raw = {
        name: inputEl.getAttribute("name") || undefined,
        id: inputEl.id || undefined,
        placeholder: inputEl.getAttribute("placeholder") || undefined,
        type: (inputEl.getAttribute("type") || inputEl.tagName.toLowerCase()) || undefined,
        label: (labelEl && labelEl.textContent) ? labelEl.textContent.trim() : undefined,
    };
    const context = {};
    WIDGET_CONTEXT_FIELDS.forEach(function (field) {
        if (raw[field]) context[field] = raw[field];
    });
    return context;
}

function showWidget(iconEl, inputEl) {
    const url = window.AIPROVIDERS_WIDGET_URL;
    if (!url) return;
    const existing = document.getElementById("aiproviders-widget-overlay");
    if (existing) {
        closeWidget();
        return;
    }
    fetch(url, { credentials: "same-origin" })
        .then(r => r.text())
        .then(html => {
            const overlay = document.createElement("div");
            overlay.id = "aiproviders-widget-overlay";
            overlay.className = "aiproviders-widget-overlay";
            overlay.innerHTML = '<div class="aiproviders-widget-container aiproviders-widget-container--focus">' + html + "</div>";
            overlay.addEventListener("click", function (e) {
                if (e.target === overlay) closeWidget();
            });
            document.addEventListener("keydown", handleWidgetEsc);
            document.body.appendChild(overlay);
            const textarea = overlay.querySelector("#aiproviders-widget-textarea");
            if (textarea) textarea.focus();
            const form = overlay.querySelector(".aiproviders-widget-form");
            let conversationId = sessionStorage.getItem(CONVERSATION_STORAGE_KEY) || "";
            let turnCount = 0;
            let sending = false;
            const compareMode = Boolean(window.AIPROVIDERS_COMPARE_MODE);
            const inputContext = inputEl ? getInputContext(inputEl) : {};
            if (conversationId) {
                loadConversationMessages(conversationId)
                    .then(function (messages) {
                        renderHistory(overlay, messages);
                        turnCount = messages.filter(function (item) { return item.role === "assistant"; }).length;
                    })
                    .catch(function () {});
            }
            if (form) {
                form.addEventListener("submit", function (e) {
                    e.preventDefault();
                    const q = (form.querySelector('[name="q"]') || textarea).value.trim();
                    if (!q || sending) return;
                    sending = true;
                    const submitBtn = form.querySelector("button[type=submit]");
                    if (submitBtn) submitBtn.disabled = true;
                    const responseEl = overlay.querySelector(".aiproviders-widget-response");
                    responseEl.textContent = "...";
                    const headers = csrfHeaders();
                    const ensureConversation = conversationId
                        ? Promise.resolve(conversationId)
                        : fetch(conversationUrl(), {
                            method: "POST",
                            body: JSON.stringify({ title: "" }),
                            headers: headers,
                            credentials: "same-origin",
                        }).then(r => r.json()).then(function (data) {
                            conversationId = data.id || "";
                            if (conversationId) sessionStorage.setItem(CONVERSATION_STORAGE_KEY, conversationId);
                            return conversationId;
                        });
                    ensureConversation
                        .then(function (id) {
                            if (!id) throw new Error("conversation");
                            return fetch(conversationUrl(id, "messages/"), {
                                method: "POST",
                                body: JSON.stringify({
                                    content: q,
                                    request_id: String(Date.now()) + "-" + Math.random().toString(16).slice(2),
                                    first: !compareMode,
                                    compare: compareMode,
                                    context: inputContext,
                                }),
                                headers: headers,
                                credentials: "same-origin",
                            });
                        })
                        .then(r => r.json())
                        .then(data => {
                            const r = data || {};
                            turnCount += 1;
                            let html = "<div class=\"aiproviders-widget-result\">";
                            if (r.error) {
                                html += "<div class=\"aiproviders-widget-error\">" + escapeHtml(r.error) + "</div>";
                            } else if (r.content) {
                                html += "<div class=\"aiproviders-widget-content\">" + escapeHtml(r.content).replace(/\n/g, "<br>") + "</div>";
                                if (r.usage) {
                                    html += "<div class=\"aiproviders-widget-usage\">" + escapeHtml(r.usage.input_tokens || 0) + " in / " + escapeHtml(r.usage.output_tokens || 0) + " out</div>";
                                }
                            }
                            html += "</div>";
                            responseEl.innerHTML = html;
                            if (conversationId) {
                                loadConversationMessages(conversationId)
                                    .then(function (messages) { renderHistory(overlay, messages); });
                            }
                            if (textarea && !r.error) textarea.value = "";
                            sending = false;
                            if (submitBtn) submitBtn.disabled = false;
                            if (inputEl && r.content && !r.error && !isSensitiveInput(inputEl)) {
                                let target = inputEl;
                                if (!document.body.contains(inputEl)) {
                                    if (inputEl.id) target = document.getElementById(inputEl.id);
                                    else if (inputEl.name && inputEl.form) target = inputEl.form.querySelector('[name="' + CSS.escape(inputEl.name) + '"]') || inputEl;
                                    if (!target || !document.body.contains(target)) return;
                                }
                                const text = (r.content || "").toString();
                                if (turnCount === 1) {
                                    const start = target.selectionStart != null ? target.selectionStart : target.value.length;
                                    const end = target.selectionEnd != null ? target.selectionEnd : start;
                                    target.value = target.value.slice(0, start) + text + target.value.slice(end);
                                    const newPos = start + text.length;
                                    target.setSelectionRange(newPos, newPos);
                                } else {
                                    target.value = text;
                                    target.setSelectionRange(text.length, text.length);
                                }
                                target.dispatchEvent(new Event("input", { bubbles: true }));
                            }
                        })
                        .catch(() => {
                            responseEl.textContent = "Erreur";
                            sending = false;
                            if (submitBtn) submitBtn.disabled = false;
                        });
                });
            }
        });
}

function listenAllInputHover() {
    const inputs = document.querySelectorAll(`input:not([${data_ignore}]), textarea:not([${data_ignore}])`);

    inputs.forEach(input => {
        if (isSensitiveInput(input)) return;

        input.addEventListener("mouseenter", () => {
            if (input.parentElement && input.parentElement.querySelector(".aiproviders-icon")) return;
            const img = document.createElement("img");
            img.src = iconUrl();
            img.style.width = "25px";
            img.style.height = "25px";
            img.style.opacity = "1";
            img.style.position = "sticky";
            img.style.marginLeft = "-30px";
            img.style.marginTop = "5px";
            img.style.cursor = "pointer";
            img.className = "aiproviders-icon";
            input.insertAdjacentElement("afterend", img);
            img.addEventListener("click", (e) => {
                e.preventDefault();
                showWidget(img, input);
            });
        });

        input.addEventListener("mouseleave", () => {
            const img = input.parentElement && input.parentElement.querySelector(".aiproviders-icon");
            if (!img) return;
            const timeoutId = setTimeout(() => img.remove(), 200);
            const cancelRemove = () => clearTimeout(timeoutId);
            img.addEventListener("mouseenter", cancelRemove, { once: true });
            img.addEventListener("mouseleave", () => img.remove(), { once: true });
        });
    });
}

document.addEventListener("DOMContentLoaded", function () {
    listenAllInputHover();
});
