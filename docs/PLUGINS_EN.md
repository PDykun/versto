# 🔌 Versto External Plugins — Developer Guide (Plugin API v1)

Versto supports local Python plugins for connecting external **catalog sources** (such as RoyalRoad, Hardcover, or custom OPDS/Calibre adapters) and **metadata providers** without modifying the main repository.

Working reference plugins are included in the repository:
- `examples/plugins/sample_catalog/` — catalog provider (`OnlineLibraryProvider`)
- `examples/plugins/sample_metadata/` — metadata provider (`MetadataProvider`)

---

## 1. Architecture & Constraints

- **`plugin_*` namespace:** every provider registered by an external plugin (`provider_type` for catalogs and `provider_id` for metadata) must match `^plugin_[a-z0-9_]{2,40}$`. Overriding or unregistering built-in providers is prohibited.
- **GUI isolation:** plugins execute on background worker threads and interact only with the pure `core/` layer. Importing `PyQt6` inside plugins is forbidden.
- **Studio mode UI:** the **Settings → AI & Plugins → External Plugins** section is shown in **Studio** UI mode (`studio_only=True`). It lets users install a plugin from a ZIP archive, enable/disable or uninstall plugins, reload all plugins, and open the plugins folder.
- **Storage layout:** plugins live in `<versto_data_dir>/plugins/<plugin_id>/`. Each plugin also gets an isolated persistent data directory at `<versto_data_dir>/plugin_data/<plugin_id>/` (`ctx.data_dir`).

---

## 2. Directory Layout & `plugin.json` Manifest

Minimal directory (or ZIP archive) layout:

```text
my_catalog/
├── plugin.json
└── plugin.py
```

### `plugin.json` Schema

Maximum manifest file size is **64 KB** (`MAX_MANIFEST_BYTES = 65536`).

| Field | Required | Type / Format | Description |
| :--- | :---: | :--- | :--- |
| `id` | Yes | `^[a-z0-9_]{2,40}$` | Unique plugin identifier |
| `name` | Yes | string (1..80) | Human-readable display name |
| `version` | Yes | string (1..32) | Plugin version (e.g. `"1.0.0"`) |
| `api_version` | Yes | integer (`1`) | Plugin API version (currently `1`) |
| `entry` | Yes | relative `.py` path | Entry module inside the plugin directory (no `..` or symlinks) |
| `capabilities` | Yes | list | Non-empty list: `"catalog"`, `"metadata"`, or both |
| `permissions` | No | list | Optional permissions: `"network"`, `"private_network"`, `"secrets"` |
| `allowed_hosts` | No | list of strings | Hostname allowlist (`^[a-z0-9.-]{1,253}$`) for HTTP requests |
| `author` | No | string (≤ 120) | Plugin author |
| `description` | No | string (≤ 500) | Short description |
| `homepage` | No | string | Project or documentation homepage |
| `min_versto_version` | No | string | Minimum Versto version (e.g. `"3.0.0"`) |

Example `plugin.json`:

```json
{
  "id": "my_catalog",
  "name": "My Catalog Adapter",
  "version": "1.0.0",
  "api_version": 1,
  "entry": "plugin.py",
  "capabilities": ["catalog"],
  "permissions": ["network", "secrets"],
  "allowed_hosts": ["api.example.invalid"],
  "author": "Community",
  "description": "Connects a custom catalog API to Versto.",
  "min_versto_version": "3.0.0"
}
```

---

## 3. Entry Point & `PluginContext` API

The `entry` module is loaded via `importlib.util.spec_from_file_location` as `versto_plugin_<plugin_id>` and must define:

```python
from core.plugins.context import PluginContext

def register(ctx: PluginContext) -> None:
    ...

def unregister() -> None:  # optional cleanup hook invoked before unload
    ...
```

### `PluginContext` Attributes & Methods

- **Metadata & paths:**
  - `ctx.plugin_id: str` — plugin identifier.
  - `ctx.plugin_dir: str` — absolute path to the installed plugin directory.
  - `ctx.data_dir: str` — auto-created isolated directory (`plugin_data/<plugin_id>`).
  - `ctx.versto_version: str`, `ctx.api_version: int`.
  - `ctx.capabilities: frozenset[str]`, `ctx.permissions: frozenset[str]`, `ctx.allowed_hosts: tuple[str, ...]`.
  - `ctx.logger` — dedicated logger `versto.plugin.<plugin_id>`.
- **Provider registration:**
  - `ctx.register_catalog_provider(provider_cls)` — requires `"catalog"` capability; `provider_cls.provider_type` must start with `plugin_`.
  - `ctx.register_metadata_provider(provider_cls)` — requires `"metadata"` capability; `provider_cls.provider_id` must start with `plugin_`.
- **Non-secret settings:**
  - `ctx.get_all_settings() -> dict` — reads `app_settings["plugin_settings"][plugin_id]` (secret-like keys are automatically stripped).
  - `ctx.get_setting(key: str, default=None)` — reads a single setting value.
- **Secrets (requires `"secrets"` permission):**
  - `ctx.save_secret(key: str, value: str)` — stores the secret in the OS keyring under account `plugin_<plugin_id>_<key>`.
  - `ctx.load_secret(key: str) -> str` — loads the secret from the OS keyring.
  - `ctx.delete_secret(key: str)` — deletes the secret.
  - Secrets are **never** written to JSON settings files or exported configurations.
