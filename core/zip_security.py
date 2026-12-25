"""Общий потоковый ридер ZIP-записей с защитой от zip-бомб и поддельных заголовков."""

from __future__ import annotations

import os
import posixpath
import stat
import struct
import threading
import time
import urllib.parse
import zipfile
import zlib
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from core.logger import debug_event, format_bytes_speed, get_logger

logger = get_logger("zip_io")

DEFAULT_ZIP_CHUNK_SIZE = 65536
DEFAULT_MAX_ZIP_ENTRIES = 10000
DEFAULT_MAX_ENTRY_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 250 * 1024 * 1024
DEFAULT_MAX_COMPRESSION_RATIO = 200.0
DEFAULT_MIN_RATIO_CHECK_BYTES = 1024 * 1024

ZIP_BUFFERED_READ_SIZE = 1024 * 1024  # 1 MiB буфер для снижения числа SMB/HDD round-trips
_LOCAL_HEADER_STRUCT = struct.Struct("<4sHHHHHIIIHH")
_LOCAL_HEADER_SIZE = _LOCAL_HEADER_STRUCT.size  # 30 байт
_LOCAL_HEADER_SIGNATURE = b"PK\x03\x04"
_LOCAL_HEADER_PREFETCH_EXTRA = 512
_MAX_CACHED_ZIP_DIRS = 64
_REAL_ZIPFILE_CLS = zipfile.ZipFile


@dataclass(slots=True, frozen=True)
class ZipEntryMeta:
    """Компактная запись Central Directory для быстрого чтения без повторного парсинга ZIP."""

    filename: str
    header_offset: int
    compress_type: int
    compress_size: int
    file_size: int
    crc: int
    flag_bits: int
    external_attr: int = 0

    @property
    def CRC(self) -> int:  # noqa: N802 — совместимость с атрибутом zipfile.ZipInfo.CRC
        return self.crc

    def is_dir(self) -> bool:
        return self.filename.endswith("/")


class _CachedZipDir:
    """Кэшированный каталог Central Directory одного ZIP-архива с ленивым basename-индексом."""

    __slots__ = ("by_name", "_by_base_low", "_lock")

    def __init__(self, entries: list[ZipEntryMeta]) -> None:
        self.by_name: dict[str, ZipEntryMeta] = {}
        for meta in entries:
            # Последняя запись с тем же именем побеждает (как в zipfile.ZipFile.NameToInfo)
            self.by_name[meta.filename] = meta
        self._by_base_low: dict[str, ZipEntryMeta] | None = None
        self._lock = threading.Lock()

    def get(self, name: str) -> ZipEntryMeta | None:
        return self.by_name.get(name)

    def get_by_basename_lower(self, name: str) -> ZipEntryMeta | None:
        if self._by_base_low is None:
            with self._lock:
                if self._by_base_low is None:
                    idx: dict[str, ZipEntryMeta] = {}
                    for meta in self.by_name.values():
                        if meta.is_dir():
                            continue
                        low = os.path.basename(meta.filename.replace("\\", "/")).lower()
                        idx.setdefault(low, meta)
                    self._by_base_low = idx
        target_low = os.path.basename(str(name).replace("\\", "/")).lower()
        return self._by_base_low.get(target_low)


_ZIP_CD_CACHE_LOCK = threading.Lock()
_ZIP_CD_CACHE: OrderedDict[tuple[str, int, int], _CachedZipDir] = OrderedDict()


def is_real_zipfile_class() -> bool:
    """Возвращает True, если zipfile.ZipFile не подменён в тестах."""
    return zipfile.ZipFile is _REAL_ZIPFILE_CLS


def open_zipfile_buffered_pair(
    zip_path: str,
    *,
    buffering: int = ZIP_BUFFERED_READ_SIZE,
) -> tuple[zipfile.ZipFile, Any]:
    """Открывает ZipFile поверх буферизованного (1 MiB) файлового потока и возвращает (zf, fp).

    Снижает число мелких SMB/NAS round-trips при чтении Central Directory больших ZIP-архивов.
    Вызывающий код обязан закрыть и zf, и fp (если fp не None).
    При подменённом в тестах zipfile.ZipFile возвращает (zipfile.ZipFile(zip_path, 'r'), None).
    """
    if not is_real_zipfile_class():
        return zipfile.ZipFile(zip_path, "r"), None
    fp = open(zip_path, "rb", buffering=int(buffering or ZIP_BUFFERED_READ_SIZE))
    try:
        zf = zipfile.ZipFile(fp, "r")
    except Exception:
        try:
            fp.close()
        except OSError:
            pass
        raise
    return zf, fp


