## Project Purpose

**django-aiproviders** integrates the `aiproviders` library into Django.

### Core Functionality

1. **Virtual provider catalog** through `AIProviderModel` (`managed=False`)
2. **Admin** for providers and optional `Handle` traces
3. **Staff-only prompt UI**:
   - HTML prompt page
   - JSON prompt endpoint used by the admin widget
   - Assistant demo page

### Architecture

- `AIProviderModel` uses django-providerkit / virtualqueryset
- Prompt views call `aiproviders.helpers.prompt`
- The admin widget is loaded from `templates/admin/base_site.html`

### Use Cases

- Inspect configured AI providers in Django admin
- Run a staff-only prompt against OpenAI or Scaleway
- Fill admin inputs with the assistant widget
