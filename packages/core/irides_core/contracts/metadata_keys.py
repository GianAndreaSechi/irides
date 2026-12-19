"""Single source of truth for system-managed keys of stored table metadata records."""

AI_STATUS_KEYS = frozenset({"ai_generation_status", "ai_generation_error"})

IDENTITY_KEYS = frozenset(
    {
        "metadata_key",
        "config_name",
        "instance_name",
        "schema_name",
        "table_name",
        "updated_at",
    }
)

# Keys written by the system on every save; never carried forward as human "custom" fields.
SYSTEM_KEYS = frozenset(
    IDENTITY_KEYS | {"schema_description", "ai_documentation"} | AI_STATUS_KEYS
)

# Keys that `metadata update` must not overwrite.
PROTECTED_KEYS = frozenset(IDENTITY_KEYS | AI_STATUS_KEYS)

# Keys rendered elsewhere / with dedicated sections in Markdown exports.
KNOWN_EXPORT_KEYS = frozenset(
    SYSTEM_KEYS
    | {
        "owner",
        "tags",
        "status",
        "notes",
        "classification",
        "data_classification",
        "enrichment",
    }
)
