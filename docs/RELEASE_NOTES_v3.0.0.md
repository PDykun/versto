# Versto v3.0.0 (build 479)

## Русская версия

**FBC GUI теперь называется Versto — студия вёрстки и конвертации электронных книг для E-Ink с автоматическим переносом всех настроек из v2.x.**

### ✨ Новые возможности
- **Новое имя и визуальный стиль Versto:** обновлённый комплект иконок для macOS, Windows и системного трея, новый системный идентификатор приложения и адрес `versto.pashka.eu`.
- **Обновлённый интерфейс и локализации (RU / EN):** переведены на бренд Versto экран «О программе» (с подписью «ранее FBC GUI» и новым слоганом), мастер первого запуска, системный трей, встроенный Wi-Fi / OPDS-сервер, диалоги настроек и сетевых библиотек. Пресеты переведены на расширение `*.verstopreset.json` с автоматической миграцией существующих файлов и поддержкой импорта старых `*.fbcpreset.json`.
- **Автоматическая миграция с FBC GUI v2.x:** при первом запуске Versto безопасно копирует настройки, пресеты, CSS-стили, шрифты, локальные базы и правила очистки из старого каталога данных, переписывает внутренние пути, переносит сохранённые секреты из системного хранилища ключей и переподключает автозапуск (исходные файлы FBC GUI остаются нетронутыми).
- **Сборка, установщики и каналы распространения Versto:** обновлённые пакеты `Versto_v3.0.0_macos_{arm64,x64}.dmg` (`Versto.app`, `eu.pashka.versto`) и `Versto_Setup_v3.0.0_win_{x64,arm64}.exe` (новый Inno Setup `AppId` для безопасной параллельной установки рядом с FBC GUI), манифест обновлений `version.json` (Schema v2 с блоком миграции для v2.x), Homebrew Cask `pdykun/tap/versto` и WinGet `PDykun.Versto`.
- **Обновлённая документация и руководства (RU / EN):** переведены на бренд Versto `README.md`, индекс `docs/README.md`, руководства пользователя (`docs/USER_GUIDE_{RU,EN}.md`) и руководства по AI (`docs/AI_GUIDE_{RU,EN}.md`) с инструкциями по автоматической миграции с FBC GUI v2.x и новыми командами установки.

### _Исправления ошибок и техническое обслуживание_
- _Настройки и системный трей для веб-клиппера («Браузерное расширение (Send to Versto)»): добавлена карточка настроек во вкладке «Доставка» (доступна в Базовом режиме и режиме «Студия») с включением локального приёмника, выбором действия по умолчанию («Библиотека + очередь» / «Только библиотека»), переключением иллюстраций, безопасным копированием и перегенерацией токена (`keyring`), а также отображением статуса активного веб-клиппера в меню трея и подсказке иконки (RU / EN)._
- _Контроллер Wi-Fi / LAN-сервера и веб-клиппера (`LanServerController`): реализовано бесшовное переключение `loopback_only ↔ lan_full` на едином порту `8787`, автозапуск локального клиппера при старте Versto и потокобезопасная доставка сохранённых статей в `MainWindow` (инкрементальная индексация в Библиотеке URL, добавление в очередь конвертера, тост/трей-уведомление и защита от `_closing`)._
- _Локальный HTTP-приёмник веб-клиппера (`/clipper/v1/*`): добавлен асинхронный менеджер задач (`ClipperJobManager`, `202 Accepted` + `/jobs/<id>`), режим привязки `loopback_only` (`127.0.0.1`), независимая авторизация по `X-Versto-Clipper-Token` с защитой от DNS Rebinding (`Host`), проверкой `Origin` расширений, поддержкой `OPTIONS` CORS preflight, ограничением размера тела и rate-limiting._
- _Web-to-Ebook и Библиотека URL: добавлены безопасное хранение токена веб-клиппера в системной связке ключей (`keyring`) с маскированием в логах и бэкапах, извлечение выделенных фрагментов и готового HTML с поддержкой inline-изображений, а также дедупликация сохранённых статей по каноническому URL (`skip` / `overwrite` / `copy`)._
- _Многопоточный импорт книг из ZIP-архивов: глобальный лимит одновременно открытых дескрипторов архивов (`MAX_OPEN_ZIPS`) теперь соблюдается суммарно по всем рабочим потокам, а остановка фонового потока инициализации в редакторе TTS-сценария использует единый таймаут 1000 мс._
- _Сетевая библиотека Литрес: при выборе облачной книги в списке теперь автоматически подгружаются и сохраняются в локальном кеше аннотация, жанры, обложка, год и авторский цикл (с сохранением этих данных при последующих синхронизациях каталога)._
- _Сохранена обратная совместимость при чтении ранее сохранённых секретов из системной связки ключей и переменных окружения._

