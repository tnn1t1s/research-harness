"""RecordIO framing for the Medios SUBSCRIBE stream."""

from __future__ import annotations

MAX_HEADER_BYTES = 20


class RecordIOError(ValueError):
    pass


class Decoder:
    def __init__(self, max_record_bytes: int):
        self._max = max_record_bytes
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        out: list[bytes] = []
        while True:
            nl = self._buf.find(b"\n")
            if nl < 0:
                if len(self._buf) > MAX_HEADER_BYTES:
                    raise RecordIOError(f"no record header in {len(self._buf)} buffered bytes")
                return out
            header = bytes(self._buf[:nl])
            if not header.isdigit():
                raise RecordIOError(f"bad record header {header[:MAX_HEADER_BYTES]!r}")
            size = int(header)
            if size > self._max:
                raise RecordIOError(f"record of {size} bytes exceeds limit {self._max}")
            end = nl + 1 + size
            if len(self._buf) < end:
                return out
            out.append(bytes(self._buf[nl + 1 : end]))
            del self._buf[:end]

    @property
    def pending(self) -> int:
        return len(self._buf)
