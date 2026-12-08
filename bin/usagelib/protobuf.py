"""A minimal protobuf wire-format reader."""

VARINT = 0
LENGTH_DELIMITED = 2
FIXED_SIZES = {1: 8, 5: 4}  # wire type to byte count


def _require_bytes(data):
    if not isinstance(data, bytes):
        raise TypeError("not a length-delimited value")


def _read_varint(data, offset):
    """Return (value, next offset)."""
    value = shift = 0
    while offset < len(data):
        byte = data[offset]
        value |= (byte & 0x7F) << shift
        offset += 1
        if byte < 0x80:
            return value, offset
        shift += 7
    raise ValueError("truncated varint")


def _read_value(data, offset, wire_type):
    """Return (value, next offset)."""
    if wire_type == VARINT:
        return _read_varint(data, offset)
    if wire_type == LENGTH_DELIMITED:
        size, offset = _read_varint(data, offset)
    elif wire_type in FIXED_SIZES:
        size = FIXED_SIZES[wire_type]
    else:
        raise ValueError(f"unsupported wire type {wire_type}")
    end = offset + size
    if end > len(data):
        raise ValueError("truncated field")
    return data[offset:end], end


def parse(data):
    """Return {field number: [values]}, a varint as an int and anything else as bytes."""
    _require_bytes(data)
    fields = {}
    offset = 0
    while offset < len(data):
        key, offset = _read_varint(data, offset)
        value, offset = _read_value(data, offset, key & 7)
        fields.setdefault(key >> 3, []).append(value)
    return fields


def lookup(message, *path):
    """The first value along a path of field numbers, or None if a field is absent."""
    value = message
    for number in path:
        if value is None:
            return None
        value = parse(value).get(number, [None])[0]
    return value


def unpack_varints(data):
    """The values of a packed repeated varint field."""
    _require_bytes(data)
    values = []
    offset = 0
    while offset < len(data):
        value, offset = _read_varint(data, offset)
        values.append(value)
    return values
