"""Format readers and reader selection.

Readers only split and classify text; see ``labcsv.readers.base``.
"""

from __future__ import annotations

from pathlib import Path

from labcsv.readers.base import ParsedFile, Reader
from labcsv.readers.biologic_mpt import BiologicMptReader
from labcsv.readers.gamry_dta import GamryDtaReader
from labcsv.readers.generic import GenericReader
from labcsv.sniff import decode_bytes

# Most specific first; the generic reader accepts any delimited numeric table.
READERS: tuple[Reader, ...] = (GamryDtaReader(), BiologicMptReader(), GenericReader())
_HEAD_BYTES = 64 * 1024


def choose_reader(path: Path) -> Reader:
    with path.open("rb") as fh:
        head = decode_bytes(fh.read(_HEAD_BYTES)).text
    for reader in READERS:
        if reader.can_read(head):
            return reader
    return READERS[-1]


def read_file(path: Path) -> ParsedFile:
    """Read a file with the first reader that recognises it."""
    return choose_reader(path).read(path)


__all__ = ["READERS", "ParsedFile", "Reader", "choose_reader", "read_file"]
