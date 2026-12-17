"""Encode and decode Anki protobuf fields and Zstandard payloads."""

from __future__ import annotations

import io


class ApkgReadError(RuntimeError):
    pass


def _decompress_anki21b(data: bytes) -> bytes:
    try:
        import zstandard
    except ImportError as exc:
        raise ApkgReadError("최신 Anki 덱을 열려면 zstandard 패키지가 필요합니다.") from exc
    try:
        # APKG uses a streaming Zstandard frame without a declared final size.
        with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data)) as reader:
            return reader.read()
    except zstandard.ZstdError as exc:
        raise ApkgReadError("최신 Anki 컬렉션 압축을 해제하지 못했습니다.") from exc


def decode_media_payload(data: bytes) -> bytes:
    """Return a usable media payload from classic and modern Anki packages.

    Recent Anki exports can store each numbered media entry as a Zstandard
    frame, not only ``collection.anki21b`` and the media index.
    """
    return _decompress_anki21b(data) if data.startswith(b"\x28\xb5\x2f\xfd") else data


def _protobuf_parts(blob: bytes, numbers: dict[int, int] | None = None) -> dict[int, list[bytes]]:
    """Read primitive protobuf fields without tying the inspector to Anki internals."""
    values: dict[int, list[bytes]] = {}
    index = 0
    while index < len(blob):
        key, index = _read_varint(blob, index)
        field, wire_type = key >> 3, key & 7
        if not 1 <= field < 2**29:
            raise ValueError("Invalid protobuf field number")
        if wire_type == 0:
            number, index = _read_varint(blob, index)
            if numbers is not None:
                numbers[field] = number
        elif wire_type == 1:
            index += 8
        elif wire_type == 2:
            length, index = _read_varint(blob, index)
            values.setdefault(field, []).append(blob[index : index + length])
            index += length
        elif wire_type == 5:
            index += 4
        else:
            raise ValueError("Unsupported protobuf wire type")
        if index > len(blob):
            raise ValueError("Truncated protobuf field")
    return values


def _read_varint(data: bytes, index: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while index < len(data):
        byte = data[index]
        index += 1
        if shift == 63 and byte > 1:
            raise ValueError("Protobuf varint exceeds 64 bits")
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, index
        shift += 7
    raise ValueError("Incomplete protobuf varint")


def _decode_protobuf_text(parts: dict[int, list[bytes]], field: int) -> str:
    value = parts.get(field, [b""])[0]
    return value.decode("utf-8", errors="replace")


def _encode_varint(value: int) -> bytes:
    output = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        output.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(output)


def _protobuf_bytes_field(field_number: int, value: bytes) -> bytes:
    return _encode_varint((field_number << 3) | 2) + _encode_varint(len(value)) + value


def _replace_protobuf_text(blob: bytes, field_number: int, text: str) -> bytes:
    return _replace_protobuf_bytes(blob, field_number, [text.encode("utf-8")])


def _replace_protobuf_bytes(blob: bytes, field_number: int, values: list[bytes]) -> bytes:
    """Replace all occurrences of a length-delimited field, preserving unknown data."""
    replacement = b"".join(_protobuf_bytes_field(field_number, value) for value in values)
    return _replace_protobuf_field(blob, field_number, 2, replacement)


def _replace_protobuf_field(blob: bytes, field_number: int, wire: int, replacement: bytes) -> bytes:
    _protobuf_parts(blob)  # Never write a partially decoded, malformed message.
    output = bytearray()
    index = 0
    replaced = False
    while index < len(blob):
        start = index
        key, index = _read_varint(blob, index)
        field, wire_type = key >> 3, key & 7
        if wire_type == 0:
            _, index = _read_varint(blob, index)
        elif wire_type == 1:
            index += 8
        elif wire_type == 2:
            length, payload_start = _read_varint(blob, index)
            index = payload_start + length
        elif wire_type == 5:
            index += 4
        else:
            raise ValueError("지원하지 않는 protobuf 형식입니다.")
        if field == field_number and wire_type == wire:
            if not replaced:
                output.extend(replacement)
                replaced = True
        else:
            output.extend(blob[start:index])
    if not replaced:
        output.extend(replacement)
    return bytes(output)


def _compress_anki21b(data: bytes) -> bytes:
    try:
        import zstandard
    except ImportError as exc:
        raise ApkgReadError("최신 Anki 덱을 저장하려면 zstandard 패키지가 필요합니다.") from exc
    return zstandard.ZstdCompressor(level=3).compress(data)
