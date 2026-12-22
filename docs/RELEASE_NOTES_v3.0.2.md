# Versto v3.0.2 (build 514)

## Русская версия

**Усиление защиты импорта веб-статей, политики активации локальных плагинов и фильтрация локальных AI-провайдеров.**

### _Исправления ошибок и безопасность_
- _Настройки AI и аудиокниги: при отключении опции «Локальные серверы AI» локальные провайдеры и движки (Ollama, LM Studio, ComfyUI, локальные TTS и др.) теперь скрываются из выпадающих списков выбора, оставляя только облачные сервисы, а активный локальный выбор автоматически переключается на облачный вариант._
- _Импорт веб-статей: добавлено закрепление проверенного IP-адреса на этапе сетевого соединения для HTTP и HTTPS, что полностью закрывает риск обхода проверки локальных и приватных адресов через подмену DNS (DNS rebinding)._
- _Локальные плагины: усилен строгий режим явного подтверждения (opt-in) — плагины не загружаются без явного одобрения, а включение отдельного плагина при выключенном общем переключателе плагинов теперь сохраняет выбор без запуска кода плагина._

## English Version

**Hardened web-article import protection, local plugin activation policy, and local AI provider filtering.**

### _Bug Fixes & Security_
- _AI Settings & Audiobooks: turning off “Local AI endpoints” now hides local providers and engines (Ollama, LM Studio, ComfyUI, local TTS backends, etc.) from selection dropdowns so only cloud services remain, automatically switching any active local selection to a cloud default._
- _Web-article import: pinned the validated IP address at connection time for both HTTP and HTTPS requests, closing the DNS-rebinding bypass window against local and private network blocking._
- _Local plugins: enforced strict fail-closed opt-in — plugins are never loaded without explicit approval, and toggling an individual plugin on while the global plugins switch is off records approval without executing plugin code._
