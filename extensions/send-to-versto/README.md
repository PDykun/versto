# Send to Versto — Browser Extension (Chrome / Firefox / Safari)

Лёгкое кроссбраузерное расширение (Manifest V3, без внешних JS-зависимостей), которое в один клик отправляет текущую веб-статью, выделенный фрагмент или подборку открытых вкладок напрямую в локальный HTTP-приёмник Versto (`/clipper/v1/*` на `127.0.0.1:8787`).

## Возможности
- **Отправка страницы с готовым DOM** — работает даже за авторизацией / paywall и на SPA-сайтах, а также захватывает same-origin иллюстрации.
- **Отправка выделенного фрагмента** — через popup или контекстное меню («Отправить выделенное в Versto»).
- **Сборка дайджеста вкладок** — объединение выбранных вкладок текущего окна в один FB2-дайджест (право `tabs` запрашивается только при нажатии).
- **Проверка дубликатов** — перед отправкой проверяет канонический URL в Библиотеке URL Versto и предлагает **«Обновить»** или **«Сохранить копией»**.
- **Быстрый выбор режима** — переключение «Библиотека + очередь» ↔ «Только библиотека» прямо в popup.
- **Офлайн-очередь** — если Versto закрыт, ссылки сохраняются в `storage.local` и автоматически доотправляются при следующем запуске Versto.

## Настройка в Versto
1. Откройте **Versto → Настройки → Расширение браузера** (отдельная категория настроек в левом меню).
2. Включите **«Приём статей из браузера»** — по умолчанию Versto поднимает локальный loopback-приёмник `loopback_only` на `127.0.0.1:8787` (при необходимости можно переключить режим привязки на `lan_full` для устройств в локальной сети; приёмник бесшовно сосуществует с полным Wi-Fi / OPDS-сервером на том же порту, а его статус отображается в системном трее / macOS Menu Bar).
3. Нажмите **«Копировать»** рядом с полем токена (`X-Versto-Clipper-Token`).
4. Откройте настройки расширения, вставьте токен и нажмите **«Проверить связь»**.

## Установка из исходников (Unpacked)

### Chrome / Edge / Brave / Arc
1. Откройте `chrome://extensions` и включите **Режим разработчика (Developer mode)**.
2. Нажмите **«Загрузить распакованное расширение» (Load unpacked)** и выберите папку `extensions/send-to-versto/`.

### Firefox (109+)
1. Соберите пакет или используйте `manifest.firefox.json`:
   ```bash
   python3 extensions/send-to-versto/scripts/package.py
   ```
2. Откройте `about:debugging#/runtime/this-firefox` → **«Загрузить временное дополнение…»** и выберите `extensions/send-to-versto/dist/send-to-versto-firefox-v1.0.0.zip` (либо временно скопируйте `manifest.firefox.json` поверх `manifest.json`).

### Safari (macOS 13+ / Xcode 15+)
1. Сгенерируйте Xcode-проект контейнера:
   ```bash
   xcrun safari-web-extension-converter extensions/send-to-versto \
     --app-name "Send to Versto" \
     --bundle-identifier eu.pashka.versto.clipper \
     --swift --macos-only
   ```
2. В `Info.plist` расширения добавьте разрешение для локального loopback-подключения (App Transport Security):
   ```xml
   <key>NSAppTransportSecurity</key>
   <dict>
     <key>NSAllowsLocalNetworking</key>
     <true/>
   </dict>
   ```
3. Подпишите проект в Xcode (Developer ID / Apple Development) и включите расширение в **Safari → Настройки → Расширения**.

## Сборка дистрибутивов
```bash
python3 extensions/send-to-versto/scripts/package.py
```
Архивы появятся в `extensions/send-to-versto/dist/` (папка `dist/` игнорируется в `.gitignore`).

## Безопасность
- По умолчанию (`loopback_only`) запросы идут строго на `127.0.0.1` / `localhost` и авторизуются отдельным криптостойким токеном `X-Versto-Clipper-Token`, хранящимся в системной связке ключей Versto (`keyring`).
- Versto отклоняет запросы с чужим `Origin`, подменённым `Host` (защита от DNS Rebinding) и ограничивает частоту неудачных попыток авторизации (`429 Too Many Requests`).

## Подробнее в руководстве пользователя
- 🇷🇺 [Глава 4: Web-to-Ebook — статьи по URL, дайджесты и расширение «Send to Versto»](../../docs/USER_GUIDE_RU.md#4-web-to-ebook-статьи-по-url-дайджесты-и-расширение-send-to-versto)
- 🇬🇧 [Chapter 4: Web-to-Ebook — Articles by URL, Digests & “Send to Versto” Extension](../../docs/USER_GUIDE_EN.md#4-web-to-ebook-articles-by-url-digests--send-to-versto-extension)
