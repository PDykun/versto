# 🔌 Внешние плагины Versto — Руководство разработчика (Plugin API v1)

Versto поддерживает локальные Python-плагины для подключения внешних **источников каталогов** (например, RoyalRoad, Hardcover, кастомные OPDS/Calibre-адаптеры) и **провайдеров метаданных** без изменения основного репозитория.

Готовые эталонные примеры находятся в репозитории:
- `examples/plugins/sample_catalog/` — провайдер каталога (`OnlineLibraryProvider`)
- `examples/plugins/sample_metadata/` — провайдер метаданных (`MetadataProvider`)

---

## 1. Архитектура и ограничения

- **Пространство имён `plugin_*`:** все идентификаторы провайдеров из внешних плагинов (`provider_type` для каталогов и `provider_id` для метаданных) обязаны соответствовать шаблону `^plugin_[a-z0-9_]{2,40}$`. Переопределять или удалять встроенные провайдеры запрещено.
- **Изоляция от GUI:** плагины работают в фоновых потоках и взаимодействуют только с чистым слоем `core/`. Импорт `PyQt6` внутри плагинов запрещён.
- **Режим «Студия»:** раздел **Настройки → AI и плагины → Внешние плагины** отображается в режиме интерфейса **«Студия»** (`studio_only=True`). В нём можно установить плагин из ZIP-архива, включить/отключить, перезагрузить все плагины или удалить плагин, а также открыть папку плагинов.
- **Каталог хранения:** плагины располагаются в `<versto_data_dir>/plugins/<plugin_id>/`. У каждого плагина также есть изолированный каталог данных `<versto_data_dir>/plugin_data/<plugin_id>/` (`ctx.data_dir`).

---

## 2. Структура плагина и манифест `plugin.json`

Минимальная структура папки (или ZIP-архива) плагина:

```text
my_catalog/
├── plugin.json
└── plugin.py
```

### Поля `plugin.json`

Максимальный размер файла манифеста — **64 КБ** (`MAX_MANIFEST_BYTES = 65536`).

| Поле | Обязательно | Тип / формат | Описание |
| :--- | :---: | :--- | :--- |
| `id` | Да | `^[a-z0-9_]{2,40}$` | Уникальный идентификатор плагина |
| `name` | Да | строка (1..80) | Отображаемое имя плагина |
| `version` | Да | строка (1..32) | Версия плагина (например, `"1.0.0"`) |
| `api_version` | Да | целое (`1`) | Версия Plugin API (текущая: `1`) |
| `entry` | Да | отн. путь `.py` | Точка входа внутри папки плагина (без `..` и симлинков) |
| `capabilities` | Да | список | Непустой список: `"catalog"`, `"metadata"` или оба |
| `permissions` | Нет | список | Разрешения: `"network"`, `"private_network"`, `"secrets"` |
| `allowed_hosts` | Нет | список строк | Белый список хостов (`^[a-z0-9.-]{1,253}$`) для HTTP-запросов |
| `author` | Нет | строка (≤ 120) | Автор плагина |
| `description` | Нет | строка (≤ 500) | Краткое описание |
| `homepage` | Нет | строка | Страница проекта / документации |
| `min_versto_version` | Нет | строка | Минимальная версия Versto (например, `"3.0.0"`) |

Пример `plugin.json`:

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

## 3. Точка входа и API `PluginContext`

Модуль `entry` загружается через `importlib.util.spec_from_file_location` под именем `versto_plugin_<plugin_id>` и обязан экспортировать функцию:

```python
from core.plugins.context import PluginContext

def register(ctx: PluginContext) -> None:
    ...

def unregister() -> None:  # опционально, вызывается перед выгрузкой плагина
    ...
```

### Атрибуты и методы `PluginContext`

