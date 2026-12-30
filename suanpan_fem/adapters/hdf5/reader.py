"""Read the HDF5 subset written by the suanPan recorder wrapper."""

from __future__ import annotations

import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Hdf5Dataset", "Hdf5Error", "read_numeric_datasets"]

_SIGNATURE = b"\x89HDF\r\n\x1a\n"

_MESSAGE_DATASPACE = 0x0001
_MESSAGE_DATATYPE = 0x0003
_MESSAGE_LAYOUT = 0x0008
_MESSAGE_CONTINUATION = 0x0010
_MESSAGE_SYMBOL_TABLE = 0x0011

_SYMBOL_TABLE_ENTRY_SIZE = 40
_TREE_ENTRY_SIZE = 16


class Hdf5Error(RuntimeError):
    """Raised when an HDF5 file cannot be read with the supported subset."""


@dataclass(frozen=True, slots=True)
class Hdf5Dataset:
    """A contiguous numeric dataset stored at a path inside an HDF5 file."""

    path: str
    shape: tuple[int, ...]
    values: tuple[float, ...]

    @property
    def count(self) -> int:
        """Return the number of stored values."""
        return len(self.values)


def read_numeric_datasets(path: str | Path) -> Mapping[str, Hdf5Dataset]:
    """Return every dataset in *path* keyed by its absolute HDF5 path.

    Only the layout produced by suanPan's recorder wrapper is supported: a version 0
    superblock, symbol-table groups, and contiguous little- or big-endian 64-bit floating point
    datasets. Anything else raises :class:`Hdf5Error` so a result importer never silently reads
    partial data.
    """
    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError as error:
        raise Hdf5Error(f"could not read HDF5 file {source}: {error}") from error
    return _File(data, str(source)).read()


