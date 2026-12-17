"""Read and write legacy JSON and modern protobuf APKG media indexes."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile

from .apkg_codec import (
    ApkgReadError,
    _compress_anki21b,
    _decompress_anki21b,
    _encode_varint,
    _protobuf_bytes_field,
    _protobuf_parts,
    _replace_protobuf_text,
    decode_media_payload,
)
from .models import DeckPackage


def _check_media_keys(keys) -> None:
    # A media deletion must never target the collection or other ZIP metadata.
    if any(not re.fullmatch(r"0|[1-9][0-9]*", key) for key in keys):
        raise ValueError("미디어 인덱스에 잘못된 파일 번호가 있습니다.")


def _read_media_map(
    archive: zipfile.ZipFile,
    entries: set[str],
    *,
    sizes: dict[str, int] | None = None,
    records: dict[str, bytes] | None = None,
) -> dict[str, str]:
    if "media" not in entries:
        if any(name.isdigit() for name in entries):
            raise ApkgReadError("미디어 파일은 있지만 미디어 인덱스가 없습니다.")
        return {}
    try:
        content = archive.read("media")
        compressed = content.startswith(b"\x28\xb5\x2f\xfd")
        if compressed:
            content = _decompress_anki21b(content)
        try:
            raw = json.loads(content.decode("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("미디어 인덱스가 예상한 형식이 아닙니다.")
            if any(not isinstance(name, str) or not name for name in raw.values()):
                raise ValueError("미디어 파일 이름이 올바르지 않습니다.")
            _check_media_keys(raw)
            output = raw
        except (UnicodeDecodeError, json.JSONDecodeError):
            if not compressed or "collection.anki21b" not in entries:
                raise ValueError("기존 APKG의 미디어 인덱스는 JSON 객체여야 합니다.")
            # collection.anki21b stores media metadata as protobuf. APKG media
            # payload entries retain the metadata message's zero-based order.
            output = {}
            parts = _protobuf_parts(content)
            if content and not parts.get(1):
                raise ValueError("미디어 항목을 찾지 못했습니다.")
            for index, entry in enumerate(parts.get(1, [])):
                numbers: dict[int, int] = {}
                fields = _protobuf_parts(entry, numbers)
                names = fields.get(1, [])
                if len(names) != 1 or not names[0]:
                    raise ValueError("미디어 파일 이름이 없습니다.")
                output[str(index)] = names[0].decode("utf-8")
                # The ZIP size includes Anki's inner zstd frame. The index
                # records the original file size, including zero-length files.
                if sizes is not None and str(index) in sizes and 2 in numbers:
                    sizes[str(index)] = numbers[2]
                hashes = fields.get(3, [])
                if records is not None and len(hashes) == 1 and len(hashes[0]) == 20 and 2 in numbers:
                    records[str(index)] = entry
        if not output and any(name.isdigit() for name in entries):
            raise ValueError("미디어 파일은 있지만 미디어 인덱스가 비어 있습니다.")
        return output
    except (OSError, AttributeError, ValueError) as exc:
        # A silently empty media map used to look identical to "no media in
        # this deck": every media feature (list/health/preview) would just
        # show zero files, and saving would overwrite the real media index
        # with an empty one while the actual bytes sat orphaned in the zip.
        # Fail loudly instead so a corrupted APKG never looks like a clean one.
        raise ApkgReadError("미디어 인덱스를 읽지 못했습니다. 이 APKG의 media 파일이 손상되었을 수 있습니다.") from exc


def _encode_modern_media_index(entries: list[tuple[str, bytes]]) -> bytes:
    """Encode Anki's modern media index (name, size, SHA-1 per entry)."""
    output = bytearray()
    for name, payload in entries:
        encoded_name = name.encode("utf-8")
        entry = bytearray(_protobuf_bytes_field(1, encoded_name))
        entry.extend(_encode_varint(2 << 3))
        entry.extend(_encode_varint(len(payload)))
        entry.extend(_protobuf_bytes_field(3, hashlib.sha1(payload).digest()))
        output.extend(_protobuf_bytes_field(1, bytes(entry)))
    return bytes(output)


def _index_for_copy(
    package: DeckPackage,
    source: zipfile.ZipFile,
    records: dict[str, bytes],
) -> bytes | None:
    """Return the index to copy, or None when a modern archive needs new member numbers."""
    if package.database_name.endswith(".anki21b"):
        original_names = _read_media_map(source, package.archive_entries, records=records)
        if (
            package.pending_media
            or package.removed_media
            or package.media != original_names
            or not records
            or len(records) != len(original_names)
        ):
            return None
        return source.read("media")

    payload = json.dumps(package.media, ensure_ascii=False).encode("utf-8")
    if "media" in package.archive_entries and source.read("media").startswith(b"\x28\xb5\x2f\xfd"):
        return _compress_anki21b(payload)
    return payload


def write_archive_contents(
    package: DeckPackage,
    source: zipfile.ZipFile,
    output: zipfile.ZipFile,
    updated_database: bytes,
) -> None:
    """Copy the APKG, replacing the collection and preserving unrelated archive entries."""
    records: dict[str, bytes] = {}
    media_index = _index_for_copy(package, source, records)
    for item in source.infolist():
        name = item.filename
        if name in package.removed_media:
            continue
        if media_index is None and name.isdigit():
            continue
        if name == package.database_name:
            output.writestr(item, updated_database)
        elif name == "media":
            if media_index is not None:
                output.writestr(item, media_index)
        else:
            output.writestr(item, source.read(name))

    if media_index is None:
        _write_modern_media(package, source, output, records)
        return
    if "media" not in package.archive_entries:
        output.writestr("media", media_index)
    for stored_name, staged_path in package.pending_media.items():
        output.write(staged_path, stored_name)


def _write_modern_media(
    package: DeckPackage,
    source: zipfile.ZipFile,
    output: zipfile.ZipFile,
    records: dict[str, bytes],
) -> None:
    """Reindex one member at a time. Unchanged Anki media already has a SHA-1 and zstd frame."""
    unindexed = {key for key in package.archive_entries if key.isdigit()} - package.media.keys() - package.removed_media
    if unindexed:
        raise ValueError("인덱스에 없는 미디어가 있어 파일 손실을 막기 위해 저장을 중단했습니다.")
    index = bytearray()
    for position, stored in enumerate(sorted(package.media, key=int)):
        name = package.media[stored]
        staged = package.pending_media.get(stored)
        if staged is None and stored not in package.archive_entries:
            raise ValueError(f"원본 미디어 파일을 찾을 수 없습니다: {name}")
        payload = staged.read_bytes() if staged else source.read(stored)
        # A staged replacement must never inherit the old checksum. For a
        # legacy index or incomplete metadata, rebuild from the actual bytes.
        if staged is None and stored in records and payload.startswith(b"\x28\xb5\x2f\xfd"):
            record = _replace_protobuf_text(records[stored], 1, name)
            index.extend(_protobuf_bytes_field(1, record))
        else:
            decoded = payload if staged else decode_media_payload(payload)
            index.extend(_encode_modern_media_index([(name, decoded)]))
            payload = _compress_anki21b(decoded)
        output.writestr(str(position), payload, compress_type=zipfile.ZIP_STORED)
    output.writestr("media", _compress_anki21b(bytes(index)), compress_type=zipfile.ZIP_STORED)
