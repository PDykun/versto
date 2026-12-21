"""Встроенный импортёр RTF -> FB2 2.1 XML без внешних зависимостей."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

from core.doc_common import (
    _MAX_TEXT_FILE_BYTES,
    DocImportError,
    _append_notes_and_binaries,
    _append_text_to_fb2_el,
    _build_fb2_shell,
    _infer_author_title_from_filename,
)
from core.epub_importer import (
    _clean_text,
    _convert_image_for_fb2,
    _fb2_tag,
    _split_person_name,
)
from core.fb2.common import XLINK_NS, logger
from core.fb2.xml_io import serialize_fb2_root
from core.fb2_genres import normalize_genre_list

_MAX_RTF_FILE_BYTES = _MAX_TEXT_FILE_BYTES
_MAX_RTF_NESTING_DEPTH = 128
_MAX_RTF_SINGLE_IMAGE_BYTES = 16 * 1024 * 1024
_MAX_RTF_TOTAL_IMAGES_BYTES = 64 * 1024 * 1024
_MAX_RTF_META_HEAD_BYTES = 256 * 1024

_HEADING_STYLE_NAME_RE = re.compile(r"^(?:heading|заголовок)\s*([1-6])\b", re.IGNORECASE)
_RTF_HEADING_FALLBACK_RE = re.compile(
    r"^(?:(?:глава|часть|книга|том|раздел|пролог|эпилог|введение|заключение|"
    r"chapter|part|book|prologue|epilogue|introduction)\b[^\n]{0,120}|"
    r"[IVXLCDM]{1,7}\.?(?:\s+[^\n]{1,100})?)$",
    re.IGNORECASE,
)

_ANSICPG_TO_ENCODING: dict[int, str] = {
    437: "cp437",
    850: "cp850",
    866: "cp866",
    932: "cp932",
    936: "gbk",
    949: "cp949",
    950: "big5",
    1250: "cp1250",
    1251: "cp1251",
    1252: "cp1252",
    1253: "cp1253",
    1254: "cp1254",
    1255: "cp1255",
    1256: "cp1256",
    1257: "cp1257",
    1258: "cp1258",
    10000: "mac_roman",
    10007: "mac_cyrillic",
    65001: "utf-8",
}

_FCHARSET_TO_ENCODING: dict[int, str] = {
    0: "cp1252",
    77: "mac_roman",
    128: "cp932",
    129: "cp949",
    134: "gbk",
    136: "big5",
    161: "cp1253",
    162: "cp1254",
    163: "cp1258",
    177: "cp1255",
    178: "cp1256",
    186: "cp1257",
    204: "cp1251",
    238: "cp1250",
}

_SPECIAL_CHARS: dict[str, str] = {
    "emdash": "\u2014",
    "endash": "\u2013",
    "emspace": " ",
    "enspace": " ",
    "qmspace": " ",
    "bullet": "\u2022",
    "lquote": "\u2018",
    "rquote": "\u2019",
    "ldblquote": "\u201c",
    "rdblquote": "\u201d",
    "tab": "\t",
}

_SKIP_DESTINATIONS = frozenset(
    {
        "colortbl",
        "listtable",
        "listoverridetable",
        "revtbl",
        "rsidtbl",
        "mmathpr",
        "generator",
        "themedata",
        "colorschememapping",
        "latentstyles",
        "datastore",
        "xmlnstbl",
        "header",
        "headerl",
        "headerr",
        "headerf",
        "footer",
        "footerl",
        "footerr",
        "footerf",
        "fldinst",
        "bkmkstart",
        "bkmkend",
        "xe",
        "tc",
        "rxe",
        "bxe",
        "txe",
        "datafield",
        "objdata",
        "objclass",
        "pnseclvl",
        "pn",
        "listtext",
        "nonshppict",
        "picprop",
        "sp",
        "sn",
        "sv",
        "ftnsep",
        "ftnsepc",
        "aftnsep",
        "aftnsepc",
        "pgdsctbl",
        "defchp",
        "defpap",
    }
)

_INFO_FIELD_WORDS = frozenset({"title", "author", "subject", "doccomm", "keywords", "company"})

_HEX_DIGITS = frozenset(b"0123456789abcdefABCDEF")


@dataclass
class _RtfState:
    bold: bool = False
    italic: bool = False
    strike: bool = False
    sup: bool = False
    sub: bool = False
    uc: int = 1
    font_id: int | None = None
    font_size: int = 24
    encoding: str = "cp1251"
    dest: str = "body"
    skip: bool = False
    ignorable_pending: bool = False
    # Контекстные поля для служебных блоков
    font_entry_id: int | None = None
    font_entry_enc: str | None = None
    style_entry_id: int | None = None
    style_entry_buf: list[str] = field(default_factory=list)
    info_field: str = ""
    info_buf: list[str] = field(default_factory=list)
    pict_mime: str = ""
    pict_hex: bytearray = field(default_factory=bytearray)
    pict_bin: bytes = b""
    pict_overflow: bool = False
    footnote_id: str = ""
    footnote_paras: list[str] = field(default_factory=list)
    footnote_cur: list[str] = field(default_factory=list)

    def clone(self) -> _RtfState:
        return _RtfState(
            bold=self.bold,
            italic=self.italic,
            strike=self.strike,
            sup=self.sup,
            sub=self.sub,
            uc=self.uc,
            font_id=self.font_id,
            font_size=self.font_size,
            encoding=self.encoding,
            dest=self.dest,
            skip=self.skip,
            ignorable_pending=False,
            # Поля специализированных буферов не разделяются между вложенными группами,
            # кроме активного footnote_paras/footnote_cur (общие для вложенных групп внутри сноски)
            footnote_id=self.footnote_id,
            footnote_paras=self.footnote_paras,
            footnote_cur=self.footnote_cur,
        )


@dataclass
class _InlineRun:
    text: str = ""
    bold: bool = False
    italic: bool = False
    strike: bool = False
    sup: bool = False
    sub: bool = False
    note_id: str = ""
    note_label: str = ""
    image_id: str = ""


@dataclass
class _ParsedParagraph:
    runs: list[_InlineRun] = field(default_factory=list)
    heading_level: int | None = None
    in_table: bool = False


class _RtfDocumentParser:
    """Стейт-машинный парсер RTF 1.x -> структурированные блоки, метаданные, сноски и картинки."""

    def __init__(self, raw: bytes, *, meta_only: bool = False) -> None:
        self.raw = raw
        self.meta_only = meta_only
        self.default_encoding = "cp1251"
        self.font_encodings: dict[int, str] = {}
        self.style_heading_levels: dict[int, int] = {}
        self.info: dict[str, str] = {}

        self.blocks: list[tuple[str, Any]] = []  # ("p", _ParsedParagraph) | ("table", list[list[str]])
        self.footnotes: dict[str, tuple[str, list[str]]] = {}
        self.binaries: dict[str, tuple[str, bytes]] = {}
        self._total_img_bytes = 0
        self._note_counter = 0

        self._cur_para = _ParsedParagraph()
        self._para_heading_level: int | None = None
        self._para_in_table = False
        self._table_rows: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cur_cell_parts: list[str] = []

        self._hex_buf = bytearray()
        self._hex_buf_state: _RtfState | None = None

    def _active_encoding(self, st: _RtfState) -> str:
        if st.font_id is not None and st.font_id in self.font_encodings:
            return self.font_encodings[st.font_id]
        return st.encoding or self.default_encoding

    def _flush_hex_buf(self, st: _RtfState) -> None:
        if not self._hex_buf:
            return
        target_st = self._hex_buf_state or st
        enc = self._active_encoding(target_st)
        try:
            decoded = bytes(self._hex_buf).decode(enc, errors="replace")
        except LookupError:
            decoded = bytes(self._hex_buf).decode("cp1251", errors="replace")
        self._hex_buf.clear()
        self._hex_buf_state = None
        self._emit_text(target_st, decoded)

    def _emit_text(self, st: _RtfState, text: str) -> None:
        if not text or st.skip:
            return
        if st.dest == "info_field":
            st.info_buf.append(text)
            return
        if st.dest == "stylesheet_entry":
            st.style_entry_buf.append(text)
            return
        if st.dest in ("fonttbl", "fonttbl_entry", "stylesheet", "info", "pict"):
            return
        if self.meta_only:
            return
        if st.dest == "footnote":
            st.footnote_cur.append(text)
            return
        if self._para_in_table:
            self._cur_cell_parts.append(text)
            return
        if self._cur_para.runs:
            last = self._cur_para.runs[-1]
            if (
                not last.note_id
                and not last.image_id
                and last.bold == st.bold
                and last.italic == st.italic
                and last.strike == st.strike
                and last.sup == st.sup
                and last.sub == st.sub
            ):
                last.text += text
                return
        self._cur_para.runs.append(
            _InlineRun(
                text=text,
                bold=st.bold,
                italic=st.italic,
                strike=st.strike,
                sup=st.sup,
                sub=st.sub,
            )
        )

    def _flush_table_if_open(self) -> None:
        if self._cur_cell_parts:
            cell_txt = _clean_text("".join(self._cur_cell_parts))
            self._cur_cell_parts.clear()
            self._cur_row.append(cell_txt)
        if self._cur_row:
            self._table_rows.append(self._cur_row)
            self._cur_row = []
        if self._table_rows:
            self.blocks.append(("table", self._table_rows))
            self._table_rows = []

    def _flush_paragraph(self, st: _RtfState) -> None:
        if self.meta_only:
            return
        if st.dest == "footnote":
            txt = _clean_text("".join(st.footnote_cur))
            st.footnote_cur.clear()
            if txt:
                st.footnote_paras.append(txt)
            return
        if self._para_in_table:
            if self._cur_cell_parts:
                self._cur_cell_parts.append(" ")
            return
        self._flush_table_if_open()
        if self._cur_para.runs:
            self._cur_para.heading_level = self._para_heading_level
            self.blocks.append(("p", self._cur_para))
        self._cur_para = _ParsedParagraph()

    def _register_pict(self, st: _RtfState) -> None:
        if self.meta_only or not st.pict_mime or st.pict_overflow:
            return
        raw_img = st.pict_bin
        if not raw_img and st.pict_hex:
            hex_bytes = bytes(st.pict_hex)
            if len(hex_bytes) % 2 == 1:
                hex_bytes = hex_bytes[:-1]
            try:
                raw_img = bytes.fromhex(hex_bytes.decode("ascii"))
            except ValueError:
                return
        if not raw_img:
            return
        if len(raw_img) > _MAX_RTF_SINGLE_IMAGE_BYTES:
            return
        if self._total_img_bytes + len(raw_img) > _MAX_RTF_TOTAL_IMAGES_BYTES:
            logger.warning(
                "Пропущено встроенное изображение RTF: превышен совокупный лимит (%d байт)",
                _MAX_RTF_TOTAL_IMAGES_BYTES,
            )
            return
        conv_bytes, conv_mime = _convert_image_for_fb2(raw_img, st.pict_mime)
        if self._total_img_bytes + len(conv_bytes) > _MAX_RTF_TOTAL_IMAGES_BYTES:
            return
        self._total_img_bytes += len(conv_bytes)
        ext = "png" if conv_mime == "image/png" else "jpg"
        bid = f"rtf_img_{len(self.binaries) + 1}.{ext}"
        self.binaries[bid] = (conv_mime, conv_bytes)
        self._cur_para.runs.append(_InlineRun(image_id=bid))

    def parse(self) -> None:
        raw = self.raw
        n = len(raw)
        i = 0
        # Пропускаем возможный UTF-8 BOM и ведущие пробелы
        if raw.startswith(b"\xef\xbb\xbf"):
            i = 3
        while i < n and raw[i] in (0x20, 0x09, 0x0D, 0x0A):
            i += 1
        if not raw[i : i + 5].lower().startswith(b"{\\rtf"):
            raise DocImportError("Invalid RTF file: missing {\\rtf header")

        stack: list[_RtfState] = []
        st = _RtfState(encoding=self.default_encoding)
        uc_skip = 0
        info_closed = False

        while i < n:
            b = raw[i]

            if b == 0x7B:  # '{'
                self._flush_hex_buf(st)
                if len(stack) >= _MAX_RTF_NESTING_DEPTH:
                    raise DocImportError(
                        f"RTF nesting depth exceeds safety limit ({_MAX_RTF_NESTING_DEPTH})"
                    )
                stack.append(st)
                parent = st
                st = parent.clone()
                if parent.dest == "fonttbl" and not parent.skip:
                    st.dest = "fonttbl_entry"
                elif parent.dest == "stylesheet" and not parent.skip:
                    st.dest = "stylesheet_entry"
                elif parent.dest == "info" and not parent.skip:
                    st.dest = "info_sub"
                i += 1
                continue

            if b == 0x7D:  # '}'
                self._flush_hex_buf(st)
                closing = st
                if closing.dest == "fonttbl_entry" and closing.font_entry_id is not None and closing.font_entry_enc:
                    self.font_encodings[closing.font_entry_id] = closing.font_entry_enc
                elif closing.dest == "stylesheet_entry" and closing.style_entry_id is not None:
                    sname = "".join(closing.style_entry_buf).rstrip(";").strip()
                    m_h = _HEADING_STYLE_NAME_RE.match(sname)
                    if m_h:
                        self.style_heading_levels[closing.style_entry_id] = int(m_h.group(1))
                    elif sname.lower() in ("title", "название"):
                        self.style_heading_levels[closing.style_entry_id] = 0
                elif closing.dest == "info_field" and closing.info_field:
                    val = _clean_text("".join(closing.info_buf))
                    if val and closing.info_field not in self.info:
                        self.info[closing.info_field] = val
                elif closing.dest == "info":
                    info_closed = True
                elif closing.dest == "pict":
                    self._register_pict(closing)
                elif closing.dest == "footnote":
                    # Закрывается корневая группа сноски (если у родителя dest != 'footnote')
                    parent_dest = stack[-1].dest if stack else "body"
                    if parent_dest != "footnote" and closing.footnote_id:
                        tail_txt = _clean_text("".join(closing.footnote_cur))
                        closing.footnote_cur.clear()
                        if tail_txt:
                            closing.footnote_paras.append(tail_txt)
                        if closing.footnote_paras:
                            lbl = closing.footnote_id.rsplit("_", 1)[-1]
                            self.footnotes[closing.footnote_id] = (lbl, list(closing.footnote_paras))

                if not stack:
                    break
                st = stack.pop()
                uc_skip = 0
                i += 1
                if self.meta_only and info_closed:
                    break
                continue

            if b in (0x0D, 0x0A):
                i += 1
                continue

            if b == 0x5C:  # '\'
                i += 1
                if i >= n:
                    break
                nxt = raw[i]

                # Hex-байт \'hh
                if nxt == 0x27:  # '\''
                    if i + 2 < n and raw[i + 1] in _HEX_DIGITS and raw[i + 2] in _HEX_DIGITS:
                        byte_val = int(raw[i + 1 : i + 3], 16)
                        i += 3
                        if uc_skip > 0:
                            uc_skip -= 1
                        elif not st.skip:
                            if self._hex_buf_state is not st and self._hex_buf:
                                self._flush_hex_buf(st)
                            self._hex_buf_state = st
                            self._hex_buf.append(byte_val)
                    else:
                        i += 1
                    continue

                self._flush_hex_buf(st)

                # Экранированные символы
                if nxt in (0x5C, 0x7B, 0x7D):  # \\ \{ \}
                    i += 1
                    if uc_skip > 0:
                        uc_skip -= 1
                    else:
                        self._emit_text(st, chr(nxt))
                    continue

                if nxt == 0x2A:  # \*
                    st.ignorable_pending = True
                    i += 1
                    continue

                if nxt == 0x7E:  # \~ (неразрывный пробел)
                    i += 1
                    if uc_skip > 0:
                        uc_skip -= 1
                    else:
                        self._emit_text(st, "\u00a0")
                    continue

                if nxt == 0x5F:  # \_ (неразрывный дефис)
                    i += 1
                    if uc_skip > 0:
                        uc_skip -= 1
                    else:
                        self._emit_text(st, "-")
                    continue

                if nxt == 0x2D:  # \- (мягкий перенос)
                    i += 1
                    continue

                if nxt in (0x0D, 0x0A):  # \<CR> / \<LF> = \par
                    if nxt == 0x0D and i + 1 < n and raw[i + 1] == 0x0A:
                        i += 2
                    else:
                        i += 1
                    self._flush_paragraph(st)
                    continue

                # Управляющее слово \word[-123][ ]
                if (65 <= nxt <= 90) or (97 <= nxt <= 122):
                    w_start = i
                    while i < n and ((65 <= raw[i] <= 90) or (97 <= raw[i] <= 122)):
                        i += 1
                    word = raw[w_start:i].decode("ascii").lower()

                    param: int | None = None
                    p_start = i
                    if i < n and raw[i] == 0x2D:  # '-'
                        i += 1
                    d_start = i
                    while i < n and (48 <= raw[i] <= 57):
                        i += 1
                    if i > d_start:
                        try:
                            param = int(raw[p_start:i].decode("ascii"))
                        except ValueError:
                            param = None
                    else:
                        i = p_start

                    # Один завершающий пробел — разделитель управляющего слова
                    if i < n and raw[i] == 0x20:
                        i += 1

                    # Бинарный блок \binN
                    if word == "bin":
                        bin_len = max(0, param or 0)
                        if st.dest == "pict" and st.pict_mime and not st.pict_overflow:
                            if bin_len <= _MAX_RTF_SINGLE_IMAGE_BYTES and i + bin_len <= n:
                                st.pict_bin = raw[i : i + bin_len]
                            else:
                                st.pict_overflow = True
                        i = min(n, i + bin_len)
                        continue

                    i = self._handle_control_word(st, word, param, i)
                    if word == "u" and param is not None:
                        uc_skip = st.uc
                    continue

                # Прочие управляющие символы (например \|, \:)
                i += 1
                continue

            # Обычный байт текста или hex внутри \pict
            if uc_skip > 0:
                uc_skip -= 1
                i += 1
                continue

            if st.dest == "pict":
                if st.pict_mime and not st.pict_overflow and b in _HEX_DIGITS:
                    if len(st.pict_hex) < _MAX_RTF_SINGLE_IMAGE_BYTES * 2:
                        st.pict_hex.append(b)
                    else:
                        st.pict_overflow = True
                i += 1
                continue

            if not st.skip:
                if b < 0x80:
                    self._flush_hex_buf(st)
                    self._emit_text(st, chr(b))
                else:
                    if self._hex_buf_state is not st and self._hex_buf:
                        self._flush_hex_buf(st)
                    self._hex_buf_state = st
                    self._hex_buf.append(b)
            i += 1

        self._flush_hex_buf(st)
        self._flush_paragraph(st)
        self._flush_table_if_open()

    def _handle_control_word(self, st: _RtfState, word: str, param: int | None, pos: int) -> int:
        # Обработка \* <destination>
        if st.ignorable_pending:
            st.ignorable_pending = False
            if word in ("shppict", "fldrslt"):
                return pos
            st.skip = True
            return pos

        if st.skip:
            return pos

        # Кодировки документа
        if word == "ansicpg" and param is not None:
            enc = _ANSICPG_TO_ENCODING.get(param)
            if enc:
                self.default_encoding = enc
                st.encoding = enc
            return pos
        if word == "mac":
            self.default_encoding = "mac_roman"
            st.encoding = "mac_roman"
            return pos
        if word == "pc":
            self.default_encoding = "cp437"
            st.encoding = "cp437"
            return pos
        if word == "pca":
            self.default_encoding = "cp850"
            st.encoding = "cp850"
            return pos
        if word == "uc" and param is not None:
            st.uc = max(0, param)
            return pos

        # Unicode escape \uN
        if word == "u" and param is not None:
            code = param if param >= 0 else param + 65536
            if 0 <= code <= 0x10FFFF and not (0xD800 <= code <= 0xDFFF):
                self._emit_text(st, chr(code))
            return pos

        # Переключение destination-групп
        if word == "fonttbl":
            st.dest = "fonttbl"
            return pos
        if word == "stylesheet":
            st.dest = "stylesheet"
            return pos
        if word == "info":
            st.dest = "info"
            return pos
        if word == "pict":
            st.dest = "pict"
            st.pict_mime = ""
            st.pict_hex = bytearray()
            st.pict_bin = b""
            st.pict_overflow = False
            return pos
        if word == "footnote":
            if not self.meta_only:
                self._note_counter += 1
                fid = f"rtf_fn_{self._note_counter}"
                if not self._para_in_table:
                    self._cur_para.runs.append(
                        _InlineRun(note_id=fid, note_label=f"[{self._note_counter}]")
                    )
                st.dest = "footnote"
                st.footnote_id = fid
                st.footnote_paras = []
                st.footnote_cur = []
            else:
                st.skip = True
            return pos
        if word in _SKIP_DESTINATIONS:
            st.skip = True
            return pos

        # Специализированные контексты
        if st.dest == "fonttbl_entry":
            if word == "f" and param is not None:
                st.font_entry_id = param
            elif word == "fcharset" and param is not None:
                enc = _FCHARSET_TO_ENCODING.get(param)
                if enc:
                    st.font_entry_enc = enc
            elif word == "cpg" and param is not None:
                enc = _ANSICPG_TO_ENCODING.get(param)
                if enc:
                    st.font_entry_enc = enc
            return pos

        if st.dest == "stylesheet_entry":
            if word == "s" and param is not None and st.style_entry_id is None:
                st.style_entry_id = param
            return pos

        if st.dest == "info_sub":
            if word in _INFO_FIELD_WORDS:
                st.dest = "info_field"
                st.info_field = word
                st.info_buf = []
            else:
                st.skip = True
            return pos

        if st.dest == "pict":
            if word == "pngblip":
                st.pict_mime = "image/png"
            elif word == "jpegblip":
                st.pict_mime = "image/jpeg"
            return pos

        if st.dest in ("fonttbl", "stylesheet", "info"):
            return pos

        if self.meta_only:
            return pos

        # Спецсимволы
        if word in _SPECIAL_CHARS:
            self._emit_text(st, _SPECIAL_CHARS[word])
            return pos

        # Форматирование текста
        if word == "plain":
            st.bold = False
            st.italic = False
            st.strike = False
            st.sup = False
            st.sub = False
            st.font_size = 24
            st.font_id = None
            return pos
        if word == "b":
            st.bold = param != 0
            return pos
        if word == "i":
            st.italic = param != 0
            return pos
        if word in ("strike", "striked"):
            st.strike = param != 0
            return pos
        if word == "super":
            st.sup = True
            st.sub = False
            return pos
        if word == "sub":
            st.sub = True
            st.sup = False
            return pos
        if word == "nosupersub":
            st.sup = False
            st.sub = False
            return pos
        if word == "f" and param is not None:
            st.font_id = param
            return pos
        if word == "fs" and param is not None and param > 0:
            st.font_size = param
            return pos

        # Структура абзацев, заголовков и таблиц (только вне сносок)
        if st.dest == "footnote":
            if word in ("par", "line"):
                self._flush_paragraph(st)
            return pos

        if word == "pard":
            self._para_heading_level = None
            self._para_in_table = False
            return pos
        if word == "s" and param is not None:
            if param in self.style_heading_levels:
                self._para_heading_level = self.style_heading_levels[param]
            return pos
        if word == "outlinelevel" and param is not None and 0 <= param <= 5:
            self._para_heading_level = param + 1
            return pos
        if word == "intbl":
            self._para_in_table = True
            return pos
        if word == "trowd":
            if self._cur_row:
                self._table_rows.append(self._cur_row)
                self._cur_row = []
            self._cur_cell_parts.clear()
            return pos
        if word == "cell":
            cell_txt = _clean_text("".join(self._cur_cell_parts))
            self._cur_cell_parts.clear()
            self._cur_row.append(cell_txt)
            return pos
        if word == "row":
            if self._cur_cell_parts:
                self._cur_row.append(_clean_text("".join(self._cur_cell_parts)))
                self._cur_cell_parts.clear()
            if self._cur_row:
                self._table_rows.append(self._cur_row)
                self._cur_row = []
            self._para_in_table = False
            return pos
        if word in ("par", "page", "sect"):
            self._flush_paragraph(st)
            return pos
        if word == "line":
            self._emit_text(st, " ")
            return pos

        return pos


def _read_rtf_bytes_limited(filepath: str, *, max_bytes: int = _MAX_RTF_FILE_BYTES) -> bytes:
    if not filepath or not os.path.isfile(filepath):
        raise DocImportError(f"RTF file not found: {filepath}")
    if max_bytes == _MAX_RTF_FILE_BYTES:
        size = os.path.getsize(filepath)
        if size > max_bytes:
            raise DocImportError(f"RTF file exceeds size limit ({max_bytes} bytes): {filepath}")
    with open(filepath, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    if max_bytes == _MAX_RTF_FILE_BYTES and len(raw) > max_bytes:
        raise DocImportError(f"RTF file exceeds size limit ({max_bytes} bytes): {filepath}")
    return raw[:max_bytes] if len(raw) > max_bytes else raw


def _parse_rtf_info_to_meta(info: dict[str, str], filepath: str) -> dict[str, Any]:
    fallback_authors, fallback_title = _infer_author_title_from_filename(filepath)
    title = info.get("title") or fallback_title
    raw_author = info.get("author") or ""
    if raw_author:
        authors = [_split_person_name(p) for p in re.split(r"[;,]", raw_author) if p.strip()]
    else:
        authors = fallback_authors
    raw_subjects: list[str] = []
    for key in ("subject", "keywords"):
        val = info.get(key) or ""
        if val:
            raw_subjects.extend(p.strip() for p in re.split(r"[;,]", val) if p.strip())
    genres = normalize_genre_list(raw_subjects)
    annotation = info.get("doccomm") or ""
    publisher = info.get("company") or ""
    return {
        "title": title,
        "authors": authors or [("", "", "")],
        "genres": genres,
        "annotation": annotation,
        "publisher": publisher,
        "lang": "ru",
    }


def extract_rtf_metadata(filepath: str) -> dict[str, Any]:
    """Быстро извлекает метаданные из блока \\info в начале .rtf (без разбора всего тела)."""
    raw = _read_rtf_bytes_limited(filepath, max_bytes=_MAX_RTF_META_HEAD_BYTES)
    parser = _RtfDocumentParser(raw, meta_only=True)
    parser.parse()
    return _parse_rtf_info_to_meta(parser.info, filepath)


def _append_runs_to_fb2_p(p_el: ET.Element, runs: list[_InlineRun], footnotes: dict[str, tuple[str, list[str]]]) -> None:
    for run in runs:
        if run.image_id:
            ET.SubElement(p_el, _fb2_tag("image"), {f"{{{XLINK_NS}}}href": f"#{run.image_id}"})
            continue
        if run.note_id:
            if run.note_id in footnotes:
                a_el = ET.SubElement(
                    p_el,
                    _fb2_tag("a"),
                    {f"{{{XLINK_NS}}}href": f"#{run.note_id}", "type": "note"},
                )
                a_el.text = run.note_label or "[*]"
            continue
        if not run.text:
            continue
        holder = p_el
        if run.bold:
            holder = ET.SubElement(holder, _fb2_tag("strong"))
        if run.italic:
            holder = ET.SubElement(holder, _fb2_tag("emphasis"))
        if run.strike:
            holder = ET.SubElement(holder, _fb2_tag("strikethrough"))
        if run.sup:
            holder = ET.SubElement(holder, _fb2_tag("sup"))
        elif run.sub:
            holder = ET.SubElement(holder, _fb2_tag("sub"))
        _append_text_to_fb2_el(holder, run.text)


def rtf_to_fb2_bytes(filepath: str) -> bytes:
    """Конвертирует файл .rtf в байты FB2 2.1 XML без внешних зависимостей."""
    raw = _read_rtf_bytes_limited(filepath)
    parser = _RtfDocumentParser(raw, meta_only=False)
    parser.parse()

    meta = _parse_rtf_info_to_meta(parser.info, filepath)
    fb2, body = _build_fb2_shell(
        title=meta["title"],
        authors=meta["authors"],
        genres=meta["genres"],
        lang=meta["lang"],
        annotation=meta["annotation"],
        publisher=meta["publisher"],
        program_used="Versto RTF Importer",
    )

    cur_sec = ET.SubElement(body, _fb2_tag("section"))

    for kind, payload in parser.blocks:
        if kind == "table":
            rows: list[list[str]] = payload
            if not rows:
                continue
            tbl = ET.SubElement(cur_sec, _fb2_tag("table"))
            for row in rows:
                if not row or not any(c for c in row):
                    continue
                fb_tr = ET.SubElement(tbl, _fb2_tag("tr"))
                for cell_txt in row:
                    fb_td = ET.SubElement(fb_tr, _fb2_tag("td"))
                    fb_td.text = cell_txt
            if len(tbl) == 0:
                cur_sec.remove(tbl)
            continue

        para: _ParsedParagraph = payload
        has_img = any(r.image_id for r in para.runs)
        has_note = any(r.note_id and r.note_id in parser.footnotes for r in para.runs)
        plain_txt = _clean_text("".join(r.text for r in para.runs if r.text))
        if not plain_txt and not has_img and not has_note:
            continue

        h_lvl = para.heading_level
        if h_lvl is None and not has_img and not has_note and len(plain_txt) <= 100:
            if _RTF_HEADING_FALLBACK_RE.match(plain_txt):
                h_lvl = 1

        if h_lvl is not None and plain_txt and not has_img:
            if h_lvl in (0, 1, 2):
                if len(cur_sec) > 0:
                    cur_sec = ET.SubElement(body, _fb2_tag("section"))
                t_el = ET.SubElement(cur_sec, _fb2_tag("title"))
                ET.SubElement(t_el, _fb2_tag("p")).text = plain_txt
            else:
                ET.SubElement(cur_sec, _fb2_tag("subtitle")).text = plain_txt
            continue

        p_el = ET.SubElement(cur_sec, _fb2_tag("p"))
        _append_runs_to_fb2_p(p_el, para.runs, parser.footnotes)

    if len(cur_sec) == 0 and len(body) > 1:
        body.remove(cur_sec)
    if len(body) == 0 or (len(body) == 1 and len(body[0]) == 0):
        if len(body) == 0:
            ET.SubElement(body, _fb2_tag("section"))
        ET.SubElement(body[0], _fb2_tag("p")).text = meta["title"]

    _append_notes_and_binaries(fb2, parser.footnotes, parser.binaries)
    return serialize_fb2_root(fb2)