class _File:
    """Parse one HDF5 file with 8-byte addresses."""

    def __init__(self, data: bytes, source: str) -> None:
        self._data = data
        self._source = source
        if len(data) < 96 or data[:8] != _SIGNATURE:
            raise self._error("the file is not an HDF5 file")
        version = data[8]
        if version != 0:
            raise self._error(f"superblock version {version} is not supported; expected 0")
        if data[13] != 8 or data[14] != 8:
            raise self._error("only HDF5 files with 64-bit offsets and lengths are supported")
        self._root = self._entry(56)

    def read(self) -> Mapping[str, Hdf5Dataset]:
        """Walk the root group and return every dataset by path."""
        datasets: dict[str, Hdf5Dataset] = {}
        self._walk(self._root.header, "", datasets)
        return datasets

    # ---------------------------------------------------------------------------------------------
    # primitives

    def _error(self, message: str) -> Hdf5Error:
        return Hdf5Error(f"{self._source}: {message}")

    def _slice(self, offset: int, size: int, what: str) -> bytes:
        if offset < 0 or size < 0 or offset + size > len(self._data):
            raise self._error(f"{what} at offset {offset} is outside the file")
        return self._data[offset : offset + size]

    def _uint16(self, offset: int) -> int:
        return struct.unpack_from("<H", self._slice(offset, 2, "a 16-bit value"))[0]

    def _uint32(self, offset: int) -> int:
        return struct.unpack_from("<I", self._slice(offset, 4, "a 32-bit value"))[0]

    def _uint64(self, offset: int) -> int:
        return struct.unpack_from("<Q", self._slice(offset, 8, "a 64-bit value"))[0]

    def _entry(self, offset: int) -> _Entry:
        raw = self._slice(offset, _SYMBOL_TABLE_ENTRY_SIZE, "a symbol table entry")
        return _Entry(
            name_offset=int.from_bytes(raw[0:8], "little"),
            header=int.from_bytes(raw[8:16], "little"),
        )

    # ---------------------------------------------------------------------------------------------
    # object headers

    def _messages(self, header: int) -> list[tuple[int, int, int]]:
        """Return ``(type, body offset, body size)`` for every message of an object header."""
        if self._slice(header, 1, "an object header")[0] != 1:
            raise self._error(f"object header at {header} does not use the supported version")
        count = self._uint16(header + 2)
        size = self._uint32(header + 8)
        end = header + 16 + size
        position = header + 16
        messages: list[tuple[int, int, int]] = []
        for _ in range(count):
            if position + 8 > end:
                raise self._error(f"object header at {header} is truncated")
            message_type = self._uint16(position)
            message_size = self._uint16(position + 2)
            body = position + 8
            if body + message_size > end:
                raise self._error(f"object header message at {position} is truncated")
            if message_type == _MESSAGE_CONTINUATION:
                raise self._error("object header continuation blocks are not supported")
            messages.append((message_type, body, message_size))
            position = body + message_size
            position += -(position - header) % 8
        return messages

    # ---------------------------------------------------------------------------------------------
    # groups

    def _walk(self, header: int, prefix: str, datasets: dict[str, Hdf5Dataset]) -> None:
        messages = self._messages(header)
        kinds = {message_type for message_type, _, _ in messages}
        if _MESSAGE_SYMBOL_TABLE in kinds:
            for name, child in self._group_entries(messages):
                path = f"{prefix}/{name}"
                self._walk(child, path, datasets)
            return
        if _MESSAGE_LAYOUT in kinds:
            dataset = self._dataset(header, prefix, messages)
            datasets[prefix] = dataset
            return
        raise self._error(f"object at {header} is neither a group nor a dataset")

    def _group_entries(self, messages: list[tuple[int, int, int]]) -> list[tuple[str, int]]:
        symbol = next(
            (message for message in messages if message[0] == _MESSAGE_SYMBOL_TABLE), None
        )
        if symbol is None:
            raise self._error("a group has no symbol table message")
        _, body, size = symbol
        if size < 16:
            raise self._error("a symbol table message is truncated")
        tree = self._uint64(body)
        heap_address = self._uint64(body + 8)
        heap = self._local_heap(heap_address)
        entries: list[tuple[str, int]] = []
        for node in self._tree_nodes(tree):
            count = self._uint16(node + 6)
            if self._slice(node, 4, "a symbol table node") != b"SNOD":
                raise self._error(f"symbol table node at {node} has an invalid signature")
            for index in range(count):
                entry = self._entry(node + 8 + index * _SYMBOL_TABLE_ENTRY_SIZE)
                entries.append((_heap_string(heap, entry.name_offset, self._error), entry.header))
        return entries

    def _tree_nodes(self, address: int) -> list[int]:
        """Return every leaf symbol-table node below a version 1 group B-tree."""
        nodes: list[int] = []

        def visit(node: int) -> None:
            if self._slice(node, 4, "a B-tree node") != b"TREE":
                raise self._error(f"B-tree node at {node} has an invalid signature")
            level = self._slice(node + 5, 1, "a B-tree level")[0]
            used = self._uint16(node + 6)
            base = node + 24
            for index in range(used):
                child = self._uint64(base + index * _TREE_ENTRY_SIZE + 8)
                if level > 0:
                    visit(child)
                else:
                    nodes.append(child)

        visit(address)
        return nodes

    def _local_heap(self, address: int) -> bytes:
        header = self._slice(address, 32, "a local heap header")
        if header[:4] != b"HEAP":
            raise self._error(f"local heap at {address} has an invalid signature")
        size = int.from_bytes(header[8:16], "little")
        data_address = int.from_bytes(header[24:32], "little")
        return self._slice(data_address, size, "a local heap data segment")

    # ---------------------------------------------------------------------------------------------
    # datasets

    def _dataset(self, header: int, path: str, messages: list[tuple[int, int, int]]) -> Hdf5Dataset:
        shape: tuple[int, ...] | None = None
        address: int | None = None
        size: int | None = None
        element_size: int | None = None
        byte_order = "little"
        for message_type, body, message_size in messages:
            if message_type == _MESSAGE_DATASPACE:
                shape = self._dataspace(body, message_size)
            elif message_type == _MESSAGE_DATATYPE:
                element_size, byte_order = self._datatype(body, message_size, path)
            elif message_type == _MESSAGE_LAYOUT:
                address, size = self._layout(body, message_size, path)
        if shape is None or address is None or size is None or element_size is None:
            raise self._error(f"dataset {path!r} is missing a dataspace, datatype, or layout")
        count = 1
        for dimension in shape:
            count *= dimension
        expected = count * element_size
        if size < expected:
            raise self._error(f"dataset {path!r} declares {size} bytes but {expected} are required")
        if count == 0:
            return Hdf5Dataset(path, shape, ())
        prefix = "<" if byte_order == "little" else ">"
        try:
            values = struct.unpack_from(f"{prefix}{count}d", self._data, address)
        except struct.error as error:
            raise self._error(f"dataset {path!r} data is truncated: {error}") from error
        return Hdf5Dataset(path, shape, tuple(values))

    def _dataspace(self, body: int, size: int) -> tuple[int, ...]:
        version = self._slice(body, 1, "a dataspace message")[0]
        rank = self._slice(body + 1, 1, "a dataspace rank")[0]
        if version == 1:
            start = body + 8
        elif version == 2:
            start = body + 4
        else:
            raise self._error(f"dataspace version {version} is not supported")
        if rank > 32:
            raise self._error(f"dataspace rank {rank} is not supported")
        return tuple(self._uint64(start + index * 8) for index in range(rank))

    def _datatype(self, body: int, size: int, path: str) -> tuple[int, str]:
        if size < 12:
            raise self._error(f"dataset {path!r} has a truncated datatype message")
        header = self._slice(body, 8, "a datatype message")
        datatype_class = header[0] & 0x0F
        element_size = int.from_bytes(header[4:8], "little")
        if datatype_class != 1:
            raise self._error(f"dataset {path!r} is not a floating point dataset")
        if element_size != 8:
            raise self._error(f"dataset {path!r} stores {element_size}-byte floats, expected 8")
        byte_order = "big" if header[1] & 0x01 else "little"
        return element_size, byte_order

    def _layout(self, body: int, size: int, path: str) -> tuple[int, int]:
        version = self._slice(body, 1, "a layout message")[0]
        if version != 3:
            raise self._error(f"dataset {path!r} uses layout version {version}, expected 3")
        layout_class = self._slice(body + 1, 1, "a layout class")[0]
        if layout_class != 1:
            raise self._error(f"dataset {path!r} is not stored contiguously")
        return self._uint64(body + 2), self._uint64(body + 10)


def _heap_string(heap: bytes, offset: int, error: Callable[[str], Hdf5Error]) -> str:
    if offset < 0 or offset >= len(heap):
        raise error("a symbol name points outside the local heap")
    end = heap.find(b"\x00", offset)
    if end < 0:
        raise error("a symbol name is not terminated")
    try:
        return heap[offset:end].decode("utf-8")
    except UnicodeDecodeError as decoding:
        raise error(f"a symbol name is not valid UTF-8: {decoding}") from decoding


@dataclass(frozen=True, slots=True)
class _Entry:
    name_offset: int
    header: int
