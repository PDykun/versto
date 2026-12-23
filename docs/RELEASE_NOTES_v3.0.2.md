# Versto v3.0.2 (build 516)

## Русская версия

**Доступ к скачанным книгам всех библиотек через встроенный OPDS-сервер и веб-полку, а также усиление защиты импорта веб-статей, политики активации локальных плагинов и фильтрация локальных AI-провайдеров.**

### _Улучшения_
- _Веб-полка Wi-Fi-сервера: добавлена вкладка «Библиотеки» для браузеров e-ink и смартфонов с просмотром скачанных книг из всех подключённых библиотек (локальных папок, Литрес, Author.Today, внешних OPDS и плагинов), фильтром по источникам, поиском, постраничной навигацией, скачиванием всех форматов и конвертацией на лету._
- _Встроенный Wi-Fi / OPDS-сервер: в OPDS-каталоге, едином поиске и пользовательских полках теперь отображаются скачанные книги из всех подключённых библиотек (локальных папок, Литрес, Author.Today, внешних OPDS-каталогов и плагинов), включая несколько скачанных форматов одной книги, обложки и конвертацию на лету._

### _Исправления ошибок и безопасность_
- _Настройки AI и аудиокниги: при отключении опции «Локальные серверы AI» локальные провайдеры и движки (Ollama, LM Studio, ComfyUI, локальные TTS и др.) теперь скрываются из выпадающих списков выбора, оставляя только облачные сервисы, а активный локальный выбор автоматически переключается на облачный вариант._
- _Импорт веб-статей: добавлено закрепление проверенного IP-адреса на этапе сетевого соединения для HTTP и HTTPS, что полностью закрывает риск обхода проверки локальных и приватных адресов через подмену DNS (DNS rebinding)._
- _Локальные плагины: усилен строгий режим явного подтверждения (opt-in) — плагины не загружаются без явного одобрения, а включение отдельного плагина при выключенном общем переключателе плагинов теперь сохраняет выбор без запуска кода плагина._

## English Version

**Access to downloaded books from all libraries via the built-in OPDS server and Web Shelf, plus hardened web-article import protection, local plugin activation policy, and local AI provider filtering.**

### _Improvements_
- _Wi-Fi Server Web Shelf: added a “Libraries” tab for e-ink and mobile browsers to browse downloaded books from all connected libraries (local folders, LitRes, Author.Today, external OPDS, and plugins) with source filtering, search, pagination, multi-format downloads, and on-the-fly conversion._
- _Built-in Wi-Fi / OPDS server: the OPDS catalog, unified search, and reading shelves now include downloaded books from all connected libraries (local folders, LitRes, Author.Today, external OPDS catalogs, and plugins), with multi-format download links, covers, and on-the-fly conversion._

### _Bug Fixes & Security_
- _AI Settings & Audiobooks: turning off “Local AI endpoints” now hides local providers and engines (Ollama, LM Studio, ComfyUI, local TTS backends, etc.) from selection dropdowns so only cloud services remain, automatically switching any active local selection to a cloud default._
- _Web-article import: pinned the validated IP address at connection time for both HTTP and HTTPS requests, closing the DNS-rebinding bypass window against local and private network blocking._
- _Local plugins: enforced strict fail-closed opt-in — plugins are never loaded without explicit approval, and toggling an individual plugin on while the global plugins switch is off records approval without executing plugin code._
