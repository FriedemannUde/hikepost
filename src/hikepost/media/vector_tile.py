"""Minimal Mapbox Vector Tile 2.1 decoder for the layers a route map draws."""

import struct
from collections.abc import Iterator
from dataclasses import dataclass

POINT, LINESTRING, POLYGON = 1, 2, 3
_MOVE_TO, _LINE_TO, _CLOSE_PATH = 1, 2, 7
_VARINT, _FIXED64, _LENGTH, _FIXED32 = 0, 1, 2, 5

Value = str | float | int | bool
Coordinate = tuple[float, float]


class VectorTileError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Feature:
    """A feature in tile units (0–1 across the tile) or, once projected, in pixels.

    Each point is its own part. For polygons, `holes` marks the inner rings.
    """

    geometry_type: int
    properties: dict[str, Value]
    parts: tuple[tuple[Coordinate, ...], ...]
    holes: tuple[bool, ...]


def decode_layers(data: bytes, wanted: frozenset[str]) -> dict[str, list[Feature]]:
    layers: dict[str, list[Feature]] = {}
    for field, wire, value in _fields(memoryview(data)):
        if field == 3 and wire == _LENGTH:
            assert isinstance(value, memoryview)
            layer = _layer(value, wanted)
            if layer is not None:
                layers.setdefault(layer[0], []).extend(layer[1])
    return layers


def _layer(data: memoryview, wanted: frozenset[str]) -> tuple[str, list[Feature]] | None:
    name: str | None = None
    extent = 4096
    keys: list[str] = []
    values: list[Value] = []
    raw_features: list[memoryview] = []
    for field, wire, value in _fields(data):
        if field == 1 and wire == _LENGTH:
            name = _text(value)
        elif field == 2 and wire == _LENGTH:
            assert isinstance(value, memoryview)
            raw_features.append(value)
        elif field == 3 and wire == _LENGTH:
            keys.append(_text(value))
        elif field == 4 and wire == _LENGTH:
            assert isinstance(value, memoryview)
            values.append(_value(value))
        elif field == 5 and wire == _VARINT:
            assert isinstance(value, int)
            extent = value
    if name is None or name not in wanted:
        return None
    if extent <= 0:
        raise VectorTileError("Vector tile layer has an invalid extent")
    return name, [_feature(raw, keys, values, extent) for raw in raw_features]


def _feature(data: memoryview, keys: list[str], values: list[Value], extent: int) -> Feature:
    geometry_type = 0
    tags: list[int] = []
    commands: list[int] = []
    for field, wire, value in _fields(data):
        if field == 2 and wire == _LENGTH:
            assert isinstance(value, memoryview)
            tags.extend(_packed(value))
        elif field == 3 and wire == _VARINT:
            assert isinstance(value, int)
            geometry_type = value
        elif field == 4 and wire == _LENGTH:
            assert isinstance(value, memoryview)
            commands.extend(_packed(value))
    if len(tags) % 2:
        raise VectorTileError("Vector tile feature has unpaired tags")
    properties: dict[str, Value] = {}
    for key_index, value_index in zip(tags[::2], tags[1::2], strict=True):
        if key_index >= len(keys) or value_index >= len(values):
            raise VectorTileError("Vector tile feature references a missing tag")
        properties[keys[key_index]] = values[value_index]
    parts = _geometry(geometry_type, commands, extent)
    holes = tuple(_signed_area(part) < 0 for part in parts) if geometry_type == POLYGON else ()
    return Feature(geometry_type, properties, parts, holes)


def _geometry(
    geometry_type: int, commands: list[int], extent: int
) -> tuple[tuple[Coordinate, ...], ...]:
    parts: list[tuple[Coordinate, ...]] = []
    current: list[Coordinate] = []
    x = y = 0
    index = 0
    while index < len(commands):
        command, count = commands[index] & 7, commands[index] >> 3
        index += 1
        if command in (_MOVE_TO, _LINE_TO):
            if index + 2 * count > len(commands):
                raise VectorTileError("Vector tile geometry is truncated")
            if command == _MOVE_TO and current:
                parts.append(tuple(current))
                current = []
            for _ in range(count):
                x += _zigzag(commands[index])
                y += _zigzag(commands[index + 1])
                index += 2
                coordinate = (x / extent, y / extent)
                if geometry_type == POINT:
                    parts.append((coordinate,))
                else:
                    current.append(coordinate)
        elif command == _CLOSE_PATH:
            if current:
                current.append(current[0])
        else:
            raise VectorTileError("Vector tile geometry has an unknown command")
    if current:
        parts.append(tuple(current))
    if geometry_type == POLYGON:
        return tuple(part for part in parts if len(part) >= 4 and _signed_area(part) != 0)
    return tuple(parts)


def _signed_area(ring: tuple[Coordinate, ...]) -> float:
    # Tile y points down, so exterior rings have a positive surveyor's area.
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:], strict=False))


def _value(data: memoryview) -> Value:
    for field, wire, value in _fields(data):
        if field == 1 and wire == _LENGTH:
            return _text(value)
        if field == 2 and wire == _FIXED32:
            assert isinstance(value, memoryview)
            return float(struct.unpack("<f", value)[0])
        if field == 3 and wire == _FIXED64:
            assert isinstance(value, memoryview)
            return float(struct.unpack("<d", value)[0])
        if field in (4, 5, 6, 7) and wire == _VARINT:
            assert isinstance(value, int)
            if field == 4:
                return value - (1 << 64) if value >= 1 << 63 else value
            if field == 6:
                return _zigzag(value)
            return bool(value) if field == 7 else value
    raise VectorTileError("Vector tile value is empty")


def _text(value: memoryview | int) -> str:
    if not isinstance(value, memoryview):
        raise VectorTileError("Vector tile string has the wrong type")
    return bytes(value).decode("utf-8", errors="replace")


def _fields(data: memoryview) -> Iterator[tuple[int, int, memoryview | int]]:
    position = 0
    while position < len(data):
        key, position = _varint(data, position)
        field, wire = key >> 3, key & 7
        if wire == _VARINT:
            number, position = _varint(data, position)
            yield field, wire, number
            continue
        if wire == _LENGTH:
            size, position = _varint(data, position)
        elif wire == _FIXED64:
            size = 8
        elif wire == _FIXED32:
            size = 4
        else:
            raise VectorTileError("Vector tile has an unsupported field type")
        if position + size > len(data):
            raise VectorTileError("Vector tile is truncated")
        yield field, wire, data[position : position + size]
        position += size


def _packed(data: memoryview) -> list[int]:
    numbers: list[int] = []
    position = 0
    while position < len(data):
        number, position = _varint(data, position)
        numbers.append(number)
    return numbers


def _varint(data: memoryview, position: int) -> tuple[int, int]:
    result = 0
    for shift in range(0, 70, 7):
        if position >= len(data):
            raise VectorTileError("Vector tile is truncated")
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, position
    raise VectorTileError("Vector tile has an oversized number")


def _zigzag(value: int) -> int:
    return (value >> 1) ^ -(value & 1)
