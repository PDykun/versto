# Versto v3.0.1 (build 511)

## Русская версия

**Поддержка входящего формата RTF, снятие ограничения в 500 книг при массовом скачивании из сетевых библиотек и исправление запуска на Windows (x64 и ARM64).**

### _Новые возможности_
- _Входящий формат RTF (`.rtf`, `.rtf.zip`): добавлен встроенный импортёр RTF → FB2 2.1 XML без внешних зависимостей (кодировки `\ansicpg1251`/`\fcharset204`/`\uN`, метаданные `\info`, стили текста, заголовки, сноски `\footnote`, таблицы и растровые изображения PNG/JPEG). Подключён к очереди конвертации, локальной библиотеке, сетевым библиотекам (Литрес/OPDS), Watch Folder, IPC и диалогу выбора файлов._

### _Исправления ошибок и техническое обслуживание_
- _Windows (x64 и ARM64): добавлена нативная поддержка встроенного Microsoft Edge WebView2 для быстрого HTML-превью стилей (включая Windows ARM64) без дополнительных зависимостей. Исправлено отображение резервного режима превью в узкой рамке ридера: одностраничная вёрстка без сжатия текста, корректный масштаб обложки, монохромный E-Ink / тёмный режим и аккуратная буквица._
- _Windows (x64 и ARM64): исправлен аварийный вылет сразу после запуска приложения. На всех сборках Windows теперь используется стандартный системный заголовок окна с иконкой Versto и автоматической синхронизацией светлой и тёмной темы без дублирования кнопок управления окном._
- _Сетевые библиотеки (Литрес, Author.Today, OPDS): снято ограничение в 500 книг при массовом скачивании кнопкой «Скачать все» — теперь каталог обходится постранично целиком как в режиме «Авто», так и при выборе конкретного формата._

## English Version

**RTF input format support, removal of the 500-book cap when bulk downloading from online libraries, and Windows (x64 & ARM64) startup crash fix.**

### _New Features_
- _RTF input format (`.rtf`, `.rtf.zip`): added a built-in zero-dependency RTF → FB2 2.1 XML importer supporting Windows/Unicode encodings (`\ansicpg1251`, `\fcharset204`, `\uN`), `\info` metadata, inline styles, headings, `\footnote` notes, tables, and embedded PNG/JPEG images. Integrated into the conversion queue, local folder library, online libraries (LitRes/OPDS), Watch Folder, IPC, and file dialogs._

### _Bug Fixes & Maintenance_
- _Windows (x64 & ARM64): added native Microsoft Edge WebView2 support for fast HTML style previews (including Windows ARM64) with zero extra dependencies. Fixed the fallback preview layout inside the narrow reader frame with single-column pagination, properly scaled covers, monochrome E-Ink / dark mode colors, and non-overlapping drop caps._
- _Windows (x64 & ARM64): fixed an immediate startup crash after installation. All Windows builds now use the native Windows titlebar with the Versto window icon, automatic light/dark theme synchronization, and no duplicate window control buttons._
- _Online libraries (LitRes, Author.Today, OPDS): removed the 500-book cap when bulk downloading via «Download All» — the catalog is now paginated in full both in Auto format mode and with a specific format selected._
