"""Deterministic decoding of EPANET INP byte streams.

Policy (strict, no lossy replacement and no statistical guessing):

1. An explicit caller-supplied encoding wins; failure raises
   ``UndecodableInputError``.
2. A UTF-8 BOM decodes strictly as ``utf-8-sig`` (flagged via ``had_bom``).
3. Strict UTF-8 (covers pure-ASCII files and UTF-8 files without BOM).
4. Strict CP1254 (Windows Turkish, a superset of ISO-8859-9) when UTF-8 fails.
5. Otherwise raises ``UndecodableInputError`` naming the attempted encodings.
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass

SUPPORTED_ENCODINGS: tuple[str, ...] = ("utf-8", "utf-8-sig", "cp1254", "iso-8859-9")
_AUTODETECT_CHAIN: tuple[str, ...] = ("utf-8", "cp1254")


class UndecodableInputError(ValueError):
    """Raised when INP bytes cannot be decoded under any supported encoding."""

    def __init__(self, tried: tuple[str, ...], detail: str):
        self.tried = tried
        self.detail = detail
        super().__init__(
            f"could not decode the INP file using any supported encoding "
            f"({', '.join(tried)}): {detail}. Re-save the file as UTF-8, or "
            f"pass --encoding explicitly."
        )


#: Backward-compatible alias for ``UndecodableInputError``.
UndecodableUploadError = UndecodableInputError


@dataclass(frozen=True)
class DecodedSource:
    """Decoded text plus encoding provenance metadata."""

    text: str
    encoding: str
    declared: bool
    had_bom: bool

    @property
    def is_ascii(self) -> bool:
        return self.text.isascii()


def decode_inp(raw: bytes, declared_encoding: str | None = None) -> DecodedSource:
    """Decode raw INP bytes under the deterministic decoding policy."""
    if declared_encoding:
        normalized = declared_encoding.strip().lower().replace("_", "-")
        if normalized not in SUPPORTED_ENCODINGS:
            raise UndecodableInputError(
                SUPPORTED_ENCODINGS, f"'{declared_encoding}' is not a supported encoding"
            )
        try:
            text = raw.decode(normalized)
        except UnicodeDecodeError as exc:
            raise UndecodableInputError((normalized,), str(exc)) from exc
        had_bom = raw.startswith(codecs.BOM_UTF8)
        if had_bom and normalized in ("utf-8", "utf-8-sig"):
            text = raw.decode("utf-8-sig")
            normalized = "utf-8-sig"
        return DecodedSource(text=text, encoding=normalized, declared=True, had_bom=had_bom)

    if raw.startswith(codecs.BOM_UTF8):
        try:
            return DecodedSource(
                text=raw.decode("utf-8-sig"), encoding="utf-8-sig", declared=False, had_bom=True
            )
        except UnicodeDecodeError as exc:
            raise UndecodableInputError(("utf-8-sig",), str(exc)) from exc

    last_error = ""
    for encoding in _AUTODETECT_CHAIN:
        try:
            return DecodedSource(
                text=raw.decode(encoding), encoding=encoding, declared=False, had_bom=False
            )
        except UnicodeDecodeError as exc:
            last_error = str(exc)
    raise UndecodableInputError(_AUTODETECT_CHAIN, last_error)
