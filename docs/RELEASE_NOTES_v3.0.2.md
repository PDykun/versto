# Versto v3.0.2 (build 518)

## Русская версия

**Сквозной доступ к скачанным и облачным книгам всех библиотек через встроенный OPDS-сервер и веб-полку с автодокачкой по запросу, а также усиление защиты импорта веб-статей, политики активации локальных плагинов и фильтрация локальных AI-провайдеров.**

### _Улучшения_
- _Сквозной OPDS и веб-полка (облачные книги по запросу): в OPDS-каталоге, едином поиске, пользовательских полках и вкладке «Библиотеки» веб-полки теперь отображаются нескачанные DRM-free книги из онлайн-библиотек (Литрес, Author.Today, внешние OPDS-каталоги и плагины) с пометкой «☁ Облако»; при запросе с удалённого устройства книга автоматически скачивается, сохраняется на диск с привязкой в каталоге и отдаётся (включая конвертацию на лету), с защитой от повторных скачиваний (дедупликация и кэш на диске) и переключателем «Облачные книги по запросу» в настройках._
- _Веб-полка Wi-Fi-сервера: добавлена вкладка «Библиотеки» для браузеров e-ink и смартфонов с просмотром скачанных книг из всех подключённых библиотек (локальных папок, Литрес, Author.Today, внешних OPDS и плагинов), фильтром по источникам, поиском, постраничной навигацией, скачиванием всех форматов и конвертацией на лету._
- _Встроенный Wi-Fi / OPDS-сервер: в OPDS-каталоге, едином поиске и пользовательских полках теперь отображаются скачанные книги из всех подключённых библиотек (локальных папок, Литрес, Author.Today, внешних OPDS-каталогов и плагинов), включая несколько скачанных форматов одной книги, обложки и конвертацию на лету._

### _Исправления ошибок и безопасность_
- _OPDS, обложки FB3 и on-demand скачивание: исправлено извлечение обложек из FB3-архивов Литрес (по связям body.xml.rels, /cover-image и файлу cover.*), добавлен fallback на удалённую обложку и кэширование обложек по сигнатуре файлов; исправлена отдача FB2.ZIP/FB3 и автоматическая ссылка EPUB3 на лету для читалок вроде Thorium; устранена ошибка 502 Bad Gateway при on-demand скачивании облачных книг (исправлен импорт автоочистки FB2, переиспользование общей сессии учётных данных и fallback формата), а также добавлено автообновление таблицы онлайн-библиотеки после скачивания по OPDS._
- _Настройки AI и аудиокниги: при отключении опции «Локальные серверы AI» локальные провайдеры и движки (Ollama, LM Studio, ComfyUI, локальные TTS и др.) теперь скрываются из выпадающих списков выбора, оставляя только облачные сервисы, а активный локальный выбор автоматически переключается на облачный вариант._
- _Импорт веб-статей: добавлено закрепление проверенного IP-адреса на этапе сетевого соединения для HTTP и HTTPS, что полностью закрывает риск обхода проверки локальных и приватных адресов через подмену DNS (DNS rebinding)._
- _Локальные плагины: усилен строгий режим явного подтверждения (opt-in) — плагины не загружаются без явного одобрения, а включение отдельного плагина при выключенном общем переключателе плагинов теперь сохраняет выбор без запуска кода плагина._

## English Version

**End-to-end access to downloaded and cloud books from all libraries via the built-in OPDS server and Web Shelf with on-demand downloading, plus hardened web-article import protection, local plugin activation policy, and local AI provider filtering.**

### _Improvements_
- _End-to-End OPDS & Web Shelf (On-Demand Cloud Books): OPDS catalog, unified search, reading shelves, and the Web Shelf “Libraries” tab now surface undownloaded DRM-free books from online libraries (LitRes, Author.Today, external OPDS catalogs, and plugins) tagged “☁ Cloud”; requesting a cloud book from a remote device automatically downloads and caches it to disk (with catalog persistence, on-the-fly conversion, and concurrent-request deduplication), controlled by the “Cloud books on demand” setting._
- _Wi-Fi Server Web Shelf: added a “Libraries” tab for e-ink and mobile browsers to browse downloaded books from all connected libraries (local folders, LitRes, Author.Today, external OPDS, and plugins) with source filtering, search, pagination, multi-format downloads, and on-the-fly conversion._
- _Built-in Wi-Fi / OPDS server: the OPDS catalog, unified search, and reading shelves now include downloaded books from all connected libraries (local folders, LitRes, Author.Today, external OPDS catalogs, and plugins), with multi-format download links, covers, and on-the-fly conversion._

### _Bug Fixes & Security_
- _OPDS, FB3 covers & on-demand downloads: fixed cover extraction from LitRes FB3 archives (via body.xml.rels, /cover-image, and cover.* fallback), added remote cover fallback and file-signature cover cache invalidation; fixed FB2.ZIP/FB3 MIME types and automatic on-the-fly EPUB3 acquisition links for EPUB-only readers such as Thorium; fixed 502 Bad Gateway on on-demand cloud downloads (corrected FB2 auto-clean import, shared credentials session reuse, and format fallback) and added automatic UI catalog refresh after OPDS downloads._
- _AI Settings & Audiobooks: turning off “Local AI endpoints” now hides local providers and engines (Ollama, LM Studio, ComfyUI, local TTS backends, etc.) from selection dropdowns so only cloud services remain, automatically switching any active local selection to a cloud default._
- _Web-article import: pinned the validated IP address at connection time for both HTTP and HTTPS requests, closing the DNS-rebinding bypass window against local and private network blocking._
- _Local plugins: enforced strict fail-closed opt-in — plugins are never loaded without explicit approval, and toggling an individual plugin on while the global plugins switch is off records approval without executing plugin code._