- **Метаданные и пути:**
  - `ctx.plugin_id: str` — идентификатор плагина.
  - `ctx.plugin_dir: str` — абсолютный путь к установленной папке плагина.
  - `ctx.data_dir: str` — автоматически создаваемая изолированная папка данных (`plugin_data/<plugin_id>`).
  - `ctx.versto_version: str`, `ctx.api_version: int`.
  - `ctx.capabilities: frozenset[str]`, `ctx.permissions: frozenset[str]`, `ctx.allowed_hosts: tuple[str, ...]`.
  - `ctx.logger` — именованный логгер `versto.plugin.<plugin_id>`.
- **Регистрация провайдеров:**
  - `ctx.register_catalog_provider(provider_cls)` — требует capability `"catalog"`; `provider_cls.provider_type` обязан начинаться с `plugin_`.
  - `ctx.register_metadata_provider(provider_cls)` — требует capability `"metadata"`; `provider_cls.provider_id` обязан начинаться с `plugin_`.
- **Несекретные настройки:**
  - `ctx.get_all_settings() -> dict` — возвращает словарь из `app_settings["plugin_settings"][plugin_id]` (ключи с именами секретов автоматически вырезаются).
  - `ctx.get_setting(key: str, default=None)` — читает одно значение настройки.
- **Секреты (требуют permission `"secrets"`):**
  - `ctx.save_secret(key: str, value: str)` — сохраняет секрет в системной связке ключей ОС (`keyring`) под аккаунтом `plugin_<plugin_id>_<key>`.
  - `ctx.load_secret(key: str) -> str` — читает секрет из системной связки ключей.
  - `ctx.delete_secret(key: str)` — удаляет секрет.
  - Секреты **никогда** не сохраняются в JSON-настройках и не попадают в экспорт конфигураций.
- **Безопасный HTTP (требует permission `"network"`; для `allow_private_ips=True` дополнительно нужен `"private_network"`):**
  - `ctx.http_request(url, *, method="GET", data=None, headers=None, timeout=15.0, max_bytes=8*1024*1024, require_https=True, allow_private_ips=False) -> tuple[int, dict[str, str], bytes]`
  - `ctx.http_get_bytes(url, ...) -> bytes`
  - `ctx.http_get_json(url, ...) -> Any`
  - Все запросы проходят через `safe_urlopen`, защиту от SSRF и проверку `allowed_hosts` из манифеста.

---

## 4. Провайдер каталога (`OnlineLibraryProvider`)

Чтобы добавить новый источник книг в диалог **«Библиотека → Сетевые библиотеки»**, унаследуйте `core.online_libraries.base.OnlineLibraryProvider`:

- **Обязательные атрибуты класса:**
  - `provider_type = "plugin_<name>"`
  - `display_name = "Читаемое имя"`
- **Опциональные атрибуты класса:**
  - `default_url: str = ""`
  - `supported_auth_types: tuple[str, ...] = (AUTH_NONE,)` — допустимы `AUTH_NONE`, `AUTH_BASIC`, `AUTH_BEARER`, `AUTH_WEB_SESSION` из `core.online_libraries.models`.
  - `supports_url: bool = True`
  - `supports_private_ips: bool = False`
  - `supports_remote_search: bool = False`
  - `supports_lazy_formats: bool = False`
  - `config_fields: tuple[ProviderConfigField, ...] = ()` — декларативные поля (`text`, `select`, `checkbox`, и др.), автоматически отображаемые в форме источника. Несекретные значения сохраняются в `self.source.plugin_options`.
- **Конструктор:**
  ```python
  def __init__(self, source, credentials=None, *, plugin_context=None):
      super().__init__(source, credentials, plugin_context=plugin_context)
  ```
  `create_provider()` автоматически передаёт `plugin_context` вашего плагина.
- **Обязательные методы:**
  - `check_session() -> tuple[bool, str]` — проверка доступности и авторизации.
  - `sync_catalog(progress_callback=None, cancel_event=None) -> tuple[list[RemoteBook], SyncResult]` — загрузка списка книг.
  - `download_book(book, dest_path, *, preferred_formats=None, progress_callback=None, cancel_event=None) -> tuple[str, str]` — сохранение файла по пути `dest_path` и возврат `(итоговый_путь, формат)`.
