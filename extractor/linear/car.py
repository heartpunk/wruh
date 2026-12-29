"""The CARv1 / CIDv1 / DAG-CBOR subset used by WRUH archives.

Only string-keyed maps, arrays, unsigned integers, text, and IPLD links
are emitted. Data are standard UnixFS files with bounded-size raw leaves.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

RAW = 0x55
DAG_PB = 0x70
DAG_CBOR = 0x71
BLOCK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class Link:
    cid: bytes


def _uvarint(value: int) -> bytes:
    result = bytearray()
    while value >= 0x80:
        result.append(value & 0x7f | 0x80)
        value >>= 7
    result.append(value)
    return bytes(result)


def _head(kind: int, length: int) -> bytes:
    if length < 24:
        return bytes([kind << 5 | length])
    for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if length < 1 << (size * 8):
            return bytes([kind << 5 | info]) + length.to_bytes(size, "big")
    raise ValueError("DAG-CBOR integer exceeds 64 bits")


def _dag_cbor(value) -> bytes:
    if type(value) is int and value >= 0:
        return _head(0, value)
    if isinstance(value, bytes):
        return _head(2, len(value)) + value
    if isinstance(value, str):
        encoded = value.encode()
        return _head(3, len(encoded)) + encoded
    if isinstance(value, Link):
        return _head(6, 42) + _dag_cbor(b"\0" + value.cid)
    if isinstance(value, (list, tuple)):
        return _head(4, len(value)) + b"".join(map(_dag_cbor, value))
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        fields = [(_dag_cbor(k), v) for k, v in value.items()]
        fields.sort(key=lambda pair: (len(pair[0]), pair[0]))
        return _head(5, len(fields)) + b"".join(k + _dag_cbor(v) for k, v in fields)
    raise TypeError(f"not a supported DAG-CBOR value: {type(value)}")


def _cid(codec: int, payload: bytes) -> Link:
    # CIDv1 + multicodec + sha2-256 multihash + digest length + digest.
    return Link(bytes((1, codec, 0x12, 32)) + hashlib.sha256(payload).digest())


def _section(stream, cid: Link, payload: bytes) -> None:
    if len(payload) > BLOCK_SIZE:
        raise ValueError("CAR block exceeds the WRUH block size limit")
    stream.write(_uvarint(len(cid.cid) + len(payload)))
    stream.write(cid.cid)
    stream.write(payload)


def _framed(data: bytes) -> bytes:
    return _uvarint(len(data)) + data


def _header(root: Link) -> bytes:
    return _framed(_dag_cbor({"roots": [root], "version": 1}))


def _chunks(payload: bytes):
    for offset in range(0, len(payload), BLOCK_SIZE):
        yield payload[offset:offset + BLOCK_SIZE]


def _json(source: Path):
    return json.loads(source.read_bytes())


def _atomic(output: Path, write) -> None:
    with NamedTemporaryFile("wb", dir=output.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            write(stream)
            stream.close()
            pending.replace(output)
        finally:
            pending.unlink(missing_ok=True)


def _pb_bytes(field: int, data: bytes) -> bytes:
    return _uvarint(field << 3 | 2) + _framed(data)


def _pb_number(field: int, value: int) -> bytes:
    return _uvarint(field << 3) + _uvarint(value)


def _unixfs(blocks: list[Link], length: int) -> tuple[Link, bytes | None]:
    if len(blocks) == 1:
        return blocks[0], None
    # UnixFS File Data: Type=File, filesize, repeated non-packed blocksizes.
    lengths = [BLOCK_SIZE] * len(blocks)
    lengths[-1] = length - (len(blocks) - 1) * BLOCK_SIZE
    file_data = _pb_number(1, 2) + _pb_number(3, length) + b"".join(
        _pb_number(4, n) for n in lengths
    )
    # DAG-PB Node Links preceding Data; unnamed PBLinks are in file order.
    node = b"".join(_pb_bytes(2, _pb_bytes(1, block.cid) + _pb_number(3, n))
                    for block, n in zip(blocks, lengths, strict=True))
    node += _pb_bytes(1, file_data)
    return _cid(DAG_PB, node), node


def _control(attributes: dict, file_link: Link, length: int):
    node = {**attributes, "payload": file_link, "payload_bytes": length}
    root_data = _dag_cbor(node)
    root = _cid(DAG_CBOR, root_data)
    if len(root_data) > BLOCK_SIZE:
        raise ValueError("CAR control block exceeds the block size limit")
    header = _header(root)
    prefix = header + _framed(root.cid + root_data)
    return node, root, header, prefix


def write_archive(payload: bytes, attributes: dict, output: Path, manifest: Path) -> Link:
    """Write an independently readable CAR and its fixed-size control manifest."""
    if not payload:
        raise ValueError("cannot store an empty WRUH document")
    blocks = [_cid(RAW, chunk) for chunk in _chunks(payload)]
    file_link, file_data = _unixfs(blocks, len(payload))
    _, root, _, prefix = _control(attributes, file_link, len(payload))

    def write(stream):
        stream.write(prefix)
        if file_data is not None:
            _section(stream, file_link, file_data)
        for cid, chunk in zip(blocks, _chunks(payload), strict=True):
            _section(stream, cid, chunk)

    _atomic(output, write)
    manifest.write_text(json.dumps({
        **attributes, "payload": file_link.cid.hex(), "payload_bytes": len(payload),
        "archive_bytes": output.stat().st_size,
    }, sort_keys=True) + "\n")
    return root


def write_native_archive(payload: bytes, attributes: dict, output: Path, manifest: Path) -> Link:
    """Write a control block linking to a native DAG-CBOR document, never a byte file."""
    if not payload or attributes.get("payload_codec") not in ("dag-cbor", "ayxg-cbor-v1"):
        raise ValueError("native WRUH payload codec missing")
    payload_cid = _cid(DAG_CBOR, payload)
    _, root, _, prefix = _control(attributes, payload_cid, len(payload))

    def write(stream):
        stream.write(prefix)
        # AYXG's indexed document is one native block. The UnixFS leaf
        # limit does not apply to this block; it is not a chunked byte file.
        stream.write(_uvarint(len(payload_cid.cid) + len(payload)))
        stream.write(payload_cid.cid)
        stream.write(payload)

    _atomic(output, write)
    manifest.write_text(json.dumps({
        **attributes, "payload": payload_cid.cid.hex(), "payload_bytes": len(payload),
        "archive_bytes": output.stat().st_size,
    }, sort_keys=True) + "\n")
    return root


@dataclass(frozen=True)
class Part:
    path: Path
    node: dict
    root: Link
    header: bytes
    prefix: bytes
    size: int


def read_part(path: Path, manifest: Path) -> Part:
    """Recover the archive header and root committed to by its summary."""
    if manifest.stat().st_size > 4096:
        raise ValueError("CAR part manifest exceeds the control size limit")
    attributes = _json(manifest)
    if not isinstance(attributes, dict) or not isinstance(attributes.get("payload"), str):
        raise TypeError("invalid CAR part manifest")
    file_link = Link(bytes.fromhex(attributes.pop("payload")))
    length = attributes.pop("payload_bytes")
    size = attributes.pop("archive_bytes")
    if type(length) is not int or length < 1 or type(size) is not int or size <= length:
        raise ValueError("invalid CAR part length")
    codec = DAG_CBOR if attributes.get("payload_codec") in ("dag-cbor", "ayxg-cbor-v1") else (RAW if length <= BLOCK_SIZE else DAG_PB)
    if len(file_link.cid) != 36 or file_link.cid[:4] != bytes((1, codec, 0x12, 32)):
        raise ValueError("invalid CAR payload CID")
    node, root, header, prefix = _control(attributes, file_link, length)
    if size < len(prefix) + length + 37:
        raise ValueError("invalid CAR part length")
    return Part(path, node, root, header, prefix, size)


def assemble(root_node: dict, parts, output: Path) -> None:
    """Write a new CAR root then bulk-copy each independently built CAR body."""
    root_data = _dag_cbor(root_node)
    root = _cid(DAG_CBOR, root_data)

    def write(destination):
        destination.write(_header(root))
        _section(destination, root, root_data)
        for part in parts:
            with part.path.open("rb") as source:
                if (os.fstat(source.fileno()).st_size != part.size
                        or source.read(len(part.prefix)) != part.prefix):
                    raise ValueError(f"CAR part does not match its manifest: {part.path}")
                # The fixed-size control prefix was just read and verified. Copy
                # it without the standalone header, then bulk-copy the data once.
                destination.write(part.prefix[len(part.header):])
                shutil.copyfileobj(source, destination, length=BLOCK_SIZE)

    _atomic(output, write)
