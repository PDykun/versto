"""Общие утилиты безопасной проверки и разбора XML (защита от XXE и Billion Laughs)."""

from __future__ import annotations

import re
from xml.parsers import expat as _xml_expat

_CHUNK_SIZE = 65536
_ENTITY_DECL_TEXT_RE = re.compile(r"<!\s*ENTITY\b", re.IGNORECASE)
_DOCTYPE_DECL_TEXT_RE = re.compile(r"<!\s*DOCTYPE\b", re.IGNORECASE)
_DOCTYPE_INTERNAL_TEXT_RE = re.compile(r"<!\s*DOCTYPE\b[^>]*\[", re.IGNORECASE | re.DOTALL)


class XmlSecurityError(ValueError):
    """Исключение при обнаружении запрещённых XML-деклараций (DOCTYPE/ENTITY) или нарушении лимита размера."""


class _XmlPrologDone(Exception):
    pass


def _decode_for_decl_scan(raw_bytes: bytes) -> str:
    """Декодирует начало XML-буфера с учётом BOM UTF-8/UTF-16/UTF-32 для поиска деклараций DOCTYPE/ENTITY."""
    head = raw_bytes[:262144]
    if head.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return head.decode("utf-32", errors="ignore")
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return head.decode("utf-16", errors="ignore")
    if head.startswith((b"\x00\x00\x00<", b"\x00\x00\x00 ", b"\x00\x00\x00\t", b"\x00\x00\x00\r", b"\x00\x00\x00\n")):
        return head.decode("utf-32-be", errors="ignore")
    if head.startswith((b"<\x00\x00\x00", b" \x00\x00\x00", b"\t\x00\x00\x00", b"\r\x00\x00\x00", b"\n\x00\x00\x00")):
        return head.decode("utf-32-le", errors="ignore")
    if head.startswith((b"\x00<", b"\x00 ", b"\x00\t", b"\x00\r", b"\x00\n")):
        return head.decode("utf-16-be", errors="ignore")
    if head.startswith((b"<\x00", b" \x00", b"\t\x00", b"\r\x00", b"\n\x00")):
        return head.decode("utf-16-le", errors="ignore")
    return head.decode("utf-8", errors="ignore")


def check_xml_prolog_safe(
    raw_bytes: bytes,
    *,
    allow_doctype_without_subset: bool = False,
    stop_at_root: bool = False,
    max_bytes: int | None = None,
    decoded_text: str | None = None,
    raise_on_expat_error: bool = False,
    error_message: str = "XML DOCTYPE/ENTITY declarations are not allowed",
) -> None:
    """Проверяет XML-буфер на запрещённые DOCTYPE/ENTITY (включая UTF-16/UTF-32 и смещения > 64 КБ).

    Выбрасывает ``XmlSecurityError`` при нарушении лимита размера или обнаружении запрещённых деклараций.
    """
    if not raw_bytes:
        return
    if max_bytes is not None and len(raw_bytes) > max_bytes:
        raise XmlSecurityError(f"XML payload exceeds size limit ({max_bytes} bytes)")

    raw = bytes(raw_bytes) if isinstance(raw_bytes, bytearray) else raw_bytes
    scan_text = decoded_text if decoded_text is not None else _decode_for_decl_scan(raw)

    if _ENTITY_DECL_TEXT_RE.search(scan_text):
        raise XmlSecurityError(error_message)
    if allow_doctype_without_subset:
        if _DOCTYPE_INTERNAL_TEXT_RE.search(scan_text):
            raise XmlSecurityError(error_message)
    elif _DOCTYPE_DECL_TEXT_RE.search(scan_text):
        raise XmlSecurityError(error_message)

    def _reject(*_args: object) -> None:
        raise XmlSecurityError(error_message)

    def _check_doctype(_name: object, _sysid: object, _pubid: object, has_internal_subset: object) -> None:
        if not allow_doctype_without_subset or has_internal_subset:
            raise XmlSecurityError(error_message)

    def _stop_after_prolog(*_args: object) -> None:
        raise _XmlPrologDone()

    parser = _xml_expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _check_doctype
    parser.EntityDeclHandler = _reject
    parser.UnparsedEntityDeclHandler = _reject
    if stop_at_root:
        parser.StartElementHandler = _stop_after_prolog

    total_len = len(raw)
    try:
        for offset in range(0, total_len, _CHUNK_SIZE):
            end = offset + _CHUNK_SIZE
            parser.Parse(raw[offset:end], end >= total_len)
    except _XmlPrologDone:
        return
    except XmlSecurityError:
        raise
    except _xml_expat.ExpatError:
        if raise_on_expat_error:
            raise
