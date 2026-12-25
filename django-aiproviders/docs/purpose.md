## Project Purpose

**django-aiproviders** integrates the `aiproviders` library into Django.

### Core Functionality

1. **Virtual provider catalog** through `AIProviderModel` (`managed=False`)
2. **Admin** for providers, Handle traces, roles, skills, and profiles
3. **Staff-only prompt UI**:
   - HTML prompt page
   - JSON prompt endpoint used by the admin widget
   - Assistant demo page
4. **Durable conversations** with owner isolation, summaries, and pinned profiles

### Architecture

- `AIProviderModel` uses django-providerkit / virtualqueryset
- Prompt views call `aiproviders.helpers.prompt`
- Conversation views call `ConversationService`
- `DjangoRegistry` serves published role, skill, and profile revisions
- The admin widget is loaded from `templates/admin/base_site.html`

### Use Cases

- Inspect configured AI providers in Django admin
- Run a staff-only prompt against OpenAI or Scaleway
- Keep a staff conversation with a pinned assistant profile
- Fill admin inputs with the assistant widget