@contextmanager
def open_zipfile_buffered(
    zip_path: str,
    *,
    buffering: int = ZIP_BUFFERED_READ_SIZE,
) -> Iterator[zipfile.ZipFile]:
    """Контекстный менеджер для чтения ZIP-архива поверх буферизованного файлового потока (1 MiB)."""
    zf, fp = open_zipfile_buffered_pair(zip_path, buffering=buffering)
    try:
        yield zf
    finally:
        try:
            zf.close()
        finally:
            if fp is not None:
                try:
                    fp.close()
                except OSError:
                    pass


def clear_zip_cd_cache() -> None:
    """Очищает LRU-кэш Central Directory ZIP-архивов."""
    with _ZIP_CD_CACHE_LOCK:
        _ZIP_CD_CACHE.clear()


def _zip_cache_key(zip_path: str) -> tuple[str, int, int] | None:
    try:
        st = os.stat(zip_path)
    except OSError:
        return None
    return (os.path.normcase(os.path.abspath(zip_path)), int(st.st_mtime_ns), int(st.st_size))


def get_cached_zip_dir(zip_path: str) -> _CachedZipDir | None:
    """Возвращает кэшированный Central Directory архива, если mtime_ns и size не изменились."""
    key = _zip_cache_key(zip_path)
    if key is None:
        return None
    with _ZIP_CD_CACHE_LOCK:
        cached = _ZIP_CD_CACHE.get(key)
        if cached is not None:
            _ZIP_CD_CACHE.move_to_end(key)
    if logger.isEnabledFor(10):
        debug_event(
            logger,
            "zip.cd_cache",
            archive=zip_path,
            result="hit" if cached is not None else "miss",
            entries=len(cached.by_name) if cached is not None else None,
        )
    return cached


def store_cached_zip_dir(zip_path: str, zf: zipfile.ZipFile) -> _CachedZipDir | None:
    """Сохраняет Central Directory открытого ZipFile в потокобезопасный LRU-кэш."""
    key = _zip_cache_key(zip_path)
    if key is None:
        return None
    entries = [
        ZipEntryMeta(
            filename=info.filename,
            header_offset=int(info.header_offset),
            compress_type=int(info.compress_type),
            compress_size=int(info.compress_size),
            file_size=int(info.file_size),
            crc=int(info.CRC),
            flag_bits=int(info.flag_bits),
            external_attr=int(getattr(info, "external_attr", 0)),
        )
        for info in zf.infolist()
    ]
    cached = _CachedZipDir(entries)
    with _ZIP_CD_CACHE_LOCK:
        _ZIP_CD_CACHE[key] = cached
        _ZIP_CD_CACHE.move_to_end(key)
        while len(_ZIP_CD_CACHE) > _MAX_CACHED_ZIP_DIRS:
            _ZIP_CD_CACHE.popitem(last=False)
    if logger.isEnabledFor(10):
        debug_event(logger, "zip.cd_cache.store", archive=zip_path, entries=len(entries))
    return cached


class ZipSecurityError(ValueError):
    """Нарушение лимитов безопасности при потоковом чтении ZIP-архива."""


def normalize_safe_zip_path(path: str) -> str:
    """Нормализует путь записи ZIP и возвращает '' для небезопасных путей (Zip Slip, абсолютные, пустые)."""
    raw = urllib.parse.unquote(str(path or "")).replace("\\", "/")
    if "\x00" in raw:
        return ""
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha()):
        return ""
    norm = posixpath.normpath(raw.lstrip("/"))
    if norm in ("", ".") or norm.startswith("../") or norm == "..":
        return ""
    return norm


