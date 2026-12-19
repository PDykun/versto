"""Публичный SDK для авторов локальных плагинов Versto (каталоги и метаданные)."""

from __future__ import annotations

from core.metadata_models import (
    BookMetadataCandidate,
    MetadataProviderConfigField,
    MetadataProviderDescriptor,
)
from core.metadata_providers import MetadataProvider
from core.online_libraries.base import (
    AuthRequiredError,
    DrmRestrictedError,
    OnlineLibraryError,
    OnlineLibraryProvider,
)
from core.online_libraries.models import (
    AUTH_BASIC,
    AUTH_BEARER,
    AUTH_NONE,
    AUTH_WEB_SESSION,
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    LibraryProviderDescriptor,
    LibrarySourceConfig,
    ProviderConfigField,
    RemoteBook,
    SyncResult,
)
from core.plugins.context import PluginContext, PluginPermissionError
from core.plugins.manifest import (
    CAPABILITY_CATALOG,
    CAPABILITY_METADATA,
    PERMISSION_NETWORK,
    PERMISSION_PRIVATE_NETWORK,
    PERMISSION_SECRETS,
    PLUGIN_API_VERSION,
)

__all__ = [
    "AUTH_BASIC",
    "AUTH_BEARER",
    "AUTH_NONE",
    "AUTH_WEB_SESSION",
    "CAPABILITY_CATALOG",
    "CAPABILITY_METADATA",
    "MEDIA_TYPE_AUDIO",
    "MEDIA_TYPE_COMIC",
    "MEDIA_TYPE_TEXT",
    "PERMISSION_NETWORK",
    "PERMISSION_PRIVATE_NETWORK",
    "PERMISSION_SECRETS",
    "PLUGIN_API_VERSION",
    "AuthRequiredError",
    "BookMetadataCandidate",
    "DrmRestrictedError",
    "LibraryProviderDescriptor",
    "LibrarySourceConfig",
    "MetadataProvider",
    "MetadataProviderConfigField",
    "MetadataProviderDescriptor",
    "OnlineLibraryError",
    "OnlineLibraryProvider",
    "PluginContext",
    "PluginPermissionError",
    "ProviderConfigField",
    "RemoteBook",
    "SyncResult",
]