- **Опциональные методы и хелперы:**
  - `search_remote(query: str, *, limit: int = 100) -> list[RemoteBook]`
  - `fetch_book_details(book: RemoteBook) -> RemoteBook | None`
  - `self.select_best_format(book, preferred_formats)` — выбор формата с учётом приоритета пользователя.
  - `self.fetch_cover_bytes(cover_url, ...)` — безопасная загрузка обложки.
  - `self._record_download_filename(dest_path, filename)` — передача исходного имени файла для режима именования «Оригинальное».

Полный рабочий пример см. в `examples/plugins/sample_catalog/plugin.py`.

---

## 5. Провайдер метаданных (`MetadataProvider`)

Чтобы добавить новый источник онлайн-поиска метаданных и обложек, унаследуйте `core.metadata_providers.MetadataProvider`:

- **Обязательные атрибуты класса:**
  - `provider_id = "plugin_<name>"`
  - `label = "Читаемое имя"`
- **Опциональные атрибуты класса:**
  - `media_kinds: tuple[str, ...] = ("book",)` — `"book"`, `"comic"` или оба.
  - `requires_config: bool = False`
  - `config_fields: tuple[MetadataProviderConfigField, ...] = ()`
- **Обязательный метод:**
  - `search(self, title="", author="", isbn="", limit=4, timeout=DEFAULT_TIMEOUT_SEC, cancel_event=None) -> list[BookMetadataCandidate]`
- **Опциональные методы:**
  - `@classmethod def from_lookup_context(cls, ctx: dict) -> MetadataProvider | None` — вызывается оркестратором `build_providers()`. В словаре `ctx` автоматически передаются `ctx["plugin_context"]` (экземпляр `PluginContext`) и `ctx["plugin_settings"]` (словарь настроек плагина).
  - `get_cover_request_options(self, url: str) -> dict` — дополнительные заголовки/флаги (`allow_http`, `headers`, `allow_private_ips`) при загрузке обложек.

Полный рабочий пример см. в `examples/plugins/sample_metadata/plugin.py`.

---

## 6. Безопасность и упаковка в ZIP

При установке через **Настройки → AI и плагины → Внешние плагины → Установить из ZIP...** архив проверяется модулем `core/plugins/manager.py` и `core/zip_security.py`:

- `plugin.json` должен находиться либо в корне архива, либо внутри одной общей корневой папки.
- Максимальный суммарный распакованный размер — **20 МБ**, максимальный размер одного файла — **5 МБ**.
- Символические ссылки, абсолютные пути и выход за пределы каталога (`../`) отклоняются.
- Хосты для HTTP-запросов ограничиваются списком `allowed_hosts` в `plugin.json`; приватные IP-адреса блокируются, если не выдано разрешение `"private_network"` и не указано `allow_private_ips=True`.

Упаковать примерный плагин в ZIP можно стандартной командой:

```bash
cd examples/plugins/sample_catalog
zip -r ../sample_catalog.zip plugin.json plugin.py
```

---

## 7. Локальная проверка и отладка

1. Проверьте плагин автономно с помощью `PluginManager`:
   ```python
   from core.plugins.manager import PluginManager

   mgr = PluginManager(plugins_dir="examples/plugins", data_root_dir="/tmp/versto_plugin_data")
   mgr.discover_and_load()
   print(mgr.list_plugins())
   mgr.unload_all()
   ```
2. Запустите набор тестов на эталонных примерах из корня репозитория:
   ```bash
   .venv/bin/python -m unittest tests/test_plugins_examples.py -v
   ```
3. Диагностика ошибок загрузки (невалидный манифест, конфликт ID, исключение в `register()`) отображается прямо в карточке плагина в **Настройки → AI и плагины → Внешние плагины** (режим «Студия») и пишется в лог Versto.