def is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    """Возвращает True, если запись ZIP имеет POSIX-атрибут символической ссылки."""
    mode = (int(getattr(info, "external_attr", 0)) >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def validate_zip_entries_count(
    zf: zipfile.ZipFile,
    *,
    max_entries: int | None = None,
) -> list[zipfile.ZipInfo]:
    """Проверяет лимит числа записей в ZIP-архиве и возвращает список объектов ZipInfo."""
    infos = zf.infolist()
    limit = DEFAULT_MAX_ZIP_ENTRIES if max_entries is None else int(max_entries)
    if len(infos) > limit:
        raise ZipSecurityError(
            f"ZIP archive exceeds entry count limit ({limit} entries): {len(infos)}"
        )
    return infos


class ZipReadBudget:
    """Кумулятивный бюджет распаковки для одного ZIP-архива."""

    def __init__(
        self,
        *,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        max_entry_bytes: int = DEFAULT_MAX_ENTRY_BYTES,
        max_compression_ratio: float | None = DEFAULT_MAX_COMPRESSION_RATIO,
        min_ratio_check_bytes: int = DEFAULT_MIN_RATIO_CHECK_BYTES,
    ) -> None:
        self.max_total_bytes = int(max_total_bytes)
        self.max_entry_bytes = int(max_entry_bytes)
        self.max_compression_ratio = max_compression_ratio
        self.min_ratio_check_bytes = int(min_ratio_check_bytes)
        self.total_bytes_read = 0

    def check_compression_ratio(self, info: zipfile.ZipInfo, entry_bytes: int) -> None:
        _check_compression_ratio(
            info,
            entry_bytes,
            max_compression_ratio=self.max_compression_ratio,
            min_ratio_check_bytes=self.min_ratio_check_bytes,
        )

    def consume(self, chunk_len: int, entry_bytes: int, info: zipfile.ZipInfo, *, entry_limit: int) -> None:
        if entry_bytes > entry_limit:
            raise ZipSecurityError(
                f"ZIP entry exceeds decompressed size limit ({entry_limit} bytes): {info.filename}"
            )
        self.total_bytes_read += chunk_len
        if self.total_bytes_read > self.max_total_bytes:
            raise ZipSecurityError(
                f"ZIP archive exceeds cumulative decompressed size limit ({self.max_total_bytes} bytes)"
            )
        self.check_compression_ratio(info, entry_bytes)


def _check_compression_ratio(
    info: zipfile.ZipInfo,
    entry_bytes: int,
    *,
    max_compression_ratio: float | None,
    min_ratio_check_bytes: int,
) -> None:
    if max_compression_ratio is None or max_compression_ratio <= 0:
        return
    if entry_bytes < min_ratio_check_bytes:
        return
    if info.compress_type == zipfile.ZIP_STORED:
        return
    compressed = max(1, int(info.compress_size or 0))
    ratio = entry_bytes / compressed
    if ratio > max_compression_ratio:
        raise ZipSecurityError(
            f"ZIP entry compression ratio ({ratio:.1f}x) exceeds safety limit "
            f"({max_compression_ratio:.0f}x): {info.filename}"
        )


def read_zip_entry_streaming(
    zf: zipfile.ZipFile,
    member: str | zipfile.ZipInfo,
    *,
    max_bytes: int | None = None,
    budget: ZipReadBudget | None = None,
    max_compression_ratio: float | None = DEFAULT_MAX_COMPRESSION_RATIO,
    min_ratio_check_bytes: int = DEFAULT_MIN_RATIO_CHECK_BYTES,
    chunk_size: int = DEFAULT_ZIP_CHUNK_SIZE,
    cancel_event: threading.Event | None = None,
) -> bytes:
    """Потоково читает ZIP-запись чанками, контролируя фактические байты, бюджет архива и степень сжатия."""
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("ZIP read cancelled")
    info = member if isinstance(member, zipfile.ZipInfo) else zf.getinfo(member)
    if max_bytes is not None:
        entry_limit = int(max_bytes)
    elif budget is not None:
        entry_limit = budget.max_entry_bytes
    else:
        entry_limit = DEFAULT_MAX_ENTRY_BYTES

    if info.file_size > entry_limit:
        raise ZipSecurityError(
            f"ZIP entry exceeds declared size limit ({entry_limit} bytes): {info.filename}"
        )

    eff_chunk = max(1024, int(chunk_size or DEFAULT_ZIP_CHUNK_SIZE))
    buf = bytearray()
    entry_bytes = 0
    with zf.open(info, "r") as fh:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("ZIP read cancelled")
            remaining_entry = entry_limit - entry_bytes
            read_sz = min(eff_chunk, remaining_entry + 1)
            if budget is not None:
                remaining_total = budget.max_total_bytes - budget.total_bytes_read
                if remaining_total < 0:
                    raise ZipSecurityError(
                        f"ZIP archive exceeds cumulative decompressed size limit ({budget.max_total_bytes} bytes)"
                    )
                read_sz = min(read_sz, remaining_total + 1)
            chunk = fh.read(read_sz)
            if not chunk:
                break
            entry_bytes += len(chunk)
            if budget is not None:
                budget.consume(len(chunk), entry_bytes, info, entry_limit=entry_limit)
            else:
                if entry_bytes > entry_limit:
                    raise ZipSecurityError(
                        f"ZIP entry exceeds decompressed size limit ({entry_limit} bytes): {info.filename}"
                    )
                _check_compression_ratio(
                    info,
                    entry_bytes,
                    max_compression_ratio=max_compression_ratio,
                    min_ratio_check_bytes=min_ratio_check_bytes,
                )
            buf.extend(chunk)
    return bytes(buf)


def iter_zip_entry_lines_streaming(
    zf: zipfile.ZipFile,
    member: str | zipfile.ZipInfo,
    *,
    max_bytes: int | None = None,
    budget: ZipReadBudget | None = None,
    max_compression_ratio: float | None = DEFAULT_MAX_COMPRESSION_RATIO,
    min_ratio_check_bytes: int = DEFAULT_MIN_RATIO_CHECK_BYTES,
    chunk_size: int = DEFAULT_ZIP_CHUNK_SIZE,
    encoding: str = "utf-8",
    errors: str = "replace",
) -> Iterator[str]:
    """Потоково читает текстовые строки ZIP-записи чанками с контролем фактического размера и бюджета архива."""
    info = member if isinstance(member, zipfile.ZipInfo) else zf.getinfo(member)
    if max_bytes is not None:
        entry_limit = int(max_bytes)
    elif budget is not None:
        entry_limit = budget.max_entry_bytes
    else:
        entry_limit = DEFAULT_MAX_ENTRY_BYTES

    if info.file_size > entry_limit:
        raise ZipSecurityError(
            f"ZIP entry exceeds declared size limit ({entry_limit} bytes): {info.filename}"
        )

    eff_chunk = max(1024, int(chunk_size or DEFAULT_ZIP_CHUNK_SIZE))
    entry_bytes = 0
    pending = bytearray()
    with zf.open(info, "r") as fh:
        while True:
            remaining_entry = entry_limit - entry_bytes
            read_sz = min(eff_chunk, remaining_entry + 1)
            if budget is not None:
                remaining_total = budget.max_total_bytes - budget.total_bytes_read
                if remaining_total < 0:
                    raise ZipSecurityError(
                        f"ZIP archive exceeds cumulative decompressed size limit ({budget.max_total_bytes} bytes)"
                    )
                read_sz = min(read_sz, remaining_total + 1)
            chunk = fh.read(read_sz)
            if not chunk:
                break
            entry_bytes += len(chunk)
            if budget is not None:
                budget.consume(len(chunk), entry_bytes, info, entry_limit=entry_limit)
            else:
                if entry_bytes > entry_limit:
                    raise ZipSecurityError(
                        f"ZIP entry exceeds decompressed size limit ({entry_limit} bytes): {info.filename}"
                    )
                _check_compression_ratio(
                    info,
                    entry_bytes,
                    max_compression_ratio=max_compression_ratio,
                    min_ratio_check_bytes=min_ratio_check_bytes,
                )
            pending.extend(chunk)
            while True:
                nl_pos = pending.find(b"\n")
                if nl_pos == -1:
                    break
                raw_line = bytes(pending[:nl_pos])
                del pending[: nl_pos + 1]
                yield raw_line.decode(encoding, errors=errors).rstrip("\r")
    if pending:
        yield bytes(pending).decode(encoding, errors=errors).rstrip("\r\n")


def _can_use_fast_zip_read(info: zipfile.ZipInfo | ZipEntryMeta, entry_limit: int) -> bool:
    """Проверяет, подходит ли запись для быстрого однопроходного чтения без _SharedFile."""
    compress_type = int(getattr(info, "compress_type", -1))
    if compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        return False
    flag_bits = int(getattr(info, "flag_bits", 0))
    if flag_bits & 0x1:  # Зашифрованная запись
        return False
    header_offset = getattr(info, "header_offset", None)
    compress_size = getattr(info, "compress_size", None)
    if header_offset is None or compress_size is None:
        return False
    if int(header_offset) < 0 or int(compress_size) < 0:
        return False
    # Защита памяти от поддельного гигантского compress_size в заголовке
    max_compressed = max(entry_limit, DEFAULT_MAX_ENTRY_BYTES) + 64 * 1024
    if int(compress_size) > max_compressed:
        return False
    return True


def read_zip_entry_from_fp(
    fp,
    info: zipfile.ZipInfo | ZipEntryMeta,
    *,
    max_bytes: int | None = None,
    budget: ZipReadBudget | None = None,
    max_compression_ratio: float | None = DEFAULT_MAX_COMPRESSION_RATIO,
    min_ratio_check_bytes: int = DEFAULT_MIN_RATIO_CHECK_BYTES,
    chunk_size: int = DEFAULT_ZIP_CHUNK_SIZE,
    lock: threading.Lock | None = None,
    cancel_event: threading.Event | None = None,
) -> bytes:
    """Читает запись ZIP за 1 seek + 1 contiguous read с полной проверкой лимитов, ratio, бюджета и CRC32.

    Устраняет накладные расходы Python zipfile._SharedFile (seek перед каждым 4 КБ read),
    что критично при работе с большими архивами по SMB/NAS и HDD.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("ZIP read cancelled")
    if max_bytes is not None:
        entry_limit = int(max_bytes)
    elif budget is not None:
        entry_limit = budget.max_entry_bytes
    else:
        entry_limit = DEFAULT_MAX_ENTRY_BYTES

    if int(info.file_size) > entry_limit:
        raise ZipSecurityError(
            f"ZIP entry exceeds declared size limit ({entry_limit} bytes): {info.filename}"
        )

    header_offset = int(info.header_offset)
    compress_size = int(info.compress_size)
    compress_type = int(info.compress_type)
    expected_crc = int(info.CRC) & 0xFFFFFFFF

    # Читаем Local File Header + имя/extra + сжатые данные за один системный вызов (в 99.9% случаев)
    initial_read_len = _LOCAL_HEADER_SIZE + _LOCAL_HEADER_PREFETCH_EXTRA + compress_size
    if lock is not None:
        with lock:
            fp.seek(header_offset)
            raw_buf = fp.read(initial_read_len)
            if len(raw_buf) < _LOCAL_HEADER_SIZE:
                raise zipfile.BadZipFile(f"Truncated local header for {info.filename!r}")
            sig, _ver, _flags, _comp, _mtime, _mdate, _crc, _csz, _usz, fname_len, extra_len = (
                _LOCAL_HEADER_STRUCT.unpack_from(raw_buf, 0)
            )
            if sig != _LOCAL_HEADER_SIGNATURE:
                raise zipfile.BadZipFile(f"Bad magic number for file header: {info.filename!r}")
            data_start = _LOCAL_HEADER_SIZE + fname_len + extra_len
            data_end = data_start + compress_size
            if len(raw_buf) < data_end:
                tail = fp.read(data_end - len(raw_buf))
                raw_buf = raw_buf + tail
    else:
        fp.seek(header_offset)
        raw_buf = fp.read(initial_read_len)
        if len(raw_buf) < _LOCAL_HEADER_SIZE:
            raise zipfile.BadZipFile(f"Truncated local header for {info.filename!r}")
        sig, _ver, _flags, _comp, _mtime, _mdate, _crc, _csz, _usz, fname_len, extra_len = (
            _LOCAL_HEADER_STRUCT.unpack_from(raw_buf, 0)
        )
        if sig != _LOCAL_HEADER_SIGNATURE:
            raise zipfile.BadZipFile(f"Bad magic number for file header: {info.filename!r}")
        data_start = _LOCAL_HEADER_SIZE + fname_len + extra_len
        data_end = data_start + compress_size
        if len(raw_buf) < data_end:
            tail = fp.read(data_end - len(raw_buf))
            raw_buf = raw_buf + tail

    if len(raw_buf) < data_end:
        raise zipfile.BadZipFile(f"Truncated ZIP entry data: {info.filename!r}")

    compressed = memoryview(raw_buf)[data_start:data_end]

    if compress_type == zipfile.ZIP_STORED:
        entry_bytes = len(compressed)
        if budget is not None:
            budget.consume(entry_bytes, entry_bytes, info, entry_limit=entry_limit)
        elif entry_bytes > entry_limit:
            raise ZipSecurityError(
                f"ZIP entry exceeds decompressed size limit ({entry_limit} bytes): {info.filename}"
            )
        actual_crc = zlib.crc32(compressed) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise zipfile.BadZipFile(f"Bad CRC-32 for file {info.filename!r}")
        return compressed.tobytes()

    # ZIP_DEFLATED: потоковая распаковка чанками в памяти с контролем zip-бомб и CRC32
    eff_chunk = max(1024, int(chunk_size or DEFAULT_ZIP_CHUNK_SIZE))
    decomp = zlib.decompressobj(-15)
    buf = bytearray()
    entry_bytes = 0
    running_crc = 0

    def _consume_chunk(chunk: bytes) -> None:
        nonlocal entry_bytes, running_crc
        if not chunk:
            return
        entry_bytes += len(chunk)
        if budget is not None:
            budget.consume(len(chunk), entry_bytes, info, entry_limit=entry_limit)
        else:
            if entry_bytes > entry_limit:
                raise ZipSecurityError(
                    f"ZIP entry exceeds decompressed size limit ({entry_limit} bytes): {info.filename}"
                )
            _check_compression_ratio(
                info,
                entry_bytes,
                max_compression_ratio=max_compression_ratio,
                min_ratio_check_bytes=min_ratio_check_bytes,
            )
        running_crc = zlib.crc32(chunk, running_crc)
        buf.extend(chunk)

    def _next_read_sz() -> int:
        remaining_entry = entry_limit - entry_bytes
        read_sz = min(eff_chunk, remaining_entry + 1)
        if budget is not None:
            remaining_total = budget.max_total_bytes - budget.total_bytes_read
            if remaining_total < 0:
                raise ZipSecurityError(
                    f"ZIP archive exceeds cumulative decompressed size limit ({budget.max_total_bytes} bytes)"
                )
            read_sz = min(read_sz, remaining_total + 1)
        return max(1, read_sz)

    pending: bytes | memoryview = compressed
    first_pass = True
    while first_pass or pending:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("ZIP read cancelled")
        first_pass = False
        prev_pending_len = len(pending)
        chunk = decomp.decompress(pending, _next_read_sz())
        _consume_chunk(chunk)
        if decomp.eof:
            break
        pending = decomp.unconsumed_tail
        if not chunk and len(pending) >= prev_pending_len:
            break
        if not pending and not chunk:
            break

    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("ZIP read cancelled")
        chunk = decomp.flush(_next_read_sz())
        if not chunk:
            break
        _consume_chunk(chunk)

    actual_crc = running_crc & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise zipfile.BadZipFile(f"Bad CRC-32 for file {info.filename!r}")
    return bytes(buf)


def read_zip_entry_fast(
    zf: zipfile.ZipFile,
    member: str | zipfile.ZipInfo,
    *,
    max_bytes: int | None = None,
    budget: ZipReadBudget | None = None,
    max_compression_ratio: float | None = DEFAULT_MAX_COMPRESSION_RATIO,
    min_ratio_check_bytes: int = DEFAULT_MIN_RATIO_CHECK_BYTES,
    chunk_size: int = DEFAULT_ZIP_CHUNK_SIZE,
    cancel_event: threading.Event | None = None,
) -> bytes:
    """Быстрое чтение записи из открытого ZipFile за 1 seek + 1 read с фоллбэком на read_zip_entry_streaming."""
    t0 = time.perf_counter() if logger.isEnabledFor(10) else 0.0
    info = member if isinstance(member, zipfile.ZipInfo) else zf.getinfo(member)
    if max_bytes is not None:
        entry_limit = int(max_bytes)
    elif budget is not None:
        entry_limit = budget.max_entry_bytes
    else:
        entry_limit = DEFAULT_MAX_ENTRY_BYTES

    fp = getattr(zf, "fp", None)
    use_fast = (
        fp is not None
        and hasattr(fp, "seek")
        and hasattr(fp, "read")
        and _can_use_fast_zip_read(info, entry_limit)
    )
    if use_fast:
        data = read_zip_entry_from_fp(
            fp,
            info,
            max_bytes=max_bytes,
            budget=budget,
            max_compression_ratio=max_compression_ratio,
            min_ratio_check_bytes=min_ratio_check_bytes,
            chunk_size=chunk_size,
            lock=getattr(zf, "_lock", None),
            cancel_event=cancel_event,
        )
    else:
        data = read_zip_entry_streaming(
            zf,
            info,
            max_bytes=max_bytes,
            budget=budget,
            max_compression_ratio=max_compression_ratio,
            min_ratio_check_bytes=min_ratio_check_bytes,
            chunk_size=chunk_size,
            cancel_event=cancel_event,
        )
    if t0:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        debug_event(
            logger,
            "archive.zip.read_entry",
            archive=getattr(zf, "filename", None),
            entry=info.filename,
            mode="fast_fp" if use_fast else "zipfile_streaming",
            compressed_bytes=int(getattr(info, "compress_size", 0)),
            bytes=len(data),
            duration_ms=elapsed_ms,
            speed=format_bytes_speed(len(data), elapsed_ms),
        )
    return data
