"""Configuration, caching, and metadata storage modules for `irides_core`."""

from .cache_manager import CacheManager, NullCacheManager, hash_auth_context
from .config_service import ConfigService
from .configurations import (
    SUPPORTED_CONNECTOR_TYPES,
    SUPPORTED_ENV_KEYS,
    discover_config_file,
    ensure_dotenv_loaded,
    get_db_configurations,
    get_env_variables,
    get_target_configurations,
    is_secret_key,
    is_supported_env_key,
    load_file_configurations,
    mask_configurations,
    remove_target_configuration,
    save_target_configuration,
    set_env_variable,
    unset_env_variable,
)
from .storage import (
    AmbiguousMetadataError,
    BaseMetadataStore,
    CorruptedMetadataError,
    FileMetadataStore,
    MetadataStorageError,
    build_metadata_key,
    get_metadata_store,
)

__all__ = [
    "AmbiguousMetadataError",
    "BaseMetadataStore",
    "CacheManager",
    "ConfigService",
    "CorruptedMetadataError",
    "FileMetadataStore",
    "MetadataStorageError",
    "NullCacheManager",
    "SUPPORTED_CONNECTOR_TYPES",
    "SUPPORTED_ENV_KEYS",
    "build_metadata_key",
    "discover_config_file",
    "ensure_dotenv_loaded",
    "get_db_configurations",
    "get_env_variables",
    "get_metadata_store",
    "get_target_configurations",
    "hash_auth_context",
    "is_secret_key",
    "is_supported_env_key",
    "load_file_configurations",
    "mask_configurations",
    "remove_target_configuration",
    "save_target_configuration",
    "set_env_variable",
    "unset_env_variable",
]
