"""Privacy guards: zero-name outbound check, pure-stdlib EXIF/metadata stripping, and PII/artifact scanning.

Zero third-party dependencies — 100% Python standard library.
"""

from __future__ import annotations

import codecs
import html
import itertools
import os
import re
import struct
import tarfile
import urllib.parse
import zipfile
import zlib
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from .gedcom import decode_gedcom
from .privacy import (
    _MARKUP_RE,
    _UNSPACED_RE,
    _fold_text,
    _name_words,
    _plain_reading,
    _words,
)

# Starts at the "@", so that long runs of dots or letters without one cost nothing.
_EMAIL_RE = re.compile(r"(?<=[\w.%+-])@((?:[\w-]{1,63}\.)+[^\W\d_]{2,63})")
_LOCAL_PART_RE = re.compile(r"[\w.%+-]+\Z")
# GEDCOM 5.5.1 doubles every "@"; web pages and mailing lists disguise it.
_AT_RE = re.compile(r"@@|%40|\uff20|[ \t]?[\[({]at[\])}][ \t]?", re.IGNORECASE)
_GEDCOM_WRAP_RE = re.compile(r"(?<![\r\n])[\r\n]+[ \t]*\d{1,2} CON([CT])(?: |(?![^\r\n]))")
_JSON_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_SSN_RE = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b|(?<=\bSSN )\d{3} ?\d{2} ?\d{4}\b")
_SECRET_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_pat", re.compile(r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|github_pat_\w{20,}|ghs_\d+_eyJ[\w.-]+)")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
)
_SAFE_EMAIL_DOMAINS = (
    ".example",
    ".invalid",
    "@example.com",
    "@example.org",
    "@example.net",
    "@users.noreply.github.com",
    "@noreply.nousresearch.com",
    "@localhost",
)
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
# Optional chunks that only describe pixels and animation. Everything else is dropped, also chunks the
# specification does not know: previews, layers and signed "content credentials" name people and places.
_PNG_KEEP_CHUNKS = frozenset(
    {b"tRNS", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"cICP", b"mDCV", b"cLLI", b"bKGD", b"hIST", b"pHYs", b"sPLT", b"acTL", b"fcTL", b"fdAT"}
)
_PNG_MAX_CHUNK_LEN = 0x7FFFFFFF
_ZIP_SUFFIXES = (".zip", ".whl", ".mcpb")
_TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
_NAME_FIELD_RE = re.compile(r"(?:last|first|given|family|maiden|middle|full)[ _-]?names?|surnames?|forenames?|\b[fl]name\b|\bgiven\b|person", re.IGNORECASE)


def _decoded(value: Any) -> str:
    """``value`` without any layer of percent-encoding, read as UTF-8 and as Latin-1."""
    readings = []
    for encoding in ("utf-8", "latin-1"):
        text = str(value)
        for _ in range(5):
            text = urllib.parse.unquote_plus(text, encoding=encoding, errors="replace")
        readings.append(text)
    return " | ".join(readings)


def check_zero_name_outbound(
    url: str,
    params: dict[str, Any] | None,
    known_names: Iterable[str],
) -> dict[str, Any]:
    """Verify an outbound enrichment request transmits zero personal names from ``known_names``.

    Designed for place/coordinate/date enrichment endpoints (e.g., geocoding, historical
    borders, weather, Wikidata date queries) where person names must stay strictly local.

    A name counts as sent when two of its words occur anywhere in the request, in any order, field, case or
    spelling of accents, or when a field such as ``surname=`` holds one of them. A place that happens to
    contain two words of a name is reported too. ``names_checked`` says how many names could be looked for.
    """
    parsed = urllib.parse.urlsplit(str(url))
    fields: list[tuple[Any, Any]] = [("", parsed.netloc), ("", parsed.path), ("", parsed.fragment)]
    fields += [part.partition("=")[::2] for part in re.split("[&;]", parsed.query)]
    fields += (params or {}).items()
    sent: set[str] = set()
    sent_as_name: set[str] = set()
    packed = ""
    for key, value in fields:
        words = _words(f"{_decoded(key)} {_decoded(value)}")
        sent.update(words)
        packed += "".join(words) + " "
        if _NAME_FIELD_RE.search(str(key)):
            sent_as_name.update(words)

    rest_of: dict[str, set[str]] = defaultdict(set)  # "caseyrivera" may be "casey" and "rivera"
    for word in sent:
        for i in range(1, len(word) if len(word) <= 200 else 0):
            rest_of[word[:i]].add(word[i:])

    def is_sent(words: list[str]) -> bool:
        if sent_as_name.intersection(words) or len(sent.intersection(words)) >= min(2, len(set(words))):
            return True
        own = set(words)
        if any(rest in own and (rest != word or words.count(word) > 1) for word in own for rest in rest_of.get(word, ())):
            return True
        if not any(map(_UNSPACED_RE.search, words)):
            return False
        joined = [a + b for a, b in itertools.permutations(words[:20], 2)] or words
        return any(name in packed and _UNSPACED_RE.search(name) for name in joined)

    names = {" ".join(str(name).split()) for name in ([known_names] if isinstance(known_names, str) else known_names)}
    words_of = {name: words for name in names if (words := _name_words(name))}
    leaked = sorted(name for name, words in words_of.items() if is_sent(words))
    return {
        "safe": not leaked,
        "leaked_names": leaked,
        "names_checked": len(words_of),
        "host": parsed.hostname or "",
    }