- **Safe HTTP (requires `"network"` permission; `"private_network"` is also required when `allow_private_ips=True`):**
  - `ctx.http_request(url, *, method="GET", data=None, headers=None, timeout=15.0, max_bytes=8*1024*1024, require_https=True, allow_private_ips=False) -> tuple[int, dict[str, str], bytes]`
  - `ctx.http_get_bytes(url, ...) -> bytes`
  - `ctx.http_get_json(url, ...) -> Any`
  - Every request is routed through `safe_urlopen`, SSRF validation, and the manifest's `allowed_hosts` allowlist.

---

## 4. Catalog Provider (`OnlineLibraryProvider`)

To add a new book catalog source to **Library → Online Libraries**, subclass `core.online_libraries.base.OnlineLibraryProvider`:

- **Required class attributes:**
  - `provider_type = "plugin_<name>"`
  - `display_name = "Display Name"`
- **Optional class attributes:**
  - `default_url: str = ""`
  - `supported_auth_types: tuple[str, ...] = (AUTH_NONE,)` — values from `AUTH_NONE`, `AUTH_BASIC`, `AUTH_BEARER`, `AUTH_WEB_SESSION` in `core.online_libraries.models`.
  - `supports_url: bool = True`
  - `supports_private_ips: bool = False`
  - `supports_remote_search: bool = False`
  - `supports_lazy_formats: bool = False`
  - `config_fields: tuple[ProviderConfigField, ...] = ()` — declarative fields (`text`, `select`, `checkbox`, etc.) rendered in the source dialog; non-secret values are persisted in `self.source.plugin_options`.
- **Constructor:**
  ```python
  def __init__(self, source, credentials=None, *, plugin_context=None):
      super().__init__(source, credentials, plugin_context=plugin_context)
  ```
  `create_provider()` automatically injects your plugin's `PluginContext`.
- **Required methods:**
  - `check_session() -> tuple[bool, str]` — verify connectivity and authentication.
  - `sync_catalog(progress_callback=None, cancel_event=None) -> tuple[list[RemoteBook], SyncResult]` — fetch the catalog list.
  - `download_book(book, dest_path, *, preferred_formats=None, progress_callback=None, cancel_event=None) -> tuple[str, str]` — write the downloaded book to `dest_path` and return `(final_path, format)`.
- **Optional hooks & helpers:**
  - `search_remote(query: str, *, limit: int = 100) -> list[RemoteBook]`
  - `fetch_book_details(book: RemoteBook) -> RemoteBook | None`
  - `self.select_best_format(book, preferred_formats)` — resolve the user's format priority.
  - `self.fetch_cover_bytes(cover_url, ...)` — safe cover image download.
  - `self._record_download_filename(dest_path, filename)` — supply the original server filename for the "Original" filename mode.

See `examples/plugins/sample_catalog/plugin.py` for a complete working example.

---

## 5. Metadata Provider (`MetadataProvider`)

To add a new online metadata and cover lookup source, subclass `core.metadata_providers.MetadataProvider`:

- **Required class attributes:**
  - `provider_id = "plugin_<name>"`
  - `label = "Display Name"`
- **Optional class attributes:**
  - `media_kinds: tuple[str, ...] = ("book",)` — `"book"`, `"comic"`, or both.
  - `requires_config: bool = False`
  - `config_fields: tuple[MetadataProviderConfigField, ...] = ()`
- **Required method:**
  - `search(self, title="", author="", isbn="", limit=4, timeout=DEFAULT_TIMEOUT_SEC, cancel_event=None) -> list[BookMetadataCandidate]`
- **Optional methods:**
  - `@classmethod def from_lookup_context(cls, ctx: dict) -> MetadataProvider | None` — invoked by `build_providers()`. The `ctx` dict automatically includes `ctx["plugin_context"]` (your `PluginContext`) and `ctx["plugin_settings"]` (the plugin's non-secret settings dict).
  - `get_cover_request_options(self, url: str) -> dict` — custom cover fetch options (`allow_http`, `headers`, `allow_private_ips`).

See `examples/plugins/sample_metadata/plugin.py` for a complete working example.

---

## 6. Security & ZIP Packaging

When installing via **Settings → AI & Plugins → External Plugins → Install from ZIP...**, the archive is validated by `core/plugins/manager.py` and `core/zip_security.py`:

- `plugin.json` must sit either at the ZIP root or inside a single top-level directory.
- Maximum total uncompressed size is **20 MB**; maximum single-file size is **5 MB**.
- Symlinks, absolute paths, and path traversal (`../`) are rejected.
- HTTP requests are restricted to `allowed_hosts` declared in `plugin.json`; private IP addresses are blocked unless `"private_network"` is declared and `allow_private_ips=True` is passed.

To package an example plugin as a ZIP archive:

```bash
cd examples/plugins/sample_catalog
zip -r ../sample_catalog.zip plugin.json plugin.py
```

---

## 7. Local Testing & Troubleshooting

1. Load and inspect a plugin directly with `PluginManager`:
   ```python
   from core.plugins.manager import PluginManager

   mgr = PluginManager(plugins_dir="examples/plugins", data_root_dir="/tmp/versto_plugin_data")
   mgr.discover_and_load()
   print(mgr.list_plugins())
   mgr.unload_all()
   ```
2. Run the reference plugin test suite from the repository root:
   ```bash
   .venv/bin/python -m unittest tests/test_plugins_examples.py -v
   ```
3. Load diagnostics (invalid manifest, duplicate provider ID, exception in `register()`) are displayed directly on the plugin card in **Settings → AI & Plugins → External Plugins** (Studio mode) and recorded in the Versto log file.
