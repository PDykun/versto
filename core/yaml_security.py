"""Общие утилиты безопасного чтения YAML (ограничение размера, событий и запрет якорей/алиасов)."""

from __future__ import annotations

import io
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.events import AliasEvent

DEFAULT_MAX_YAML_BYTES = 2 * 1024 * 1024  # 2 MiB
DEFAULT_MAX_YAML_EVENTS = 50_000


class YamlSecurityError(ValueError):
    """Исключение при нарушении лимитов размера/сложности YAML или наличии якорей/алиасов."""


def check_yaml_text_safe(
    raw_text: str,
    *,
    yaml_obj: YAML | None = None,
    max_bytes: int = DEFAULT_MAX_YAML_BYTES,
    max_events: int = DEFAULT_MAX_YAML_EVENTS,
) -> None:
    """Проверяет YAML-текст на размер, отсутствие якорей/алиасов и лимит числа событий."""
    if not raw_text:
        return
    encoded_len = len(raw_text.encode("utf-8"))
    if encoded_len > max_bytes:
        raise YamlSecurityError(f"YAML payload exceeds size limit ({max_bytes} bytes)")

    parser = yaml_obj if yaml_obj is not None else YAML()
    events = 0
    for ev in parser.parse(io.StringIO(raw_text)):
        events += 1
        if isinstance(ev, AliasEvent) or getattr(ev, "anchor", None) is not None or events > max_events:
            raise YamlSecurityError(
                f"YAML anchors/aliases are forbidden or event limit exceeded ({max_events})"
            )


def safe_load_yaml_text(
    raw_text: str,
    *,
    yaml_obj: YAML | None = None,
    max_bytes: int = DEFAULT_MAX_YAML_BYTES,
    max_events: int = DEFAULT_MAX_YAML_EVENTS,
) -> Any:
    """Безопасно проверяет и загружает YAML-строку через ruamel.yaml."""
    if not raw_text:
        return None
    parser = yaml_obj if yaml_obj is not None else YAML()
    check_yaml_text_safe(raw_text, yaml_obj=parser, max_bytes=max_bytes, max_events=max_events)
    return parser.load(io.StringIO(raw_text))
