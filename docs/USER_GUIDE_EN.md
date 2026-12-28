# 📚 Versto (formerly FBC GUI) User Guide

**Русская версия:** [Руководство пользователя (RU)](USER_GUIDE_RU.md) • **✨ AI Guide:** [AI_GUIDE_EN.md](AI_GUIDE_EN.md) • **🧩 Plugins (Plugin API v1):** [PLUGINS_EN.md](PLUGINS_EN.md) • **Release History:** [docs/README.md](README.md)

**Versto** *(formerly **FBC GUI**)* is a cross-platform desktop studio for macOS (Apple Silicon & Intel) and Windows (x64 & ARM64) designed for batch converting, editing metadata, visually styling, and delivering **FB2**, **FB2.ZIP**, **FB3**, **EPUB / EPUB 3**, **MOBI / PRC / AZW / AZW3**, **DOCX**, **TXT**, **Markdown** e-books, input **PDF** files, **CBZ / CBR** comics, and web articles/digests (including the **Send to Versto** browser extension) using the `fb2cng` engine and built-in studio modules.

## Table of Contents

1. [Installation & First Launch](#1-installation--first-launch)
2. [Converter Tab: Queue, Metadata & Covers](#2-converter-tab-queue-metadata--covers)
3. [Comics, Manga & Input PDF Studio (`CBZ`, `CBR`, `PDF`)](#3-comics-manga--input-pdf-studio-cbz-cbr-pdf)
4. [Web-to-Ebook: Articles by URL, Digests & "Send to Versto" Extension](#4-web-to-ebook-articles-by-url-digests--send-to-versto-extension)
5. [FB2 Structure Inspector & `--debug` Reports](#5-fb2-structure-inspector----debug-reports)
6. [Styles Tab: Visual CSS & Font Manager](#6-styles-tab-visual-css--font-manager)
7. [Preview Tab: Live Book Spread](#7-preview-tab-live-book-spread)
8. [Settings Tab: Device Profiles, Presets & Plugins](#8-settings-tab-device-profiles-presets--plugins)
9. [Device Delivery, Two-Way Sync, KOSync & Watch Folder](#9-device-delivery-two-way-sync-kosync--watch-folder)
10. [Library Tab (INPX), Reading Tracker, Quotes & Shelves](#10-library-tab-inpx-reading-tracker-quotes--shelves)
11. [Headless CLI Mode (`versto_cli.py`)](#11-headless-cli-mode-versto_clipy)
12. [Auto-Updates, Themes & Keyboard Shortcuts](#12-auto-updates-themes--keyboard-shortcuts)
13. [Troubleshooting & Diagnostics](#13-troubleshooting--diagnostics)

## 1. Installation & First Launch

### Downloading an Installer
Download the native installer for your platform from the GitHub Releases page (linked in [README](../README.md)):
- **macOS (Apple Silicon M1–M4):** `Versto_v*_macos_arm64.dmg` — open the image and drag **Versto** into **Applications**.
- **macOS (Intel):** `Versto_v*_macos_x64.dmg`.
- **Windows (x64 / ARM64):** `Versto_Setup_v*_win_x64.exe` or `Versto_Setup_v*_win_arm64.exe` — optionally enable the **"Open with Versto"** Explorer context menu for `.fb2` and `.zip` files during setup.

### Installing via Package Managers
- **macOS (Homebrew Cask — automatically installs `libmtp` for MTP readers):**
  ```bash
  brew tap pdykun/tap
  brew install --cask pdykun/tap/versto
  ```
- **Windows (WinGet — x64 & ARM64):**
  ```powershell
  winget install PDykun.Versto
  ```

### First-Run Setup Wizard & Interface Modes (Basic / Studio)
On a fresh launch, Versto opens a 3-step **First-Run Setup Wizard**:
1. **Select your e-reader:** pick your device model (Kindle, Kobo, PocketBook, ONYX BOOX, reMarkable, etc.) — Versto automatically sets the target format, display resolution, and E Ink profile.
2. **Interface mode:** choose **Basic** (task-first streamlined UI for everyday conversion and delivery) or **Studio** (full suite including AI / X-Ray / TTS, raw CSS editor, advanced `--debug` reports, and plugins).
3. **`fb2cng` engine check:** automatic local discovery or verified download of the official release.

In **Basic** mode, secondary controls stay out of the way without overwriting your **Studio** configuration:
- **Converter:** 4 core columns (*Source File*, *Last Name*, stretched *Title*, *Status*), simplified banner and search bar, conditional cover panel (hidden when the queue is empty, showing only primary actions), and a compact selection bar (**Edit** and **Delete**).
- **Styles:** 3 core cards (*Fonts & Page*, *Headings*, *Body Text*) plus a one-click **All style options (Studio)** card.
- **Settings:** 5 core categories (*General*, *Profile & Format*, *Delivery*, *Browser Extension*, *Library*) plus an **All settings (Studio)** button at the bottom of the sidebar.

You can switch between **Basic** and **Studio** mode anytime via **Settings → General → Interface mode**, **View → Interface Mode**, the one-click Studio upgrade buttons in Settings and Styles, or by re-running the wizard.

### Automatic `fb2cng` Setup
The third-party `fb2cng` (`fbc` / `fbc.exe`) converter is not bundled with installers. Each Versto release is pinned to a verified recommended `fb2cng` version (currently `v2.3.0`). On launch, Versto:
1. Searches for `fb2cng` in priority order: user-selected binary → Versto's managed copy in the app data directory → system `PATH` and standard install directories.
2. If an outdated managed or system `fb2cng` binary is detected (`v2.1.1` or newer, below `v2.3.0`), Versto automatically upgrades the engine to the pinned version with **SHA-256 / MD5** checksum verification and `.bak` rollback on failure. If offline, Versto temporarily falls back to the local compatible binary (`v2.1.1+`) with a non-blocking toast notice and retries the upgrade on the next launch.
3. For a user-selected custom binary (`fbc_custom_path`) or a newer untested version, Versto keeps the interactive choice dialog so you can either switch to the recommended release or keep your binary.
4. If `fb2cng` is missing or incompatible, Versto downloads strictly the pinned official GitHub release; on HTTP 404 it stops without silent fallback and lets you select an `fbc` binary manually. You can manage the engine anytime on the **About** page (or via `versto-cli update-fbc` in headless CLI mode).

### User Data Directory, Permissions & Auto-Recovery
Application settings and user assets are stored in the `Versto` folder inside your OS application data directory (when upgrading from **FBC GUI v2.x**, settings, presets, CSS styles, fonts, local databases, keychain secrets, and autostart are automatically and non-destructively copied from the legacy `FBC_GUI` folder on first launch): `settings.json`, `config.yaml`, `ebook_styles.css`, the reading tracker database `user_state.db` (which can be relocated to a cloud folder in Settings), the INPX cache `library_cache.sqlite`, `fonts/`, `presets/`, `themes/`, `locales/`, `plugins/` (external metadata and catalog plugins), and `versto.log`.

On macOS and Linux, the data directory and sensitive files are created with owner-only permissions (`0o700` for directories and `0o600` for files and SQLite databases). If `config.yaml` becomes corrupted (e.g., due to manual editing or a power failure), Versto automatically regenerates a valid file on startup while preserving a copy of the broken file alongside it for diagnostics.

## 2. Converter Tab: Queue, Metadata & Covers

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/themes/modern-converter-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/themes/modern-converter-light-en.webp">
  <img alt="Versto — Converter Tab" src="https://versto.pashka.eu/assets/images/themes/modern-converter-dark-en.webp" width="850">
</picture>

### Adding Books, PDFs & Web Articles
- Drag and drop `.fb2` files, DRM-free `.fb3` files, `.zip` archives (including multi-book archives), DRM-free `.epub` (EPUB 2 / EPUB 3), `.mobi`, `.prc`, `.azw`, `.azw3` books, `.docx`, `.txt`, `.md` documents, input **`.pdf`** files (text-based and scanned/comic), `.cbz` and `.cbr` comics, font files, web shortcut files (`.webloc`, `.url`), dragged URL text from a browser, or entire folders onto the window — a full-window **Drag-and-drop overlay** highlights the drop target and distinguishes books from fonts.
- Click **Add Files** (`Cmd+O` / `Ctrl+O`) for local files, or **Web Clipper** (`Cmd+Shift+U` / `Ctrl+Shift+U`) to fetch a web article or multi-URL digest (see [Chapter 4](#4-web-to-ebook-articles-by-url-digests--send-to-versto-extension)). These actions and **Clear List** are also available in the top **File** menu (the toolbar **Clear** button is automatically disabled while the queue is empty).
- Use OS **"Open With Versto"** (macOS Finder / Dock or Windows Explorer context menu) for `.fb2` / `.zip` — books are routed directly into the running window (other input formats are opened inside Versto without registering OS-level file associations).
- **On-the-fly PDF re-import:** for any queued `.pdf`, switch its import mode (Text Book vs. Comic / Scan) directly from the row's context menu without removing and re-adding the file (see [Chapter 3](#3-comics-manga--input-pdf-studio-cbz-cbr-pdf)).

Importing runs in a background thread with lazy on-demand XML loading so large libraries keep RAM usage low. The **Converter (N)** tab displays a live queue count badge, and the **Reader ●** tab shows a live connection indicator whenever an e-reader is connected.

### Editing Metadata & Genres
- **Contextual selection action bar:** selecting one or more rows reveals a compact action bar below the table: in **Basic** mode it shows **Edit / Batch Edit (N)** and **Delete**; in **Studio** mode it also exposes **Inspector / Clean (N)**, **AI ▾** (X-Ray & `.m4b` audiobook), **Omnibus (N)** for 2+ books, and **More ▾**. Routine success operations (cleanup, saving to source, organizing, X-Ray, omnibus merge) show non-blocking **Toast notifications** in the bottom-right corner with a one-click **Undo** action where applicable.
- **Inline table editing:** double-click any editable cell (Last Name, First Name, Middle Name, Series, #, Title).
- **Edit Book dialog:** right-click a row → **Edit**.
  - **Basic tab:** author, series, number, title, live output filename preview, and cover management.
  - **Extended tab:** visual **FB2 Genres** editor (removable chips, live search across FictionBook 2.1 taxonomy, plus custom tags such as `litrpg`), **Language**, **Translator** (co-translators in the file are preserved), **Publisher**, **ISBN** (with ISBN-10/13 validation), and **Annotation**.
- **Online Cover & Metadata Lookup:** click **Fetch Online** right below **Restore Original** on the right cover panel (or inside the Edit Book dialog), or right-click a book → **Find Cover & Metadata Online...**. Searches **FantLab**, **LitRes** (ideal for Russian editions), **Open Library** (no key required), **MangaDex** and **AniList** (for comics and manga, keyless, preserving cover aspect ratios and auto-detecting manga RTL), optional **ComicVine** (free API key) and **Metron** (free account for Western comics), optional **Google Books** (using your own API key), a universal **OPDS** catalog provider, and installed **external metadata plugins (Plugin API v1)**. Review the **Current → Found** comparison table, pick fields via checkboxes or presets (**Empty Only**, **All Found**, **Cover Only**), and select a cover from the deduplicated gallery — all backed by Undo/Redo.
- **Batch editing:** select multiple books → right-click → **Batch Edit...** to update author, series, language, or **Add / Replace / Remove genres** in one step.
- **Series auto-numbering:** select books in order → right-click → **Auto-number Series** (`1, 2, 3…`). Reorder rows anytime with `Alt+↑` / `Alt+↓`.
- **Save back to source file (FB2 / FB3 / ZIP / EPUB / DOCX / MD / CBZ):** check the option in the Edit dialog or choose **Save Metadata to Source File** from the context menu. FB2/ZIP writes are atomic in FictionBook 2.1 XSD order, `.fb3` atomically updates `description.xml` and cover (`.fb3.zip` archives remain read-only), `.epub` updates OPF and cover (OCF-compliant), `.docx` updates `docProps/core.xml`, `.md` updates YAML frontmatter, and `.cbz` updates `ComicInfo.xml` and cover.
- **Source FB2 Organizer (without conversion):** select one or more books → right-click → **Organize / Rename Source FB2...**. Pick a destination folder, layout (**Author / Series / File**, **Author / File**, or **Flat**), and action (**Copy** or **Move**), review the **Before → After** preview table, and click **Run**.
- **Merge into Omnibus:** select 2 or more books in the desired order → right-click → **Merge into Omnibus (N)...** — for text books, combines them into a single valid `.fb2` volume with a unified table of contents, volume list annotation, and isolated internal IDs, footnotes, and images; for `.cbz` / `.cbr` comics, merges issues into a single `.cbz`, `.epub`, `.kepub.epub`, or `.pdf` volume with an automatic per-issue table of contents.
- **Spoiler-Free X-Ray Glossary & Word Wise** *(Studio mode)*: right-click a book → **X-Ray Glossary & Word Wise...** to analyze chapters via your configured LLM (or offline heuristic) and build a spoiler-free glossary of characters, locations, and terms plus rare-word **Word Wise** reading hints. Embed results idempotently as reference chapters in the queue overlay (Undo/Redo supported across EPUB/KEPUB/AZW3/KFX/PDF) or export a Kindle `XRAY.entities.<ASIN>.asc` sidecar.
- **Audiobook Narration (TTS → `.m4b`)** *(Studio mode)*: right-click a book → **Export as Audiobook (.m4b)...** to narrate selected chapters into a chaptered `.m4b` audiobook (`FFMETADATA1`) with embedded cover art (or automatic Cover Studio fallback), voice cloning (**Clones...**), loudness normalization (`loudnorm`), and resumable chapter caching via **10 TTS engines**: **Qwen3-TTS**, **F5-TTS Russian**, **Chatterbox Multilingual**, **XTTS v2**, **Ollama TTS (Phonon / LFM3)**, **Kokoro**, **Piper ONNX**, **Silero**, **Edge-TTS**, or OS System TTS (requires `ffmpeg`).

### Undo / Redo
Every metadata edit, online lookup, batch update, cover replacement, row reorder, removal, or list clear supports multi-level **Undo / Redo** (`Cmd+Z` / `Ctrl+Z`, `Shift+Cmd+Z` / `Ctrl+Y`, or the **↩ / ↪** buttons).

### Search, Filters, Deduplication & Skip Existing
- **Instant search (`Cmd+F` / `Ctrl+F`, `Esc` to reset):** matches filenames, authors, series, titles, genres, language, publisher, ISBN, and output names.
- **Status filter pills** *(Studio mode)*: **All / Pending / Done / Errors / ⚠ Warnings** (in **Basic** mode, the filter bar shows only search and the book count; `Cmd+Z` / `Ctrl+Z` keyboard undo/redo remains active).
- **Queue deduplication:** books sharing normalized author, series, number, and title are flagged **≈ Duplicate**. Click **Remove Duplicates (N)** to clean the queue in one step (Undo supported).
- **Skip existing** *(Studio mode)*: when enabled, books whose target output file already exists, is at least as new as the source, and have no unsaved metadata/cover edits are marked **↷ Skipped** instead of re-converting.

### Queue View Modes: Cards & Table
A compact **Cards / Table** switcher on the Converter toolbar (available in both Basic and Studio modes, automatically remembered) lets you switch queue views on the fly:
- **Cards (default):** groups books by their effective device profile, output format, and style preset (e.g., `Kindle Paperwhite • KFX • 3 BOOKS`). Each card shows the cover thumbnail, vector checkbox, metadata, file size, a **Custom** badge when per-book overrides are active, a slim bottom progress bar during conversion, and 4 hover/selected quick actions (*Edit*, *E-Ink Preview*, *Convert*, *More*).
- **Table:** classic multi-column table with inline cell editing, column customization, and full bidirectional sync of selection, checkboxes, and filters with the Cards view.

### Right Contextual Inspector, Covers & Cover Studio

The Converter's right sidebar (toggleable via `Cmd+I` / `Ctrl+I`) automatically adapts to your queue selection:
- **Batch Settings (0 books selected):** quick access to device profile, style preset, output format, output folder, email auto-send, skip existing, **Send to Reader**, and **Clear Completed**.
- **Book Inspector (1 book selected):** clickable cover preview with image drag-and-drop, inline metadata editing (*Title*, *Author*, *Series*, *#*, *Language*, *Annotation* with Undo/Redo), collapsible **Overrides** (per-book device profile, output format, and style preset executed in isolated temporary configs without mutating global settings), and **Check in E-Ink Preview**.
- **Bulk Edit (2+ books selected):** batch update author, series, and per-book overrides for selected books alongside quick queue actions (*Cleaner*, *Omnibus*, *Auto-number*, *Remove*).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/crops/crop-cover-studio-v218-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/crops/crop-cover-studio-v218-light-en.webp">
  <img alt="Versto — Cover Studio" src="https://versto.pashka.eu/assets/images/crops/crop-cover-studio-v218-dark-en.webp" width="820">
</picture>
Cover actions in the Book Inspector:
- **Replace Cover...** (or drag and drop an image directly onto the cover) — automatically fits the image to `600×900 px` (LANCZOS).
- **Restore Original** — reverts to the embedded cover.
- **Fetch Online** — opens the online cover & metadata lookup dialog.
- **Create Cover... (Cover Studio)** — built-in offline typographic cover generator (also available in the queue context menu for single or batch selection, and inside the **Edit Book** dialog). Features 6 templates (*Classic Binding*, *E Ink Minimal*, *Series Edition*, *Modern Poster*, *Chronicle*, *Art Poster*), 6 primary palettes, custom background/accent hex pickers, **Consistent color for all books in the same series**, bundled/user font selection from `fonts/`, live E Ink display simulation (*Color / Carta / Kaleido 3 / Gallery 3*), optional **AI background illustration generation** from book annotations (via ComfyUI with live step-by-step WebSocket progress, Automatic1111/Forge, or OpenAI Images with `ai_cache.sqlite` caching and automatic **E Ink Contrast Guard**), and batch modes (**Apply to All** or **Missing Covers Only**) with full Undo/Redo. The last used style is persisted in settings and exported/imported inside user presets (`.verstopreset.json`).

### Running Conversion
- Choose the target format in the right **Batch Settings** inspector or **Settings** (`EPUB2`, `EPUB3`, `KEPUB`, `KEPUB3`, `AZW3`, `KFX`, `AZW8`, `PDF`, `TXT`, `MD`). For `.cbz` / `.cbr` comics and graphic `.pdf` files, built-in conversion outputs Fixed-Layout `EPUB2` / `EPUB3` / `KEPUB` / `KEPUB3` and multi-page `PDF` without requiring `fb2cng` (see [Chapter 3](#3-comics-manga--input-pdf-studio-cbz-cbr-pdf)).
- Click **Convert** (`Cmd+Enter` / `Ctrl+Enter` for all, or `Shift+Cmd+Enter` / `Ctrl+Shift+Enter` for selected): when rows are checked or selected, only those books are processed (shown on the button's badge); otherwise the entire queue is processed. **Send to Reader** follows the same selection priority and displays a matching count badge.
- Clicking **Cancel** terminates active `fbc` processes immediately. If any books fail, click **Retry Failed** in the summary dialog.

## 3. Comics, Manga & Input PDF Studio (`CBZ`, `CBR`, `PDF`)

Versto includes a standalone pipeline for comics, manga, webtoons, and input PDF documents (powered by `pypdfium2`, requiring no `fb2cng` for graphic editions).

### Input PDFs: Auto-Classification & Import Modes
When you add a `.pdf` file, Versto analyzes its page structure (text layer density vs. full-page rasters and graphics) and picks the optimal route:
- **Auto (`auto`):** text books with a clean text layer are converted into structured FB2 (extracting headings, paragraphs, TOC, and embedded images) and flow through the standard text pipeline with full support for Styles, FB2 Inspector, and Typography; scanned books, comics, and manga PDFs go directly to the graphic comic pipeline.
- **Text Book (`text`):** forces text and structure extraction into FB2.
- **Comic / Scan (`comic`):** forces page rendering via `pypdfium2` with E Ink optimization.

Set the global default under **Settings → Images & Covers → PDF import mode**, or override any queued PDF on the fly from its context menu (re-import as Text Book or Comic / Scan). When converting `PDF → PDF` into the source folder, built-in overwrite protection prevents clobbering the original file.

### Comic Preview Studio
For any comic (`.cbz`, `.cbr`, or graphic `.pdf`) in the queue, open **Comic Preview...** from the context menu:
- **Before / After comparison:** visually inspect the original page side by side with margin trimming, rotation, spread splitting, and E Ink filters applied.
- **Find Spread:** automatically locates the first wide double-page spread in the archive so you can tune spread handling immediately.
- **Double-page spread modes:** *Keep as-is*, *Split into 2 pages* (respecting left-to-right or Manga RTL reading direction), or *Rotate 90°*.
- **Smart vertical webtoon slicing:** slices tall vertical strips into screen-sized pages strictly along uniform gutters between panels without cutting through speech bubbles or artwork.
- **Color E Ink optimization (Kaleido 3) & 4-bit E-Ink dithering (PNG/WebP):** built-in anti-moiré filtering and contrast tuning for Kaleido 3 displays, monochrome Carta profiles, and a **4-bit E-Ink dithering (16 gray levels)** mode encoding pages directly as 4-bit indexed `PNG` or lossless `WebP` (up to 2× smaller files for CBZ/KOReader, Fixed-Layout EPUB/KEPUB, and 4-bit PDF).
- Click **Apply Settings** to save your tuning for conversion and refresh the preview.

### `ComicInfo.xml`, `.cbr → .cbz` Repackaging & Comic Omnibus
- **Read & write `ComicInfo.xml`:** Versto reads and atomically writes `ComicInfo.xml` and covers inside `.cbz` archives; online lookup via **MangaDex**, **AniList**, **ComicVine**, and **Metron** automatically detects Manga `RTL` reading direction.
- **Repackage `.cbr → .cbz`:** convert RAR-based `.cbr` files to open `.cbz` archives directly from the Converter queue or Local Folder context menu.
- **Comic Omnibus:** select 2 or more `.cbz` / `.cbr` issues → **Merge into Omnibus (N)...** to combine them into a single `.cbz`, Fixed-Layout `.epub` / `.kepub.epub`, or `.pdf` volume with an automatic per-issue table of contents.

## 4. Web-to-Ebook: Articles by URL, Digests & "Send to Versto" Extension

Versto turns web articles, longreads, and curated link lists into clean e-books (complete with images, author/source metadata, and your CSS styles) stripped of navigation chrome, banners, and ads.

### Fetching by URL: Single Article & Digest / Omnibus
Click **Web Clipper** on the Converter toolbar (`Cmd+Shift+U` / `Ctrl+Shift+U`) or drag a link, selected list of URLs, or `.webloc` / `.url` shortcut directly into Versto:
- **Single article:** extracts the title, author, publication date, clean body text, and images into an `.fb2` file.
- **Digest / omnibus (multiple URLs):** click **Paste from Clipboard** to load a newline-separated list of links and compile them into a single omnibus digest with a per-article table of contents.
- **Actions:** choose **Add to Queue** (for editing, cleaning, or batch conversion) or **Send to Reader** (immediate conversion with your active profile and delivery to the configured e-reader).

### Periodicals Tab: RSS/Atom, Substack, Web Clipper & Auto-Digests
All saved web articles (including legacy URL Library items, migrated automatically) and RSS/Substack subscriptions live in the dedicated **Periodicals** tab in the Activity Rail:
- **RSS / Atom / Substack Subscriptions & OPML:** add blogs and newsletters via **+ Subscription** (with automatic feed discovery from site URLs), organize them into folders, and import/export via **OPML 2.0**.
- **Full-Height Reading Stream, Built-In Article Reader, Reading Focus & Digest Manager Dialog:** the center Reading Stream spans the full column height and supports extended multi-selection (`Cmd/Ctrl`-click, `Shift`-click) for batch queue-toggling, marking read, and archiving. The right column hosts a theme-aware HTML Article Reader with font scaling (`A−` / `100%` / `A+` from 80% to 160%, synced with **Settings → Delivery → Periodicals & Auto-Digests**), a **Fetch Full Text** button (background full-article extraction cached in local SQLite), and **Reading Focus** mode (collapses the left and center panels, centers readable text up to 760 px, adds Previous/Next article navigation, and exits with `Esc`). Digest queue, auto-digests, and issue history live in a separate non-modal **Digests** dialog opened via the badge counter button in the stream header. You can still collapse the Reading Stream anytime from the toolbar or settings; visibility persists across restarts.
- **Manual & Automated Digests:** build digests on demand from the queue or configure scheduled **Auto-Digest recipes** (daily, weekly, or specific weekdays) with isolated background conversion into the recipe's target format (EPUB, KEPUB, AZW3, KFX, PDF, etc.) and direct delivery via Email, WebDAV, KOReader, SFTP, or reMarkable without requiring a connected USB reader or adding items to the Converter queue, plus deferred USB delivery when a reader is plugged in (`pending_usb`), sequential queuing when multiple recipes trigger simultaneously, and automatic publishing to the built-in **OPDS 1.2** (`/opds/digests`) and e-ink **Web Shelf** (`/digests`).
- **Canonical URL deduplication:** re-sending the same article URL (even with UTM parameters or hash fragments) is matched by its canonical URL to prevent duplicates.

### "Send to Versto" Browser Extension (MV3)
The repository includes the official Manifest V3 extension under `extensions/send-to-versto/` for **Chrome / Chromium / Edge**, **Firefox**, and **Safari**, enabling one-click capture of the active tab (including logged-in/paywalled articles read directly from the browser DOM):
1. Open **Settings → Browser Extension** in Versto and enable the local Clipper Bridge.
2. By default, the bridge binds only to **`127.0.0.1:8787`** (`loopback_only`) and requires the **`X-Versto-Clipper-Token`** header (you can switch to `lan_full` to accept clips from other devices on your local network).
3. Copy the token into the extension's options page (full installation steps are in `extensions/send-to-versto/README.md`).
4. **Status & offline queue:** bridge status is shown in the System Tray / macOS Menu Bar. If Versto is closed, the extension queues clipped articles locally and delivers them automatically once Versto starts.

## 5. FB2 Structure Inspector & `--debug` Reports

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/crops/crop-inspector-cleaner-v218-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/crops/crop-inspector-cleaner-v218-light-en.webp">
  <img alt="Versto — Book Inspector & Cleaner" src="https://versto.pashka.eu/assets/images/crops/crop-inspector-cleaner-v218-dark-en.webp" width="820">
</picture>

During import, each book runs a lightweight pre-flight check: XML defects, missing covers, or empty title/author are flagged with **`⚠ N`** in the Status column.

Right-click any book and select **FB2 Inspector...** for a full audit:
- **Summary & Checks:** declared encoding, XML size, strict/recovered XML status, chapter/paragraph/footnote counts, and diagnostic warnings. XML syntax errors include pinpoint line/column coordinates and the offending snippet.
- **Table of Contents (TOC) & Chapter Structure Editor:** interactive nested chapter tree paired with a block/paragraph preview of the selected chapter. Rename chapters (via button or double-click), merge a chapter with the previous one (**Merge ↑**), split a chapter at any selected paragraph or subtitle (**Split**), adjust nesting depth (**← Outdent** / **→ Indent**), reorder chapters (**↑** / **↓**), delete unwanted sections (with automatic orphan image cleanup), and undo edits inside the dialog. Edits can be applied non-destructively to the queue overlay (with Undo/Redo and live OPDS/Wi-Fi sync), written back atomically to `.fb2` / `.fb2.zip`, or exported as a clean `.fb2`.
- **Images:** table of embedded `<binary>` items with pixel dimensions, file size, and badges (`cover`, `> 2 MB`, `Corrupted`).
- **Cleaner (N), Custom Rules & Batch Cleanup:** detects promotional sample stubs (“Thank you for downloading this free sample”, LitRes / MyBook / Author.Today promos), chapter-end “From the Author” notes, online library watermarks, and annotation spam with surrounding context preview and false-positive size/position guards. Click **Rules...** to open the Rules Manager (`user_rules.json`), where you can toggle or adjust confidence on built-in rules, create custom ReDoS-safe regex rules with a live pattern tester, and import/export rule sets as JSON. The queue context menu (for single or multi-book selection) provides a **Clean → Review... / All / High Confidence** submenu: **Review...** opens the Batch Book Cleaner dialog with a dedicated tab per book, while **All** and **High Confidence** clean the selected books immediately in the background with progress tracking and single-step Undo/Redo. Supports **Apply** (non-destructive session overlay with `✦ Cleaned` badge and live OPDS/Wi-Fi sync), **Save Source** (for `.fb2` / `.fb2.zip`), **Export FB2...** (for FB3/EPUB/DOCX/TXT/MD/MOBI), and optional removal of unused images referenced only by deleted promo blocks.
- **Typography (Text Corrector):** merges broken OCR paragraphs (including hyphenated line-wraps while preserving compound words and inline XML markup, without touching poems, dialogues, headings, or footnotes), normalizes dialogue dashes (`—\u00a0` and direct-speech attribution dashes), fixes stray spaces, ellipses (`…`), spaced dashes, and Russian guillemets (`«…»`, `„…“`) while protecting URLs, and offers optional homograph-free Russian yofication (`е → ё`). Includes a chapter-aware Before/After preview and combines seamlessly with the TOC Editor and Cleaner when applying to the queue (with Undo/Redo & live OPDS/Wi-Fi sync), saving to source `.fb2`/`.fb2.zip`, or exporting `.fb2`.
- **Repair & Optimize FB2:** when broken XML, corrupted `<binary>` entries, or `> 2 MB` images are detected, click **Repair & Optimize FB2** to repair XML to clean UTF-8, remove empty/corrupted attachments, downsize oversized images, and atomically write back to the source file.
- **Convert with `--debug`** *(Studio mode)*: runs conversion with `--debug` to produce a `*_fbc-report.zip` diagnostic archive next to the output file.

## 6. Styles Tab: Visual CSS & Font Manager

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/themes/modern-styles-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/themes/modern-styles-light-en.webp">
  <img alt="Versto — Styles Tab (Split View with Live Preview)" src="https://versto.pashka.eu/assets/images/themes/modern-styles-dark-en.webp" width="850">
</picture>

The Styles tab uses a three-pane Vellum-inspired layout where every change auto-saves to `ebook_styles.css` and updates the live E-Ink preview stage immediately:
- **Left Column (collapsible) — Style Themes:** 5 built-in lightweight style themes (*Classic*, *Minimal*, *Vintage*, *Academic*, *Magazine*) plus your own custom styles (`+ New`). They adjust only typography, margins, drop caps, and vignettes without touching your device profile, output format, or delivery settings. The **Book / Sample** source switcher and queue book selector are pinned at the bottom.
- **Center Column — Segmented Tabs (Basic | Elements | CSS):**
  - **Basic:** visual mini-cards for chapter headings and drop caps, body font picker (each entry renders in its own typeface with an “Aa” preview), base font size (`8pt–24pt`), line-height slider, quick toggles (*Justify*, *First-line indent*, *Hyphenation*), and an interactive **page margins** diagram.
  - **Elements** *(single-open accordion, Studio mode)*: title/author/`H2–H5` headings, body text & paragraph margins (including negative values), **Book Vignettes & Ornaments** (6 visual mini-cards, 4 monochrome CC0 vector packs, per-slot configuration, and SVG/PNG/JPEG/WebP import), annotations/epigraphs/poems/footnotes, illustrations & **Reader Display** profile (`Carta`, `Kaleido 3`, `Gallery 3`), plus the **Font Drop Zone** (`.ttf`, `.otf`, `.woff`, `.woff2`).
  - **CSS** *(Studio mode)*: **Custom CSS** editor with syntax highlighting, live brace-balance validation, enable toggle, collapsible generated CSS viewer, and **Copy CSS**.
- **Right Stage — Live E-Ink Reader Frame:** toggleable e-reader silhouette (`Kindle Paperwhite`, `Kindle Scribe`, `Kobo Libra Colour`, `PocketBook InkPad 4`, `ONYX BOOX`, `reMarkable Paper Pro`, or frameless mode), quick **E-Ink / Paper / Dark** render switcher, font scale (`A− / 100% / A+`), fullscreen two-page spread, JS-free **Inspector** (clicking a heading, drop cap, vignette, or paragraph in the preview jumps straight to its editor section), and a single primary **Convert** button.
- **Streamlined Basic mode:** keeps the Basic tab front and center alongside a one-click **All style options (Studio)** card.

## 7. Preview Tab: Live Book Spread

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/themes/modern-preview-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/themes/modern-preview-light-en.webp">
  <img alt="Versto — Fullscreen Two-Page Book-Spread Preview" src="https://versto.pashka.eu/assets/images/themes/modern-preview-dark-en.webp" width="850">
</picture>

Preview renders either your **currently selected book** (full-bleed cover with spine shadow on the left page, title/annotation/epigraph/opening chapter on the right) or a **comprehensive style sample**.
- When 2 or more books are in the queue, a quick book switcher appears in the top bar in **Selected Book** mode so you can step through queued books without leaving Preview.
- Uses native **WebKit (WKWebView)** on macOS and **Edge WebView2** on Windows.
- Toggle **Simulate E Ink Display** to preview how covers and pages will render on the selected physical e-ink display type (synced with Styles and device presets).
- Click **Open in Browser** to export and inspect the preview in your default browser.

## 8. Settings Tab: Device Profiles, Presets & Plugins

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/themes/modern-settings-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/themes/modern-settings-light-en.webp">
  <img alt="Versto — Settings Tab (9 Categories & AI & Plugins)" src="https://versto.pashka.eu/assets/images/themes/modern-settings-dark-en.webp" width="850">
</picture>

The Settings tab is organized into a **category sidebar** (all **9 categories** in **Studio** mode; **5 core categories** in **Basic** mode — *General*, *Profile & Format*, *Delivery*, *Browser Extension*, and *Library* — with an **All settings (Studio)** button at the bottom of the sidebar) and an **instant cross-category search bar** matching titles, descriptions, and section headers (during search, sidebar categories display counter chips with the number of matching settings). Binary switches are standardized as clear **Off / On** toggles:
- **General:** interface appearance (theme, language, and **Basic / Studio** interface mode), user presets, and output file saving.
- **Profile & Format:** device profile, target format, screen/DPI dimensions, filename template builder (*Default*, *Custom*, and *Keep original*), filename transliteration, format-specific options (`AZW3`, `KFX`, `MD`), conversion threads, and legacy ZIP compatibility.
- **Text & Structure:** three focused cards — *Typography & Footnotes*, *Table of Contents & Annotation*, and *Book Title & Page Map*.
- **Images & Covers:** raster format, SVG rasterization, transparency removal, image optimization & JPEG quality, illustration scale factor, baseline JPEG, cover generation/omission, input **PDF import mode** (`Auto / Text Book / Comic / Scan`), and `CBZ`/`CBR` comic conversion options (fit pages to reader screen, auto-trim margins, double-page spreads, Kaleido 3 anti-moiré, **4-bit E-Ink dithering PNG/WebP**, and Manga RTL reading direction).
- **Delivery:** direct and network device delivery (`MTP`, `USB`, `Folder + Kobo DB`, `reMarkable`, `WebDAV`, `SFTP`, `KOReader Wi-Fi`), built-in Wi-Fi / LAN + OPDS server (including **KOSync** server), and email delivery (`SMTP`).
- **Browser Extension:** enable the local **Send to Versto** Clipper Bridge, choose bind mode (`loopback_only` on `127.0.0.1:8787` or `lan_full`), generate/copy `X-Versto-Clipper-Token`, and set the default action for incoming clips.
- **Auto-Convert & Lookup:** watch folders, system tray / Menu Bar icon, and online metadata & cover lookup.
- **Library:** Library tab toggle, metadata policy on export from Library (Library priority / Fill missing / File only), Library output folder, `user_state.db` location, JSON/CSV backup & export, and custom shelf management.
- **AI & Plugins** *(visible in Studio mode)*: optional intelligent layer — configure local servers (**Ollama** with a configurable `Auto / 2048 / 4096 / 8192` context window for X-Ray, Word Wise, and Cover Studio prompts, **LM Studio**, **ComfyUI / Flux**, **Automatic1111 / Forge**), cloud APIs (**OpenAI**, **OpenRouter**, **Google Gemini**), and **10 TTS → `.m4b`** audiobook engines (**Qwen3-TTS**, **F5-TTS Russian**, **Chatterbox**, **XTTS v2**, **Ollama TTS (Phonon / LFM3)**, **Kokoro**, **Piper ONNX**, **Silero**, **Edge-TTS**, OS System TTS), built-in **Voices & Servers Manager...** (1-click Piper voice downloader + Docker/MLX wizard), **Reference Voices Manager** for voice cloning, Russian text normalization / `RUAccent`, connection tests, `ai_cache.sqlite` cache, and external plugin management. For step-by-step AI setup instructions, see **[AI_GUIDE_EN.md](AI_GUIDE_EN.md)**.

Irrelevant controls are **hidden automatically** (`AZW3`/`KFX`/`MD` options appear only when that format is selected, Google Books API key and OPDS fields appear only when those providers are checked, the custom output folder appears only in Custom folder mode, the **AI & Plugins** category appears only in Studio mode, and tray / Library sub-options appear only when enabled).

- **User Presets (Settings + CSS):** save complete conversion + CSS bundles as `.verstopreset.json` (existing `.fbcpreset.json` files are automatically migrated and remain importable), switch with **Apply**, or update with **Save...**. Secondary actions (**Delete**, **Restore Default**, **Export...**, **Import...**) are grouped in a compact **`⋯`** menu button (SMTP credentials and local paths are automatically stripped).
- **Device Profiles:** 8 built-in e-reader profiles (**Kindle Paperwhite 2024**, **Kindle Scribe 2022/2024/2025/Colorsoft**, **Kobo Libra Colour**, **PocketBook InkPad 4**, **ONYX BOOX Go 10.3**, **reMarkable Paper Pro**) + **PDF A5**.
- **Visual Template Builders:** drag and drop metadata pills (`Last Name`, `First Name`, `Series`, `Series Abbr`, `Series #`, `Title`, `Format`) and separators for both:
  - **Output filename template** (`output_name_template` — under *Profile & Format*; supports *Default*, *Custom*, and *Keep original* to preserve the source filename);
  - **E-reader library title template** (`metainformation.title_template` — under *Text & Structure*).
- **Typography & Navigation (`fb2cng`):** footnotes mode (linked / popup / renumbered), soft hyphenation, drop caps, direct speech/dash/dialogue typography, separate annotation page & annotation-in-TOC, visible TOC placement (`None / Before / After`), TOC hierarchy (`Normal / Old Kindle / Flat`), untitled chapters in TOC, **EPUB Page Map** with Adobe DE compatibility, legacy ZIP compatibility, and illustration scale factor (`0.5–2.0`).
- **Conversion Threads:** `Auto`, `1`, `2`, or `4` parallel `fb2cng` workers.
- **Online Metadata & Cover Lookup:** choose active catalogs (**FantLab**, **LitRes**, **Open Library**, **MangaDex**, **AniList**, **ComicVine**, **Metron**, **Google Books**, **OPDS**, plus external plugins), optionally enter your Google Books and ComicVine API keys, Metron account credentials, and a custom OPDS catalog (secrets are stored securely in system Keychain / `keyring`).

### External Catalog & Metadata Plugins (Plugin API v1)
Versto supports third-party Python plugins to add new metadata/cover providers and online catalog sources without modifying application code:
- **Installation:** place a plugin directory containing `plugin.json` inside the `plugins/` folder of Versto's user data directory, then reload plugins in **Settings → AI & Plugins** (Studio mode).
- **Isolation & reliability:** plugins follow the **Plugin API v1** contract with isolated settings and secrets; an error in one plugin will not destabilize the main application.
- For the complete manifest specification, API reference, and sample plugins, see **[PLUGINS_EN.md](PLUGINS_EN.md)**.

### Connecting a Custom OPDS Catalog (Flibusta Example)
The universal OPDS provider works with any standard **OPDS (Atom XML + OpenSearch)** catalog — both self-hosted servers (**Calibre-Web**, **Kavita**, or a local `archiveopds` instance on a NAS over `http://` or `https://`) and public OPDS libraries.

Example setup for **Flibusta**:
1. Open **Settings → Auto-Convert & Lookup → Online Metadata & Cover Lookup**.
2. Enable **OPDS** under **Search providers** (the OPDS configuration fields will appear).
3. In **Custom OPDS catalog URL**, enter the root OPDS catalog address:
   - `https://flibusta.is/opds` (Versto automatically discovers the OpenSearch template),
   - or enter a direct search URL template: `https://flibusta.site/opds/search?searchTerm={searchTerms}&searchType=books`.
4. Leave **Username** and **Password** blank for public search (fill them in only for Basic Auth protected catalogs such as private Calibre-Web / Kavita servers).
5. Click **Fetch Online** on the cover panel — **OPDS** will appear alongside the other active catalogs.

> **Note:** if direct access to a domain is restricted in your region, use an accessible mirror, VPN, or a self-hosted OPDS server on your local network (e.g., `http://192.168.x.x:8083/opds`).

## 9. Device Delivery, Two-Way Sync, KOSync & Watch Folder

### Email Delivery (SMTP)
In **Settings → Delivery → Email Delivery**:
1. Enable **Auto-send converted files**.
2. Enter your SMTP host, port (`465` for SSL or `587` for STARTTLS), encryption, username, app password, and recipient address (e.g. your `@kindle.com` address).
3. Click **Send Test Email** to verify connectivity.

Passwords are stored in your OS secret vault (**macOS Keychain** or **Windows Credential Manager**). Large batches are automatically split into **20 MB** email chunks.

### Direct & Network Device Delivery (MTP / USB / Kobo DB / reMarkable / WebDAV / SFTP / KOReader)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/themes/modern-reader-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/themes/modern-reader-light-en.webp">
  <img alt="Versto — Dynamic Reader Tab (Kindle Scribe MTP)" src="https://versto.pashka.eu/assets/images/themes/modern-reader-dark-en.webp" width="850">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/crops/crop-wifi-opds-v218-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/crops/crop-wifi-opds-v218-light-en.webp">
  <img alt="Versto — Built-in Wi-Fi / QR & Mini-OPDS 1.2 Server" src="https://versto.pashka.eu/assets/images/crops/crop-wifi-opds-v218-dark-en.webp" width="780">
</picture>
In **Settings → Delivery → Device Delivery** (as well as via **Send to Reader** in Converter/Library and **Watch Folder** rules):
- **MTP (Kindle)** uses Versto's built-in MTP engine (**Windows Portable Devices (WPD)** on Windows and system **`libmtp`** on macOS — no external delivery binaries required) for modern Kindles (Scribe, Paperwhite 12, Colorsoft), and **USB (Kindle)** for legacy USB mass-storage Kindles.
- **Reader Folder + Native Kobo DB Driver (`KoboReader.sqlite`):** copies converted e-books and comics (`.epub`, `.azw3`, `.kfx`, `.azw8`, `.pdf`, `.mobi`, `.cbz`) and `.apnx` sidecars to a mounted Kobo / PocketBook / ONYX BOOX folder. When `.kobo/KoboReader.sqlite` is detected, Versto automatically creates a backup (`KoboReader.sqlite.fbc.bak`), writes series metadata on the **very first plug-in** (no double-plug cable reconnection required), and creates/updates Kobo collections/shelves by **Series**, **Genre**, or **Series & Genre**.
- **reMarkable (USB Web / SSH / Cloud API):** sends optimized `PDF` and `EPUB` files directly via the built-in USB Web Interface (`10.11.99.1`), over SSH/SFTP (native `xochitl` document bundle with custom SSH port, target folder display/reset, and optional automatic UI reload after upload), or via HTTPS Cloud API (compatible with `rmfakecloud`; device token stored in system Keychain / `keyring`).
- **Dynamic Reader Tab with Folder Tree:** whenever a physical e-reader is connected via USB, MTP, or reMarkable (USB Web / SSH), the **Reader ●** tab appears automatically with free/total storage info (including reMarkable over SSH), active preset/profile switcher (plus mismatch banners), a resizable **Folders on Reader** tree panel on the left (showing all folders including empty ones, `+`/`−` subfolder indicators, book counts, an **Include subfolders** toggle, creating/renaming/moving/deleting folders, direct upload into the selected folder, and right-click target upload folder assignment), live search scoped to the selected folder, **On reader** highlighting across Converter and Library, saving copies to disk, direct book upload (**Upload…**), moving books between folders (including drag-and-drop onto folders in the tree), renaming books (for USB drives and reMarkable over SSH), and book deletion (for USB/MTP and reMarkable over SSH, including **Trash**, restore, **Empty Trash**, and **Reload UI**).
- **WebDAV (Nextcloud / Synology NAS / PocketBook / Boox):** uploads books with automatic directory creation (`MKCOL`) and size-based skip (`HEAD`); passwords are stored in the OS secret vault.
- **SFTP (OpenSSH):** batch transfers books to a home NAS or server using system `sftp` with SSH key or `ssh-agent` authentication.
- **KOReader Wireless Push:** sends books with metadata over Wi-Fi using the native **Calibre Wireless Device** TCP/UDP protocol (port `9090`, optional password challenge) or direct HTTP multipart push.
- **Built-in Wi-Fi / LAN Server & Mini-OPDS 1.2 (“Wi-Fi / QR” & “OPDS / Wi-Fi”):** click **Wi-Fi / QR** on the Converter toolbar or **OPDS / Wi-Fi** on the **Library** tab to start a local HTTP + OPDS 1.2 / OpenSearch 1.1 server with a QR code and a **Web Shelf (Queue) / OPDS Catalog** mode toggle. In e-ink browsers (Kindle, Kobo, PocketBook, Boox, iPad), browse the converter queue, the **Libraries** tab (`/libraries`) with downloaded and cloud books from all connected libraries (source filter, search, pagination, multi-format downloads, and on-the-fly conversion), and the **Periodicals** tab (`/digests`) with generated digest issues; at `/opds`, **KOReader, PocketBook, KyBook, and Moon+ Reader** connect directly to your local INPX cache, Periodicals digests (`/opds/digests`, working even without an INPX catalog), and books from all connected libraries — local folders, LitRes, Author.Today, external OPDS catalogs, and plugins (unified FTS5 search, Authors, Series, Genres, `user_state.db` shelves & statuses, lazy covers, all downloaded book formats, native FB2/FB3 streaming from INPX/ZIP, and on-the-fly conversion) with zero Docker setup. When **Cloud books on demand** is enabled (on by default), undownloaded DRM-free books from online libraries display a **`☁ Cloud`** badge and are automatically downloaded to your computer, persisted in the library cache, and streamed to the requesting device (with concurrent-request deduplication and bounded parallel downloads). **128-bit token authentication is enabled by default** (embedded automatically in the QR code; Basic Auth via Keychain / `keyring` or open access on a trusted LAN are also available). Supports **background mode** (keep running after closing the QR dialog with live queue sync, System Tray / macOS Menu Bar controls, and optional autostart on launch), with all options (port, OPDS toggle, cloud books on demand, background mode, autostart, authentication, LAN-only filter) configurable under **Settings → Delivery → Built-in Wi-Fi / LAN & OPDS Server**.
- Use **Test Connection** and **Dry Run** to verify connectivity and preview changes without writing to the target.

### Two-Way Reader Sync (“Pull Progress”) & KOSync Server
Versto not only pushes books to your e-reader, it also pulls reading progress, “Read” status, highlights, and notes back into `user_state.db`:
- **Pull Progress button** on the dynamic **Reader** tab reads data from the connected device and matches it to your library:
  - **Kobo:** reading progress, highlights, and notes from `KoboReader.sqlite`;
  - **Kindle (USB / MTP):** highlights and notes from `My Clippings.txt` (automatically parsing title, author, and location);
  - **PocketBook:** progress and annotations from the reader's local database;
  - **KOReader:** `.sdr` sidecar files (progress, bookmarks, and highlights).
- **Built-in KOSync Server (part of the LAN server):** syncs reading progress with **KOReader** over Wi-Fi in real time without third-party cloud servers. Point KOReader's *Progress Sync* plugin to your local Versto LAN server — reading percentage and book status update automatically in `user_state.db`.

### Watch Folder Mode & System Tray / macOS Menu Bar

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/crops/crop-watch-folder-v218-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/crops/crop-watch-folder-v218-light-en.webp">
  <img alt="Versto — Watch Folder Rule (Book Preparation)" src="https://versto.pashka.eu/assets/images/crops/crop-watch-folder-v218-dark-en.webp" width="760">
</picture>
In **Settings → Auto-Convert & Lookup → Auto-Conversion (Watch Folders) & Tray**:
- Add **multiple watched folders simultaneously** (e.g., `ToKindle` and `ToKobo`), linking each on the **General** tab to its own conversion preset, delivery method (**Folder**, **Email**, or **Reader**), and source post-action (**Move to Processed folder**, **Keep in place**, or **Move to Trash**).
- On the **Book Preparation** tab, each rule can independently enable:
  - **Auto-Repair** — repairs malformed FB2 XML, removes corrupted `<binary>` entries, and optimizes oversized images before conversion.
  - **Auto-Clean** — automatically removes promotional blocks and watermarks (*Off*, *High-confidence rules only*, or *All matched rules*, respecting custom `user_rules.json`).
  - **Auto-Typography** — automatically merges broken OCR paragraphs, normalizes dialogues and punctuation, and optionally applies homograph-free Russian yofication before conversion.
  - **Online Auto-Lookup (Auto-Enrich)** — *Off*, *Missing cover only*, or *Empty fields & cover*, with selectable match accuracy (**Strict** `0.92`, **Balanced** `0.88`, **Relaxed** `0.80`), provider selection, and per-batch session caching.
  - **Cover Studio Fallback** — automatically generates a typographic cover with the selected template (and optional series color consistency) if no cover was found.
  - **Write repairs and cover back to the source file** — disabled by default so source files remain untouched (all changes apply to a temporary copy).
- Incoming `.fb2`, `.fb3`, `.zip`, `.epub`, `.mobi`, `.prc`, `.azw`, `.azw3`, `.docx`, `.txt`, `.md`, `.cbz` / `.cbr` comics, and input `.pdf` files are converted in an isolated background environment (without modifying the main window's active settings or queue), with partial-download protection (`.crdownload`, `.part`, `.tmp`) and multi-layer `EPUB → EPUB` / `PDF → PDF` / `MD → MD` / `TXT → TXT` loop protection (ignoring nested custom output directories, tracking generated outputs in `watch_state.json`, and guarding in-place overwrites). Coalesced OS notifications include non-zero preparation counters (e.g., `To Kindle: 3 book(s) ready (Folder) • repaired: 1, enriched: 2, covers created: 1`).
- Enable **System tray / Menu Bar icon** for background status, pause/resume, folder shortcuts, and recent history; macOS includes an optional **Hide Dock icon when minimized** toggle, and both macOS and Windows support opt-in **Launch at system login** (disabled by default).

#### Watch Folder JSON Schema (`watch_folders` in `settings.json`)
Watch Folder rules are stored in the `watch_folders` array inside `settings.json`. Example rule object:

```json
{
  "id": "a1b2c3d4e5f6",
  "enabled": true,
  "name": "To Kindle",
  "folder": "/Users/name/Downloads/ToKindle",
  "recursive": false,
  "preset_name": "Kindle Paperwhite (2024)",
  "delivery_mode": "folder",
  "output_dir": "",
  "email_to": "",
  "device_sync_mode": "",
  "device_sync_target": "",
  "post_action": "move_processed",
  "auto_repair": true,
  "auto_clean_mode": "high",
  "auto_typography_enabled": false,
  "auto_typography_ocr": true,
  "auto_typography_dialogues": true,
  "auto_typography_punct": true,
  "auto_typography_yoficate": false,
  "auto_enrich_mode": "empty_only",
  "enrich_min_confidence": 0.88,
  "enrich_providers": ["fantlab", "litres", "openlibrary"],
  "enrich_timeout_sec": 10.0,
  "fallback_cover_enabled": true,
  "fallback_cover_template": "eink_minimal",
  "fallback_cover_series_color": true,
  "write_back_source": false
}
```

| Field | Type / Values | Description |
| :--- | :--- | :--- |
| `id` | `string` | Unique rule identifier (auto-generated). |
| `enabled` | `bool` | Whether watching is active for this folder. |
| `name` | `string` | Display name shown in the table, tray menu, and notifications. |
| `folder` | `string` | Absolute path to the watched directory. |
| `recursive` | `bool` | Watch nested subdirectories (`Processed/`, `Failed/`, `Converted/` are always excluded). |
| `preset_name` | `string` | Preset name or `"__current__"` to use current app settings. |
| `delivery_mode` | `"folder"` \| `"email"` \| `"device_sync"` | Delivery target for converted books. |
| `output_dir` | `string` | Destination folder when `delivery_mode` is `"folder"` (empty defaults to `Converted/` inside `folder`). |
| `email_to` | `string` | Recipient override when `delivery_mode` is `"email"` (empty uses global email recipient). |
| `device_sync_mode` | `""` \| `"mtp"` \| `"usb"` \| `"folder"` \| `"remarkable"` \| `"webdav"` \| `"sftp"` \| `"koreader"` | Reader sync mode override (`""` uses global setting). |
| `device_sync_target` | `string` | Target path on the reader (empty uses global setting). |
| `post_action` | `"move_processed"` \| `"keep"` \| `"trash"` | Action taken on source files after successful conversion (failed files move to `Failed/`). |
| `auto_repair` | `bool` | Enable automatic FB2 XML repair and image optimization before conversion. |
| `auto_clean_mode` | `"off"` \| `"high"` \| `"all"` | Auto-Clean mode (`"high"` for high-confidence rules only, `"all"` for all matched rules). |
| `auto_typography_enabled` | `bool` | Enable automatic Typography correction before conversion. |
| `auto_typography_ocr` | `bool` | Merge broken OCR paragraphs and hyphenated line-wraps. |
| `auto_typography_dialogues` | `bool` | Normalize dialogue dashes and direct-speech attribution. |
| `auto_typography_punct` | `bool` | Clean stray spaces, ellipses, dashes, and guillemets. |
| `auto_typography_yoficate` | `bool` | Apply homograph-free Russian yofication (`е → ё`). |
| `auto_enrich_mode` | `"off"` \| `"cover_only"` \| `"empty_only"` | Online metadata & cover auto-lookup mode. |
| `enrich_min_confidence` | `float` (`0.50`–`0.99`) | Minimum match confidence (`0.92` strict, `0.88` balanced, `0.80` relaxed). |
| `enrich_providers` | `string[]` | Active lookup providers: `fantlab`, `litres`, `openlibrary`, `googlebooks`, `opds`, etc. |
| `enrich_timeout_sec` | `float` (`3.0`–`30.0`) | Per-request network timeout in seconds. |
| `fallback_cover_enabled` | `bool` | Generate a Cover Studio cover when the book still has no cover. |
| `fallback_cover_template` | `string` | Cover Studio template: `classic_serif`, `eink_minimal`, `series_edition`, `modern_band`, `chronicle`. |
| `fallback_cover_series_color` | `bool` | Use deterministic per-series cover colors (`auto_series`). |
| `write_back_source` | `bool` | Atomically write repairs, enriched metadata, and generated covers back to the source FB2/ZIP (and metadata/cover back to `.fb3`, `.epub`, `.docx`, `.md`, `.cbz`). |

#### Cover Studio JSON Schema (`cover_studio_spec` in `settings.json` & `.verstopreset.json`)
Cover Studio preferences are stored under `cover_studio_spec` in `settings.json` and automatically preserved in `settings.cover_studio_spec` inside `.verstopreset.json` user presets:

```json
{
  "template_id": "eink_minimal",
  "palette_id": "auto_series",
  "custom_bg": "",
  "custom_fg": "",
  "custom_accent": "",
  "title_font": "PT Astra Serif",
  "meta_font": "PT Astra Serif",
  "show_author": true,
  "show_series": true,
  "show_series_number": true,
  "show_genre_badge": false,
  "custom_subtitle": "",
  "eink_profile": "none",
  "output_size": [600, 900],
  "output_format": "JPEG",
  "jpeg_quality": 90
}
```

## 10. Library Tab (INPX), Reading Tracker, Quotes & Shelves

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://versto.pashka.eu/assets/images/themes/modern-library-dark-en.webp">
  <source media="(prefers-color-scheme: light)" srcset="https://versto.pashka.eu/assets/images/themes/modern-library-light-en.webp">
  <img alt="Versto — Local INPX Library, Reading Tracker & Custom Shelves" src="https://versto.pashka.eu/assets/images/themes/modern-library-dark-en.webp" width="850">
</picture>

### Connecting Local INPX & Compressed FLibrary 7z Libraries
1. Open **Settings → Library → Local Library** and turn on **Library tab**.
2. Switch to the **Library** tab, click **+ Add** on the left source rail (or the add button on the empty state screen), and pick the source type:
   - **INPX Library (ZIP)** — classic Flibusta / Lib.rus.ec collections (`.inpx` + `.zip` or custom `.inpx` with `structure.info`);
   - **FLibrary 7z Collection (`.inpx` + `.7z`)** — compressed collections with `.7z` archives and detached covers/illustrations (`covers/*.zip`, `images/*.zip`, including **JPEG XL**). Uses the system `7z` / `7zz` executable (auto-detected or configurable per source) and automatically reconstructs complete `.fb2` files with embedded covers and illustrations when queuing to Converter or sending to an e-reader.
3. Give the library a **custom name** and choose its `.inpx` file. You can connect **multiple INPX libraries** simultaneously — each maintains its own isolated SQLite FTS5 cache for instant browsing across 700,000+ books and switches in one click from the sidebar.
4. Navigate via the left panel (**Authors / Series / Genres / Search**), the two-row alphabet bar, the language selector, and **Hide deleted**. Checked or selected books can be queued in Converter or sent directly via **Send to Reader** (when books are checked, a one-click **Clear (N)** button appears and checked books are preserved across status/shelf filter changes).

### Reading Tracker & Custom Shelves (`user_state.db`)
All personal reading data is stored in an independent SQLite database **`user_state.db`** (WAL mode) completely isolated from library caches — reindexing or updating your `.inpx` catalog never overwrites statuses, ratings, notes, quotes, or shelves.
- **Filter bar above the tree:** filter books by reading status (**All / Unread / Want to Read / Reading / Read / Dropped**) and by custom shelf, combining seamlessly with search, alphabet bar, language, and deleted-book filters.
- **Status markers & series progress:** the book tree displays theme-aware markers (`✔` with subtle text dimming for *Read*, blue `◉` + `%` for *Reading*, amber `★` for *Want to Read*, gray `⊘` for *Dropped*) without conflicting with emerald `✓ On reader` highlights. Series nodes display a **`[read / total]`** progress badge whenever at least one book in the series is tracked.
- **Bottom book card controls:** change status (automatically stamps start date on first *Reading* and finish date on *Read*), set an interactive **1–5 star rating** (click the active star again to clear), toggle custom **Shelves** or create a new shelf on the fly, and type a personal note with automatic debounced saving.
- **Tree context menu (right-click):**
  - on books: **Reading Status → …**, **Shelves → …**, and **Quotes & Notes...** (with a count badge for saved highlights);
  - on series: **Mark entire series as Read** (asks for confirmation when a series has more than 20 books), **Add unread series volumes to Converter** (queues only books whose status is neither *Read* nor *Dropped*), and **Clear series statuses**.

### Smart Shelves (Rule-Based Dynamic Shelves)
In addition to manual shelves, Versto supports **Smart Shelves** stored in `user_state.db` (schema v3, included in JSON backups) that dynamically gather books across all connected sources (INPX, local folders, Web Clipper, online libraries) using custom rules:
- **Built-in presets & rule builder:** open **Library → `…` menu → Smart Shelves…** to create a shelf from scratch or start from presets (*Unread in Series*, *Comics Not on Reader*, *Short Articles < 15 min*, *With Highlights*, *Top Rated 4–5★*, etc.). Combine **AND / OR** conditions on reading status, rating, progress, highlights, notes, series, author, genre, language, format, media type, reading time, manual shelves, source, and **On reader** status, with live match preview and custom sorting.
- **Offline "Not on Reader" matching:** whenever a reader is scanned or books are deleted/restored on it, Versto persists a device inventory snapshot (`device_inventory`) in `user_state.db`. While the reader is connected, smart shelves use live device keys (*Live*); when disconnected, they seamlessly fall back to the last saved snapshot (*Snapshot*).
- **Local UI, OPDS & Web Shelf:** smart shelves appear in the Library source rail and source dropdown (with inline filtering and batch Send to Converter / Send to Reader actions), and are automatically exposed in the built-in OPDS server under **`/opds/shelves`** (`✦ <Name>`, `/opds/shelves/smart/<id>`) and as filter pills on the Web Shelf (**`/libraries?smart=<id>`**).

### Quotes, Notes & Obsidian / Markdown Export
Highlights and annotations pulled from e-readers (Kobo, Kindle, PocketBook, KOReader via **Pull Progress**) or added manually are stored in `user_state.db` linked to each book:
- Open **Quotes & Notes...** from a book's context menu to browse, edit, filter, or remove individual highlights and notes.
- Export quotes to structured **Markdown** with YAML frontmatter (author, title, series, rating, tags/shelves), ready for **Obsidian**, Logseq, or Notion.

### Syncing `user_state.db`, Backups, Library Config Export/Import & Shelf Management
In **Settings → Library → Local Library**:
- **Metadata on export from Library:** choose the default policy when sending books from local or online libraries to the Converter, an e-reader, or via OPDS — **Library priority** (uses catalog author, title, series, number, genres, and language while keeping rich file-only fields such as annotation, translator, publisher, and ISBN), **Fill missing only**, or **File only**. In the Converter queue, you can switch any library book's metadata source at any time via the context menu (**Load Metadata from File** / **Apply Library Metadata**, with full Undo/Redo).
- **Reading tracker database (`user_state.db`):** choose a custom file path inside iCloud Drive, Nextcloud, or Synology Drive to sync your reading tracker across macOS and Windows (your existing DB is safely copied when moving to a new path; click **Default** to restore the standard location).
- **Backup & export:**
  - **Export Backup (JSON) / Import Backup (JSON)** — full backup of statuses, ratings, notes, shelves, **quotes/highlights, and device book links** with **Merge** (resolves conflicts by `updated_at`) and **Overwrite** modes;
  - **Export to CSV** — UTF-8 CSV (`Title, Author, Series, SeriesNum, Status, Rating, DateRead, Shelves, Note`) compatible with spreadsheets, Goodreads, and LiveLib;
  - **Export Library Settings (JSON) / Import Library Settings (JSON)** (also accessible from the Library source rail) — back up or transfer all configured libraries (INPX, FLibrary 7z, Local Folders, Web Clipper, LitRes, Author.Today, OPDS) and general library settings without passwords or tokens, supporting **Merge** and **Overwrite** modes with missing-path warnings.
- **Manage Shelves...:** create, rename, pick custom colors, and delete shelves.

### Local Folders & Online Libraries (INPX, LitRes, Author.Today & OPDS)
The left edge of the **Library** tab features a **collapsible icon-rail sources panel** displaying only the libraries you have connected (Local Folders, one or more INPX / FLibrary 7z libraries, LitRes, Author.Today, OPDS; web articles and RSS/Substack feeds live in the dedicated **Periodicals** tab) alongside **+ Add** and **Export / Import** controls:
- **Local Folder (Books, PDFs & Comics):** connect any local directory on disk (scanned recursively) containing books (**FB2**, **FB2.ZIP**, **FB3**, **FB3.ZIP**, **EPUB**, **MOBI/PRC/AZW/AZW3**, **DOCX**, **TXT**, **MD**, **PDF**) and comics (**CBZ**, **CBR**). Supports selecting media types (books and/or comics), configuring a path and filename template with live preview (including **Keep original filename (root folder)**), folder verification, automatic extraction of embedded metadata (`ComicInfo.xml` for CBZ, FB2/FB3/EPUB metadata, and filename parsing fallback), fast incremental rescanning that skips unchanged files, full-text search, media/reader/tracker filtering (**All / Books / Comics / ✓ On reader**, plus **Status** and **Shelf** filters), a bottom preview card (cover art, synopsis, format, size, plus page count and manga RTL badge for comics) with an integrated **Reading Tracker** bar (reading status, 1–5 star rating, custom shelves, and personal notes included in backup and CSV export), direct metadata and cover editing via the context menu (**Edit Metadata & Cover...** with online lookup and Cover Studio, atomic write-back for `.cbz`/`.fb2`/`.fb2.zip`/`.fb3`/`.epub`/`.docx`/`.md`, and instant catalog updates), organizing one or multiple selected files according to the configured path template (**Organize by Template** in the context menu with fresh metadata re-reading, empty subfolder cleanup, instant re-indexing, and tracker/shelf preservation), one-click `.cbr` to `.cbz` repackaging with immediate index registration, **Delete from Disk** in the context menu (with confirmation, file removal, and index cleanup), serving connected local folders, search, covers, and shared shelves over **Wi-Fi / OPDS 1.2** via the built-in server (**OPDS / Wi-Fi** button), and queuing to Converter or direct **Send to Reader** without duplicating files on disk.
- **LitRes (`litres.ru`):** access your purchased DRM-free text books via the built-in browser sign-in (**Sign in via Browser (LitRes)...**) or a browser session (`SID` / cookie stored securely in OS Keychain / `keyring`). Book details (synopsis and remote cover art) load lazily when you select a row, keeping large catalog syncs fast. Supports downloading in all formats supported by Versto (**FB2**, **FB2.ZIP**, **FB3**, **EPUB**, **AZW3**, **MOBI**, **PRC**, **AZW**, **DOCX**, **TXT**, **MD**) with automatic safe unpacking of ZIP-wrapped books; source settings let you choose a preferred download format (with automatic fallback to other available formats), books per page (1–200, default 50), and maximum catalog pages per sync (1–10000, default 100). Each book shows its download-availability status (**Allowed**, **Read online only**, **DRM only**, **Subscribers only**, **Purchase required**, **In cloud**) with hover tooltips; restricted titles are skipped, while audiobooks and comics are filtered out.
- **Author.Today (`author.today`):** connect your personal library via the official REST API with email/password sign-in (supports email 2FA verification; Bearer token stored securely in OS Keychain / `keyring`). Downloads only books where the author explicitly enables official file downloads (online-only titles are flagged with the exact restriction reason) and optionally auto-cleans downloaded `.fb2` / `.fb2.zip` files with the built-in **Cleaner**.
- **OPDS 1.2 / 2.0:** connect public or self-hosted LAN/NAS catalogs (e.g. Calibre-Web, Kavita with opt-in local IP access) using `None / Basic / Bearer` authentication.
- **Storage Layout, Downloads & HTML Export:** adding a new local folder or ready-to-sync online library (or changing a local folder path) automatically scans its contents into the library list. By default, books in local folder libraries and online libraries are organized using the `{author_last} {author_first} {author_middle}/{series}/{serno} - {title}` template (under `online_libraries/<source_id>/` or a per-source custom folder; you can customize the template, choose **Keep original filename (root folder)**, or use your Settings filename builder). During sync and downloads, non-empty book files that already exist in the target folder are automatically linked to the catalog and skipped without re-downloading or creating duplicates. Supports cancellable background catalog sync to `online_libraries_cache.sqlite`, search and status filtering (**All / In Cloud / Downloaded / DRM / ✓ On reader**), live `✓ ` highlighting for books already present on the connected e-reader, an **Open on Website** context menu action, **Select Undownloaded** and **Export HTML...** actions to export undownloaded titles with clickable website links for manual downloading, downloading selected or all available books, queuing downloaded books to the Converter, and direct **Send to Reader** delivery.

#### Available Library Path Template Tags
The path template controls folder layout and file naming when downloading from online libraries and when organizing files in local folder libraries. Use `/` to separate subfolders; the last segment defines the filename (the file extension is appended automatically). Empty tags and dangling separators (extra spaces or dashes) are cleaned up automatically, an empty `{series}` folder is omitted, and a completely empty author segment falls back to `Unknown Author`.

| Tag | Description |
| :--- | :--- |
| `{author}` | Full display name of the author (or multiple authors separated by commas) |
| `{author_last}` | Last name of the primary author (or full name for single-word names) |
| `{author_first}` | First name of the primary author (if present) |
| `{author_middle}` | Middle name / patronymic of the primary author (if present) |
| `{series}` | Book series name (subfolder is skipped when empty) |
| `{serno}` | Zero-padded series number (`01`, `02`, `10`) |
| `{serno_raw}` | Raw series number without leading zeros (`1`, `2`, `10`) |
| `{title}` | Book title |
| `{format}` | Lowercase file format/extension (`fb2`, `fb2.zip`, `epub`, `cbz`, etc.) |
| `{remote_id}` | Book identifier within the source |
| `{year}` | Publication year (if present in metadata) |

## 11. Headless CLI Mode (`versto_cli.py`)

For **Linux / Docker / NAS** servers and headless automation without a desktop environment, Versto ships a standalone CLI (`versto_cli.py`) with zero `PyQt6` dependency.

### Dependencies & Environment Variables
- Requires **Python 3.12+** and the minimal headless requirements:
  ```bash
  pip install -r requirements-headless.txt
  ```
- In headless environments without a system Keychain, pass cloud AI API keys via `VERSTO_LLM_API_KEY` and `VERSTO_IMAGE_API_KEY`.

### Global Flags
- `-V` / `--version` — print Versto version and build number;
- `--data-dir <PATH>` — custom data directory containing `settings.json`, `config.yaml`, `presets/`, and databases;
- `--fbc <PATH>` — explicit path to the `fb2cng` binary;
- `--debug-log` — enable verbose logging.

### Subcommands
| Command | Purpose & Key Options |
| :--- | :--- |
| `convert <inputs...>` | Batch convert books, comics, and PDFs: `--to`, `--out`, `--profile`, `--preset`, `--no-cover`, `--skip-existing`, `--pdf-mode {auto,comic,text}`, `--comic-4bit {off,png,webp}`, `--debug`. |
| `watch` | Run Watch Folder rules from `settings.json` headlessly: `--once` (single pass and exit), `--interval <sec>`. |
| `serve` | Run the built-in Wi-Fi / LAN + OPDS 1.2 + KOSync server: `--bind`, `--port`, `--inpx`, `--auth {none,token,basic}`, `--user`, `--password`, `--token`, `--allow-external`, `--no-opds`. |
| `ai-check` | Test configured AI and TTS backends: `--target {llm,image,tts,all}`. |
| `xray <book>` | Generate X-Ray glossary & Word Wise: `--lang`, `--wordwise`, `--difficulty`, `--out-fb2`, `--kindle-asc`, `--asin`, `--no-llm`. |
| `tts <book>` | Narrate a book into an `.m4b` audiobook: `--out`, `--engine`, `--voice`, `--model`, `--speed`, `--bitrate`, `--chapters`, `--pro`, `--no-cover-studio`. |
| `update-fbc` | Download or upgrade the managed `fb2cng` engine to the pinned release (`v2.3.0`): `--force` (re-download even if up to date). |
| `feeds [refresh\|run-due]` | Headless RSS/Substack refresh and due digest builder (NAS/Docker): `--daemon`, `--interval <sec>`, `--feed-id <id>`, `--recipe-id <id>` (runs that recipe immediately regardless of schedule), `--out <dir>`. |

Example batch conversion with explicit PDF mode:
```bash
python3 versto_cli.py convert ./books/ --to kepub --out ./out/ --pdf-mode auto --skip-existing
```

## 12. Auto-Updates, Themes & Keyboard Shortcuts

- **Navigation, Command Palette & Background Tasks Center:** switch workspaces via the vertical left **Activity Rail** (*Converter*, *Styles*, *Library*, *Periodicals*, plus a dynamic *Reader* icon with a green status dot whenever an e-reader is connected; at the bottom: **Background Tasks**, *Settings*, and *About*). Clicking *Background Tasks* opens an anchored popover showing active tasks (conversion, import, and device sync with progress and cancel buttons), running background services (Wi-Fi/OPDS server, Watch Folders, Web Clipper), and recent task history. The top **Unified Titlebar** houses the centered **Command Palette** (`Cmd+K` / `Ctrl+K` for instant fuzzy search across sections, commands, presets, view toggles, and queued books), left/right sidebar toggles (`Cmd+\` / `Ctrl+\` and `Cmd+I` / `Ctrl+I`), and the theme switcher.
- **Auto-Updates:** checks GitHub Releases automatically (or via **Help → Check for Updates...** / **About**), downloads the exact build for your OS & CPU architecture, and verifies **SHA-256** before installation.
- **Themes & Languages:** 2 theme families (**Modern** and **Golden**) with **Auto / Light / Dark** modes (header `☀ / ☾` toggle) and instant **English / Russian** switching.

### Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Cmd+K` / `Ctrl+K` | Quick jump & actions (Command Palette) |
| `Cmd+\` / `Ctrl+\` | Toggle the left sidebar on the active workspace |
| `Cmd+I` / `Ctrl+I` | Toggle the right inspector / cover / details panel |
| `Cmd+O` / `Ctrl+O` | Add books, comics, and PDFs to the Converter queue |
| `Cmd+Shift+U` / `Ctrl+Shift+U` | Add a web article or digest from URL |
| `Cmd+F` / `Ctrl+F` | Context-aware search on the active tab — Converter, Settings, Library, or Reader (`Esc` clears) |
| `Cmd+,` / `Ctrl+,` | Open Settings |
| `Cmd+Z` / `Ctrl+Z` | Undo last action |
| `Shift+Cmd+Z` / `Ctrl+Y` | Redo |
| `Alt+↑` / `Alt+↓` | Move selected rows up / down |
| `Delete` / `Backspace` | Remove selected books from the queue or connected e-reader |
| `Cmd+Enter` / `Ctrl+Enter` | Convert all books (or submit Edit Book / Batch Edit / Watch Folder dialogs) |
| `Shift+Cmd+Enter` / `Ctrl+Shift+Enter` | Convert selected books only |

## 13. Troubleshooting & Diagnostics

- **I cannot see the "AI & Plugins" settings category, raw CSS editor, all queue columns, or X-Ray / TTS actions:** streamlined **Basic** interface mode may be active. Switch to **Studio** mode in one click using **All settings (Studio)** in Settings, **All style options (Studio)** in Styles, **View → Interface Mode**, or **Settings → General → Interface mode**.
- **A PDF imported as images instead of text (or vice versa):** right-click the book in the Converter queue and re-import it as **Text Book** or **Comic / Scan**. You can also change the default under **Settings → Images & Covers → PDF import mode**.
- **Conversion failure or layout issue:** open **FB2 Inspector...** to check XML (with pinpoint line/column diagnostics) and images, then run **Convert with Debug Report** (Studio mode) to generate `*_fbc-report.zip`.
- **Corrupted `config.yaml` after manual editing or a crash:** on the next launch, Versto automatically regenerates a valid `config.yaml` and preserves the damaged copy in your data directory.
- **Application log & build number:** the **About** tab displays both version and build number (`3.0.0 (build 504)`), and **Open Log** opens `versto.log` (with a **Debug** toggle next to it for verbose diagnostics). Secrets, tokens, and sensitive local paths are automatically redacted in UI error messages.
- **Report a bug:** open an issue in the `PDykun/versto` repository on GitHub with your Versto version/build and relevant lines from `versto.log`.
