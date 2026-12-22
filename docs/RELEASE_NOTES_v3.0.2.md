# Versto v3.0.2 (build 513)

## Русская версия

**Усиление защиты импорта веб-статей и политики активации локальных плагинов.**

### _Исправления ошибок и безопасность_
- _Импорт веб-статей: добавлено закрепление проверенного IP-адреса на этапе сетевого соединения для HTTP и HTTPS, что полностью закрывает риск обхода проверки локальных и приватных адресов через подмену DNS (DNS rebinding)._
- _Локальные плагины: усилен строгий режим явного подтверждения (opt-in) — плагины не загружаются без явного одобрения, а включение отдельного плагина при выключенном общем переключателе плагинов теперь сохраняет выбор без запуска кода плагина._

## English Version

**Hardened web-article import protection and local plugin activation policy.**

### _Bug Fixes & Security_
- _Web-article import: pinned the validated IP address at connection time for both HTTP and HTTPS requests, closing the DNS-rebinding bypass window against local and private network blocking._
- _Local plugins: enforced strict fail-closed opt-in — plugins are never loaded without explicit approval, and toggling an individual plugin on while the global plugins switch is off records approval without executing plugin code._