## English Version

**FBC GUI is now Versto — an e-book typesetting and conversion studio built for E-Ink, with automatic migration of all v2.x settings.**

### ✨ New Features
- **New Versto brand and icon set:** refreshed app icons for macOS, Windows, and the system tray / Menu Bar, updated system identifiers, and homepage at `versto.pashka.eu`.
- **Updated UI & localizations (EN / RU):** switched the About page (showing "formerly FBC GUI" and the new tagline), First-Run Wizard, system tray, built-in Wi-Fi / OPDS server, settings, and online library dialogs to Versto. Presets now use `*.verstopreset.json` with automatic migration of existing files and backward-compatible import of legacy `*.fbcpreset.json`.
- **Automatic migration from FBC GUI v2.x:** on first launch, Versto safely copies settings, presets, CSS styles, fonts, local databases, and cleaner rules from the legacy data directory, rewrites internal paths, migrates stored keychain secrets, and transfers OS autostart (original FBC GUI files remain untouched).
- **Versto packaging, installers & distribution channels:** updated `Versto_v3.0.0_macos_{arm64,x64}.dmg` (`Versto.app`, `eu.pashka.versto`) and `Versto_Setup_v3.0.0_win_{x64,arm64}.exe` (new Inno Setup `AppId` enabling safe side-by-side installation with FBC GUI), Schema v2 `version.json` update manifest with v2.x rebrand migration notice, Homebrew Cask `pdykun/tap/versto`, and WinGet `PDykun.Versto`.
- **Updated documentation & guides (EN / RU):** refreshed `README.md`, `docs/README.md`, User Guides (`docs/USER_GUIDE_{EN,RU}.md`), and AI Guides (`docs/AI_GUIDE_{EN,RU}.md`) for Versto with v2.x automatic migration notes and updated installer/package-manager commands.

### _Bug Fixes & Maintenance_
- _Web clipper Settings UI & system tray («Browser Extension (Send to Versto)»): added a dedicated card under Delivery settings (visible in both Basic and Studio modes) with receiver toggle, default action selector (Library + Queue / Library Only), image embedding toggle, masked keychain token copy/regenerate controls, and active clipper status in the tray menu and tooltip (EN / RU)._
- _Wi-Fi / LAN server & web clipper controller (`LanServerController`): added seamless `loopback_only ↔ lan_full` hot-switching on port `8787`, automatic loopback clipper startup, and thread-safe delivery of saved clips to `MainWindow` (incremental URL Library indexing, converter queue import, toast/tray notifications, and `_closing` guard)._
- _Local web clipper HTTP receiver (`/clipper/v1/*`): added an asynchronous job queue (`ClipperJobManager`, `202 Accepted` + `/jobs/<id>`), `loopback_only` (`127.0.0.1`) bind mode, independent `X-Versto-Clipper-Token` auth with DNS Rebinding (`Host`) protection, extension `Origin` allowlisting, `OPTIONS` CORS preflight, body-size limits, and rate limiting._
- _Web-to-Ebook & URL Library: added secure keychain storage (`keyring`) and log/backup redaction for the web clipper token, extraction of browser selections and pre-rendered HTML with bounded inline image support, and canonical-URL deduplication (`skip` / `overwrite` / `copy`)._
- _Multi-threaded ZIP book import: the open-archive handle cap (`MAX_OPEN_ZIPS`) is now enforced globally across all worker threads, and the TTS script dialog's initialization worker uses the unified 1000 ms shutdown timeout._
- _LitRes online library: selecting a cloud book now automatically loads and caches its annotation, genres, cover image, year, and author series (preserving cached details across subsequent catalog syncs)._
- _Preserved backward-compatible fallback reads for legacy keychain secrets and environment flags._
