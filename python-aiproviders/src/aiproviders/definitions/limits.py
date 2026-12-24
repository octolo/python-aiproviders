"""Documented bounds for definition documents and nested schemas."""

SCHEMA_VERSION = 1
SLUG_PATTERN = r"^[a-z][a-z0-9_]{0,62}$"
MAX_NAME_CHARS = 150
MAX_DESCRIPTION_CHARS = 500
MAX_INSTRUCTION_CHARS = 4000
MAX_INSTRUCTIONS_BYTES = 32 * 1024
MAX_SKILLS_PER_ROLE = 100
MAX_SKILLS_PER_PROFILE = 100
MAX_STEPS_PER_SKILL = 32
MAX_METADATA_BYTES = 4096
MAX_DEFINITION_BYTES = 256 * 1024
MAX_SCHEMA_BYTES = 32 * 1024
MAX_SCHEMA_DEPTH = 16
MAX_BUNDLE_BYTES = 1024 * 1024
MAX_BUNDLE_DEFINITIONS = 200
BUILTIN_NAMESPACE = "builtin"
DEFAULT_NAMESPACE = "default"

BUSINESS_ACTIONS = frozenset(
    {
        "action",
        "analyze",
        "chat",
        "classify",
        "detect",
        "enhance",
        "extract",
        "generate",
        "optimize",
        "summarize",
        "translate",
        "validate",
        "verify",
    }
)
CONTROL_ACTIONS = frozenset({"planner", "skill_selector", "conversation_summary"})
KNOWN_FORMATS = frozenset({"json", "text", "html", "xml", "csv"})
KNOWN_TIERS = frozenset({"light", "balanced", "heavy"})
KNOWN_ROUTE_KEYS = BUSINESS_ACTIONS | CONTROL_ACTIONS