def _strip_jpeg_metadata(raw: bytes) -> tuple[bytes, dict[str, Any]]:
    """Strip APPn, COM and any post-EOI trailing bytes across single & progressive JPEGs."""
    n = len(raw)
    if n < 4:
        raise ValueError("Truncated JPEG stream")
    out = bytearray(b"\xff\xd8")
    pos = 2
    stripped: list[str] = []
    saw_eoi = False

    while pos < n:
        if raw[pos] != 0xFF:
            raise ValueError("Invalid JPEG stream structure")
        while pos < n and raw[pos] == 0xFF:
            pos += 1
        if pos >= n:
            raise ValueError("Truncated JPEG marker")
        marker = raw[pos]
        pos += 1

        if marker == 0xD9:  # EOI — terminate cleanly; drop any trailing post-EOI payload
            out.extend(b"\xff\xd9")
            saw_eoi = True
            if pos < n:
                stripped.append("POST_EOI_TRAILER")
            break
        if marker == 0x00 or marker == 0xD8:
            raise ValueError(f"Unexpected JPEG marker 0xFF{marker:02X}")
        if (0xD0 <= marker <= 0xD7) or marker == 0x01:  # standalone RSTn / TEM
            out.extend(bytes([0xFF, marker]))
            continue

        if pos + 2 > n:
            raise ValueError("Truncated JPEG segment length")
        seg_len = struct.unpack(">H", raw[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            raise ValueError("Corrupt JPEG segment length")
        seg_body = raw[pos : pos + seg_len]
        pos += seg_len

        if marker == 0xDA:  # SOS — copy header, then scan entropy-coded data to next real marker
            out.extend(b"\xff\xda")
            out.extend(seg_body)
            found_next_marker = False
            while pos < n:
                b = raw[pos]
                if b != 0xFF:
                    out.append(b)
                    pos += 1
                    continue
                ff_start = pos
                while pos < n and raw[pos] == 0xFF:
                    pos += 1
                if pos >= n:
                    raise ValueError("Truncated JPEG entropy stream")
                nxt = raw[pos]
                if nxt == 0x00:  # byte-stuffed 0xFF inside entropy stream
                    out.extend(b"\xff\x00")
                    pos += 1
                    continue
                if 0xD0 <= nxt <= 0xD7:  # RST0..RST7 restart marker inside scan
                    out.extend(bytes([0xFF, nxt]))
                    pos += 1
                    continue
                # Real marker (EOI, next SOS in progressive JPEG, DHT, inter-scan APPn/COM, etc.)
                pos = ff_start
                found_next_marker = True
                break
            if not found_next_marker:
                raise ValueError("Truncated JPEG: missing marker after SOS entropy data")
            continue

        if marker == 0xE0 and seg_body[2:7] == b"JFIF\x00":
            if seg_len > 16:  # an embedded thumbnail still shows what was cropped out of the picture
                seg_body = b"\x00\x10" + seg_body[2:14] + b"\x00\x00"
                stripped.append("APP0_THUMBNAIL")
        elif marker == 0xEE and seg_body[2:7] == b"Adobe" and seg_len >= 14:
            seg_body = b"\x00\x0e" + seg_body[2:14]  # colour coding: without it YCCK and some RGB pictures change colour
        elif 0xE0 <= marker <= 0xEF or marker == 0xFE:  # EXIF, XMP, IPTC, ICC, comments
            stripped.append("COM" if marker == 0xFE else f"APP{marker - 0xE0}")
            continue
        elif not (0xC0 <= marker <= 0xCF or 0xDB <= marker <= 0xDF):  # neither a frame header nor a table
            raise ValueError(f"Unsupported JPEG segment 0xFF{marker:02X}")
        out.extend(bytes([0xFF, marker]))
        out.extend(seg_body)

    if not saw_eoi:
        raise ValueError("Truncated JPEG: missing EOI marker")
    return bytes(out), {"format": "jpeg", "stripped_segments": stripped, "bytes_removed": len(raw) - len(out)}


def _strip_png_metadata(raw: bytes) -> tuple[bytes, dict[str, Any]]:
    """Strip metadata chunks from PNG after validating IHDR-first, CRC-32, bounds, and IEND."""
    n = len(raw)
    if n < 8 + 12:
        raise ValueError("Truncated PNG stream")
    out = bytearray(_PNG_SIG)
    pos = 8
    stripped: list[str] = []
    chunk_index = 0
    saw_iend = False

    while pos < n:
        if pos + 12 > n:
            raise ValueError("Truncated PNG chunk")
        chunk_len = struct.unpack(">I", raw[pos : pos + 4])[0]
        if chunk_len > _PNG_MAX_CHUNK_LEN:
            raise ValueError("Corrupt PNG chunk length exceeds 0x7FFFFFFF")
        chunk_type = raw[pos + 4 : pos + 8]
        chunk_end = pos + 12 + chunk_len
        if chunk_end > n:
            raise ValueError("Corrupt PNG chunk length")
        if chunk_index == 0 and chunk_type != b"IHDR":
            raise ValueError("Invalid PNG: first chunk must be IHDR")

        data_start = pos + 8
        data_end = data_start + chunk_len
        expected_crc = struct.unpack(">I", raw[data_end:chunk_end])[0]
        actual_crc = zlib.crc32(raw[pos + 4 : data_end]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"Corrupt PNG chunk CRC in {chunk_type.decode('ascii', errors='replace')}")

        if chunk_type[0] & 0x20 and chunk_type not in _PNG_KEEP_CHUNKS:  # lower case: not needed to show the picture
            stripped.append(chunk_type.decode("ascii", errors="replace"))
        else:
            out.extend(raw[pos:chunk_end])

        pos = chunk_end
        chunk_index += 1
        if chunk_type == b"IEND":
            saw_iend = True
            if pos < n:
                stripped.append("POST_IEND_TRAILER")
            break

    if not saw_iend:
        raise ValueError("Truncated PNG: missing IEND chunk")
    return bytes(out), {"format": "png", "stripped_segments": stripped, "bytes_removed": len(raw) - len(out)}


def strip_image_metadata_bytes(data: bytes) -> tuple[bytes, dict[str, Any]]:
    """Strip EXIF, GPS, XMP, IPTC, comments, and text chunks from JPEG or PNG bytes.

    Pure Python stdlib parser: validates stream integrity (JPEG EOI / progressive scans;
    PNG IHDR-first, CRC-32, IEND) and drops metadata segments plus any post-EOI/post-IEND trailers.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes")
    raw = bytes(data)
    if raw.startswith(b"\xff\xd8"):
        return _strip_jpeg_metadata(raw)
    if raw.startswith(_PNG_SIG):
        return _strip_png_metadata(raw)
    raise ValueError("Unsupported image format; only JPEG and PNG are supported by stdlib stripper")


def _is_safe_placeholder_email(email: str) -> bool:
    low = email.lower()
    if low.startswith("noreply@"):
        return True
    return any(low.endswith(dom) for dom in _SAFE_EMAIL_DOMAINS)


def _deny_patterns(denylist: str | Iterable[str]) -> list[tuple[int, str, re.Pattern[str]]]:
    """Return (length, last word, pattern for folded text) of every term."""
    patterns = []
    gap = r"[\W_]{0,40}"
    for term in [denylist] if isinstance(denylist, str) else denylist:
        cleaned = str(term).strip()
        if not cleaned:
            continue
        words = re.findall(r"[^\W_]+", _fold_text(cleaned))
        if not words:
            raise ValueError("denylist terms must contain letters or digits")
        *given, last = words
        forms = [gap.join(words)]  # "casey /rivera/", "casey_rivera", "caseyrivera"
        if given and not re.search(r"\d", cleaned):
            forms.append(gap.join([last, *given]))  # "rivera, casey"
            if len(given) == 1:  # "casey ann rivera", "2 surn rivera 2 givn casey", '"casey", "surname": "rivera"'
                between = r"(?:[\W\d_]{1,6}[^\W\d_]+){1,2}[\W\d_]{1,6}"
                forms += [given[0] + between + last, last + between + given[0]]
        pattern = f"(?:{'|'.join(forms)})"
        if not _UNSPACED_RE.search(cleaned):
            before, after = (r"\d" if char.isdigit() else r"[^\W\d_]" for char in (words[0][0], last[-1]))
            pattern = f"(?<!{before}){pattern}(?!{after})"
        patterns.append((len(cleaned), last, re.compile(pattern)))
    return patterns


def _scan_text(text: str, source: str, deny: list[tuple[int, str, re.Pattern[str]]]) -> list[dict[str, Any]]:
    # Undo what splits or disguises a name or an address: GEDCOM line wrapping, JSON and HTML escapes.
    text = _GEDCOM_WRAP_RE.sub(lambda m: "" if m.group(1) == "C" else "\n", text)
    if "\\u" in text:
        text = _JSON_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), text)
    text = _AT_RE.sub("@", html.unescape(text))

    findings: list[dict[str, Any]] = []
    for m in _EMAIL_RE.finditer(text):
        local = _LOCAL_PART_RE.search(text[max(0, m.start() - 64) : m.start()])
        if local and not _is_safe_placeholder_email(local.group() + m.group()):
            findings.append({"source": source, "kind": "personal_email", "match_preview": f"***@{m.group(1)}"})
    for _ssn in _SSN_RE.finditer(text):
        findings.append({"source": source, "kind": "ssn_pattern", "match_preview": "***-**-****"})
    for kind, pattern in _SECRET_RES:
        if pattern.search(text):
            findings.append({"source": source, "kind": kind, "match_preview": "<redacted>"})
    if deny:
        if "<" in text:  # <given>Casey</given><surname>Rivera</surname>
            text += "\n|\n" + _MARKUP_RE.sub(" ", text)
        if (plain := _plain_reading(text)) != text:  # media/Casey%20Rivera.jpg
            text += "\n|\n" + plain
        folded = " ".join(map(_fold_text, text.splitlines()))  # line by line: folding needs a lot of memory
        for length, last, pattern in deny:
            if last in folded and pattern.search(folded):
                findings.append({"source": source, "kind": "denylist_term", "match_preview": f"len={length}"})
    return findings


def scan_text_for_pii(
    text: str,
    *,
    source_name: str = "<memory>",
    denylist: str | Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Scan text for personal emails, SSNs, secrets, and optional denylisted terms.

    A denylisted term is found whatever its case, accents and punctuation (``Casey /Rivera/``,
    ``casey_rivera.jpg``) and with its last word first. A two-word name is also found with one or two words
    in between: middle names, or the labels of separate fields.
    """
    return _scan_text(text, source_name, _deny_patterns(denylist))


def _stray_byte_as_cp1252(exc: UnicodeError) -> tuple[str, int]:
    if not isinstance(exc, UnicodeDecodeError):
        raise exc
    return exc.object[exc.start : exc.end].decode("cp1252", errors="replace"), exc.end


codecs.register_error("open_genealogy.stray_byte", _stray_byte_as_cp1252)


def _blob_text(blob: bytes) -> str | None:
    """Text of a file, or None when it is binary (pictures, PDF, nested archives)."""
    utf16 = blob[:2] in (b"\xff\xfe", b"\xfe\xff", b"\x30\x00", b"\x00\x30")
    if not utf16 and (b"\x00" in blob[:4096] or blob.startswith(b"%PDF")):
        return None
    try:
        return decode_gedcom(blob)
    except ValueError:
        return blob.decode("utf-16", errors="replace") if utf16 else blob.decode("utf-8", errors="open_genealogy.stray_byte")


def _is_link(path: Path) -> bool:
    """True for a symlink, and for a Windows junction, which ``Path.is_symlink`` does not report."""
    # 0xA0000003 is stat.IO_REPARSE_TAG_MOUNT_POINT, a constant that exists only on Windows.
    return path.is_symlink() or (os.path.lexists(path) and getattr(path.lstat(), "st_reparse_tag", 0) == 0xA0000003)


def scan_path_for_pii(
    target: str | Path,
    *,
    denylist: str | Iterable[str] = (),
    max_file_bytes: int = 2_000_000,
) -> dict[str, Any]:
    """Scan a file, a directory, a zip-based file or a tar archive for PII and secrets.

    File and member names are scanned too. ``clean`` speaks only for what was read: ``complete`` is False when
    something was skipped (too large, binary, a link). Pictures count as binary: their metadata is not read.
    Directories named .git, __pycache__, .pytest_cache, .ruff_cache and node_modules are left out.
    """
    if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int) or max_file_bytes < 1:
        raise ValueError("max_file_bytes must be a positive integer")

    path = Path(target)
    if path.is_symlink():
        raise ValueError("Symlinks are not permitted as scan target.")
    if not path.exists():
        raise FileNotFoundError(f"Scan target not found: {path}")

    deny = _deny_patterns(denylist)
    findings: list[dict[str, Any]] = []
    files_scanned = 0
    skipped = {"oversized": 0, "binary": 0, "symlinks": 0}
    ignore_dirs = frozenset({".git", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"})

    def _scan(label: str, name: str, blob: bytes) -> None:
        nonlocal files_scanned
        findings.extend(_scan_text(name, f"{label} (file name)", deny))
        if len(blob) > max_file_bytes:
            skipped["oversized"] += 1
            return
        text = _blob_text(blob)
        if text is None:
            skipped["binary"] += 1
            return
        files_scanned += 1
        findings.extend(_scan_text(text, label, deny))

    def _scan_file(fp: Path) -> None:
        if _is_link(fp):
            skipped["symlinks"] += 1
            return
        # Names above the target belong to the machine, not to what is scanned.
        name = fp.relative_to(path).as_posix() if fp != path else fp.name
        suffixes = "".join(fp.suffixes).lower()
        with fp.open("rb") as fh:
            blob = fh.read(max_file_bytes + 1)
        if suffixes.endswith(_ZIP_SUFFIXES) or (blob.startswith(b"PK") and zipfile.is_zipfile(fp)):  # also .gdz, .docx, .epub
            with zipfile.ZipFile(fp, "r") as zf:
                for info in zf.infolist():
                    if not info.is_dir():
                        with zf.open(info, "r") as member_fh:
                            _scan(f"{fp.name}!{info.filename}", info.filename, member_fh.read(max_file_bytes + 1))
        elif suffixes.endswith(_TAR_SUFFIXES):
            with tarfile.open(fp, "r:*") as tf:
                for member in tf.getmembers():
                    extracted = tf.extractfile(member) if member.isfile() else None
                    if extracted is not None:
                        with extracted:
                            _scan(f"{fp.name}!{member.name}", member.name, extracted.read(max_file_bytes + 1))
        else:
            _scan(str(fp), name, blob)
            return
        findings.extend(_scan_text(name, f"{fp} (file name)", deny))

    def _raise(exc: OSError) -> None:
        raise exc

    if path.is_file():
        _scan_file(path)
    else:
        for dirpath, dirnames, filenames in os.walk(path, onerror=_raise, followlinks=False):
            cur = Path(dirpath)
            kept: list[str] = []
            for d in sorted(dirnames):
                if d in ignore_dirs:
                    continue
                if _is_link(cur / d):
                    skipped["symlinks"] += 1
                    continue
                kept.append(d)
            dirnames[:] = kept
            for fname in sorted(filenames):
                _scan_file(cur / fname)

    return {
        "clean": len(findings) == 0,
        "complete": not any(skipped.values()),
        "target": str(path),
        "files_scanned": files_scanned,
        "skipped_oversized": skipped["oversized"],
        "skipped_binary": skipped["binary"],
        "skipped_symlinks": skipped["symlinks"],
        "finding_count": len(findings),
        "findings": findings,
    }
