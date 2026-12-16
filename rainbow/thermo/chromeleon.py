"""
Reads Thermo Chromeleon 7 backup files (.cmbx).

Chromeleon keeps its data in a database, and a .cmbx is what it writes when
a sequence is backed up or exported: a zip archive holding

- ``header.xml``, which lists the backed-up items (the sequence, its
  injections, instrument methods, processing methods, report templates) with
  each one's Chromeleon URL and type;
- one ``.cmd`` file per sequence, a stream of protocol-buffer records, one
  per item, whose larger parts (instrument methods, report definitions,
  layouts) are LZMA2-compressed XML;
- one ``.raw`` file per injection's raw data, among them its audit trail
  (a chain of LZMA2-compressed blocks of XML messages).

Nothing in it is encrypted, only compressed. The layout was worked out from
a backup Chromeleon 7.3 wrote of a Vanquish sequence with CAD and ISQ EC
detectors. See :doc:`/thermo/cmbx` for the format.

What is read: the sequence (name, instrument, controller, Chromeleon
version), each injection (name, type, status, position, injection time and
volume, instrument and processing method), each instrument method as
Chromeleon's timed steps (the script its method editor shows), each
injection's audit trail and its raw data: every channel (a detector signal
such as ``CAD_1`` or ``UV_VIS_1``, and the instrument's pressure and
temperature traces) and the mass spectra, which a backup keeps as a Thermo
.raw file. :func:`read_injections` reads those as DataDirectories.

Not read: peaks (a backup stores none; Chromeleon integrates when it shows
a chromatogram), processing methods, report templates and layouts, and raw
data of any kind other than the above, which a warning names.

"""
import datetime as dt
import lzma
import os
import re
import struct
import warnings
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np


_HEADER = "header.xml"

# Chromeleon's compressed blocks: a four-letter magic, then a small header,
# then the LZMA2 dictionary-size byte and a raw LZMA2 stream. The offset of
# that byte from the magic, by magic.
_DICTIONARY_BYTE = {b"DIAC": 16, b"CpXm": 8, b"CpAu": 20}
_GZIP = b"\x1f\x8b\x08"

# A channel's raw data: tagged sections, each an eight-byte tag and a uint64
# size that counts the tag and itself.
_SIGNAL_MAGIC = b"SignHdr\x00"
_LZMA_POINTS = b"PtsDDCmp"
_DELTA_POINTS = b"PtsLDiff"

# The raw data items rainbow reads, by the end of their ItemType.
_SIGNAL_ITEM = ".Data.Signal"
_MS_ITEM = ".Data.MSRawItem"
_AUDIT_ITEM = ".Data.AuditTrail"

# The .NET FILETIME epoch, which CreationDate counts 100 ns ticks from.
_FILETIME_EPOCH = dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)


def is_cmbx(path):
    """Whether ``path`` is a zip archive with a Chromeleon header.xml."""
    try:
        with zipfile.ZipFile(path) as archive:
            if _HEADER not in archive.namelist():
                return False
            head = archive.read(_HEADER)[:400]
    except (OSError, zipfile.BadZipFile, KeyError):
        return False
    return b"<ChromeleonHeader" in head


# Protocol buffers ----------------------------------------------------------

def _varint(blob, offset):
    value = shift = 0
    while True:
        if offset >= len(blob):
            raise ValueError("truncated varint")
        byte = blob[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, offset
        if shift > 70:
            raise ValueError("varint too long")


def _fields(blob):
    """The (field number, value) pairs of a protocol-buffer message. A
    length-delimited value is bytes, a varint an int, a fixed one bytes."""
    fields = []
    offset = 0
    while offset < len(blob):
        key, offset = _varint(blob, offset)
        number, wire = key >> 3, key & 7
        if number == 0:
            raise ValueError("field number 0")
        if wire == 0:
            value, offset = _varint(blob, offset)
        elif wire == 1:
            value = bytes(blob[offset:offset + 8])
            offset += 8
        elif wire == 5:
            value = bytes(blob[offset:offset + 4])
            offset += 4
        elif wire == 2:
            length, offset = _varint(blob, offset)
            value = bytes(blob[offset:offset + length])
            offset += length
        else:
            raise ValueError(f"wire type {wire}")
        if offset > len(blob):
            raise ValueError("truncated message")
        fields.append((number, value))
    return fields


def _message(blob):
    """A message's fields as a dict of lists, or None if ``blob`` is not
    one."""
    # A field read as a varint or a fixed-width number is not a message,
    # though the same field number holds one in the records seen so far.
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        return None
    try:
        fields = _fields(blob)
    except ValueError:
        return None
    message = {}
    for number, value in fields:
        message.setdefault(number, []).append(value)
    return message


def _first(message, *path):
    """The first value at a path of field numbers through nested
    messages, or None."""
    value = message
    for number in path:
        if not isinstance(value, dict) or number not in value:
            return None
        value = value[number][0]
        if number != path[-1]:
            value = _message(value)
    return value


def _text(value):
    if not isinstance(value, bytes):
        return None
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if text.isprintable() else None


def _enum(message, number):
    """An enum field: a message whose field 3 names the value."""
    inner = _first(message, number)
    inner = _message(inner) if isinstance(inner, bytes) else None
    return _text(_first(inner, 3)) if inner else None


# Compression ---------------------------------------------------------------

def _lzma2(blob, start):
    """The LZMA2 stream at ``start`` of ``blob``: (data, bytes consumed)."""
    decompressor = lzma.LZMADecompressor(
        lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA2, "dict_size": 1 << 27}])
    data = decompressor.decompress(blob[start:])
    return data, len(blob) - start - len(decompressor.unused_data)


def decompress(blob):
    """
    The content of a compressed Chromeleon block.

    A ``DIAC`` or ``CpXm`` block holds one LZMA2 stream; ``CpAu`` blocks
    (an audit trail) come one after another and are joined; a gzip block is
    gunzipped. Anything else is returned as it is.
    """
    blob = bytes(blob)
    magic = blob[:4]
    if magic in _DICTIONARY_BYTE:
        parts, offset = [], 0
        while blob[offset:offset + 4] == magic:
            start = offset + _DICTIONARY_BYTE[magic] + 1
            data, used = _lzma2(blob, start)
            parts.append(data)
            offset = start + used
            if magic != b"CpAu":
                break
        return b"".join(parts)
    if blob[:3] == _GZIP:
        return zlib.decompressobj(31).decompress(blob)
    return blob


def _xml(blob):
    """A compressed XML block as an ElementTree root, or None."""
    try:
        data = decompress(blob)
        return ET.fromstring(data)
    except (lzma.LZMAError, zlib.error, ET.ParseError, ValueError):
        return None


# Instrument methods --------------------------------------------------------

def _method_time(node):
    """A method node's time in minutes, or None (an initial stage's steps
    run before the run's time starts, which the method writes -Infinity)."""
    element = node.find("Time/InternalValue")
    if element is None:
        return None
    try:
        value = float(element.get("value"))
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def method_steps(root):
    """
    An instrument method's steps, as Chromeleon's script view lists them.

    Args:
        root: The method's XML (``<CmData><Method>...``).

    Returns:
        A list of ``{'stage', 'time', 'kind', 'symbol', 'value'}``: the stage
        (``InstrumentSetup``, ``Run``, ...), the time in minutes (None
        before the run starts), ``'property'`` for a setting or
        ``'command'`` for a command, the device symbol it addresses
        (``Lower_Pump.Analytical_Pump.Flow.Nominal``) and its value as
        Chromeleon writes it (``1.000 [ml/min]``).

    """
    method = root.find("Method") if root.tag != "Method" else root
    if method is None:
        return []
    steps = []
    for stage in method.findall("Children/Item"):
        name = stage.find("StageName")
        stage_name = name.get("value") if name is not None else None
        for timed in stage.findall("Children/Item"):
            time = _method_time(timed)
            for step in timed.findall("Children/Item"):
                kind = step.find("NodeType")
                symbol = step.find("SymbolPath")
                value = step.find("Value")
                if symbol is None:
                    continue
                kind = (kind.get("value") or "") if kind is not None else ""
                steps.append({
                    "stage": stage_name,
                    "time": time,
                    "kind": "command" if kind.startswith("Command")
                    else "property",
                    "symbol": symbol.get("value"),
                    "value": value.get("value") if value is not None
                    else None,
                })
    return steps


def method_devices(root):
    """The devices an instrument method's symbol table lists, as
    ``{'name', 'description'}``: the instrument's modules."""
    method = root.find("Method") if root.tag != "Method" else root
    if method is None:
        return []
    return [{"name": device.get("Name"),
             "description": device.get("Description")}
            for device in method.findall("SymbolTable/Symbols/Device")]


# Audit trails --------------------------------------------------------------

def audit_trail(blob):
    """
    An audit trail's messages.

    Args:
        blob (bytes): The audit trail's raw data file (``CpAu`` blocks).

    Returns:
        A list of ``{'time', 'level', 'category', 'message', 'device'}``,
        in the order Chromeleon logged them. The time is ISO 8601 with the
        instrument's UTC offset.

    """
    try:
        data = decompress(blob)
    except lzma.LZMAError:
        return []
    messages = []
    # Each block is a document of its own: <CmData><Messages>...</CmData>.
    for chunk in data.split(b"<CmData>")[1:]:
        try:
            root = ET.fromstring(b"<CmData>" + chunk)
        except ET.ParseError:
            continue
        for item in root.iter("Item"):
            if item.get("type") != "AuditTrailMessage":
                continue
            entry = {}
            for key, tag in (("time", "Time"), ("level", "Level"),
                             ("category", "Category"),
                             ("message", "Message"), ("device", "Device")):
                element = item.find(tag)
                if element is not None and element.get("value") is not None:
                    entry[key] = element.get("value")
            messages.append(entry)
    return messages


# Channels ------------------------------------------------------------------

def _signed(blob, offset):
    """
    A sign-magnitude varint, as a channel's sections write their integers:
    the first byte holds the sign (bit 6) and six bits of magnitude, each
    further byte seven more, and bit 7 says another byte follows.

    Returns:
        ``(value, offset, negative_zero)``: a negative zero ends a list.

    """
    if offset >= len(blob):
        raise ValueError("truncated channel section")
    byte = blob[offset]
    offset += 1
    negative = bool(byte & 0x40)
    value, shift = byte & 0x3F, 6
    while byte & 0x80:
        if offset >= len(blob):
            raise ValueError("truncated channel section")
        byte = blob[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        shift += 7
    return (-value if negative else value), offset, negative and value == 0


def _sections(blob):
    """The (tag, body) sections of a channel's raw data."""
    offset = 0
    while offset < len(blob):
        if offset + 16 > len(blob):
            raise ValueError("truncated channel section header")
        tag = blob[offset:offset + 8]
        size, = struct.unpack_from("<Q", blob, offset + 8)
        if size < 16 or offset + size > len(blob):
            raise ValueError("channel section runs past the end of the data")
        yield tag, blob[offset + 16:offset + size]
        offset += size


def _lzma_points(body):
    """
    A ``PtsDDCmp`` section: a version and a flag, the uncompressed and the
    compressed size, then the LZMA2 dictionary-size byte and an LZMA2 stream
    of (time in minutes, value) float64 pairs.
    """
    offset = 0
    for _ in range(2):              # version 1, then 0
        _, offset, _ = _signed(body, offset)
    size, offset, _ = _signed(body, offset)
    packed, offset, _ = _signed(body, offset)
    if packed != len(body) - offset:
        raise ValueError("PtsDDCmp sizes disagree with the section")
    data, _ = _lzma2(body, offset + 1)
    if len(data) != size or size % 16:
        raise ValueError("PtsDDCmp data is not whole (time, value) pairs")
    pairs = np.frombuffer(data, dtype="<f8").reshape(-1, 2)
    return pairs[:, 0], pairs[:, 1]


def _delta_points(body):
    """
    A ``PtsLDiff`` section, uniformly sampled integers: the first point's
    time in minutes (float64), then sign-magnitude varints: a version, the
    points per minute, a scale as numerator and denominator, the first
    value, and one difference per further point, ended by a negative zero.
    Each value is the integer times the scale, so nothing is lost.
    """
    if len(body) < 8:
        raise ValueError("truncated PtsLDiff section")
    start, = struct.unpack_from("<d", body, 0)
    offset = 8
    header = []
    for _ in range(5):
        value, offset, _ = _signed(body, offset)
        header.append(value)
    _, rate, numerator, denominator, first = header
    if rate <= 0 or numerator == 0 or denominator == 0:
        raise ValueError("PtsLDiff section has no rate or scale")
    steps = []
    while True:
        value, offset, end = _signed(body, offset)
        if end:
            break
        steps.append(value)
    values = np.cumsum(np.array([first] + steps, dtype=np.int64))
    # Divided by the scale's inverse, which is a whole number for the scales
    # Chromeleon writes (0.01 is 100), so a value is the nearest float64 to
    # its decimal.
    values = values / (denominator / numerator)
    times = start + np.arange(len(values)) / rate
    return times, values


def signal(blob):
    """
    A channel's points, from its raw data file in a backup.

    The file is a ``SignHdr`` section (the channel's name and its
    injection's id) and then sections of points, each a ``PtsDDCmp``
    (LZMA2-compressed float64 times and values, as a detector's signal is
    kept) or a ``PtsLDiff`` (uniformly sampled integers stored as
    differences, as the pump pressures are).

    Args:
        blob (bytes): The channel's raw data file.

    Returns:
        ``(times, values)``: float64 arrays, the times in minutes.

    """
    blob = bytes(blob)
    if not blob.startswith(_SIGNAL_MAGIC):
        raise ValueError("not a Chromeleon channel")
    times, values = [], []
    for tag, body in _sections(blob):
        if tag == _SIGNAL_MAGIC:
            continue
        if tag == _LZMA_POINTS:
            section = _lzma_points(body)
        elif tag == _DELTA_POINTS:
            section = _delta_points(body)
        else:
            raise ValueError(f"unknown channel section {tag!r}")
        times.append(section[0])
        values.append(section[1])
    if not times:
        return np.zeros(0), np.zeros(0)
    return np.concatenate(times), np.concatenate(values)


# Records -------------------------------------------------------------------

def _guid(value):
    """A GUID field (two fixed64) as the usual hyphenated text."""
    message = _message(value) if isinstance(value, bytes) else None
    if not message or 1 not in message or 2 not in message:
        return None
    raw = message[1][0] + message[2][0]
    if len(raw) != 16:
        return None
    import uuid
    return str(uuid.UUID(bytes_le=raw))


def _records(blob):
    """
    The item records of a .cmd stream.

    The stream holds one header record (field 18) per item, saying its type
    and its own and its parent's ids, then one body record (field 19) per
    item, in the same order.
    """
    top = _fields(blob)
    headers = [_message(value) for number, value in top if number == 18]
    bodies = [_message(value) for number, value in top if number == 19]
    records = []
    for header, body in zip(headers, bodies):
        if header is None or body is None:
            continue
        records.append({
            "type": _enum(header, 3),
            "id": _guid(_first(header, 5)),
            "parent": _guid(_first(header, 6)),
            "body": body,
        })
    return records


def _version(body):
    return _text(_first(body, 27, 1))


def _sequence(body):
    record = {"name": _text(_first(body, 28))}
    details = _first(body, 21)
    details = _message(details) if isinstance(details, bytes) else None
    if details:
        for key, number in (("instrument", 2), ("controller", 3),
                            ("channel", 4)):
            value = _text(_first(details, number))
            if value:
                record[key] = value
    version = _version(body)
    if version:
        record["chromeleon_version"] = version
    return record


def _double(value):
    if isinstance(value, bytes) and len(value) == 8:
        return struct.unpack("<d", value)[0]
    return None


# An injection's methods (field 40), by their kind (field 40.1).
_INJECTION_METHODS = {0: "processing_method", 1: "instrument_method"}


def _injection(body):
    record = {"name": _text(_first(body, 28))}
    details = _first(body, 19)
    details = _message(details) if isinstance(details, bytes) else None
    if details:
        for key, number in (("type", 3), ("status", 4)):
            value = _enum(details, number)
            if value:
                record[key] = value
        position = _text(_first(details, 5))
        if position:
            record["position"] = position
        volume = _double(_first(details, 6))
        if volume is not None:
            record["injection_volume"] = volume
        time = _text(_first(details, 7, 1))
        if time:
            record["inject_time"] = time
    for method in body.get(40, []):
        method = _message(method)
        if not method:
            continue
        kind = _first(method, 1)
        name = _text(_first(method, 2, 5))
        key = _INJECTION_METHODS.get(kind or 0)
        if key and name and key not in record:
            record[key] = name
    return record


def _channel(body):
    """A Signal record: the channel's axes, units and device."""
    record = {"name": _text(_first(body, 28))}
    details = _first(body, 5, 3)
    details = _message(details) if isinstance(details, bytes) else None
    if details:
        count = _first(details, 4)
        if isinstance(count, int):
            record["points"] = count
        x_axis = _message(_first(details, 5) or b"") or {}
        end = _double(_first(x_axis, 2))
        if end is not None:
            record["end_time"] = end
        y_axis = _message(_first(details, 6) or b"") or {}
        for key, number in (("minimum", 1), ("maximum", 2)):
            value = _double(_first(y_axis, number))
            if value is not None:
                record[key] = value
        for key, number in (("unit", 3), ("quantity", 4)):
            value = _text(_first(y_axis, number))
            if value:
                record[key] = value
        for key, number in (("device", 11), ("driver", 12)):
            value = _text(_first(details, number))
            if value:
                record[key] = value
    raw_id = _text(_first(body, 5, 6))
    if raw_id:
        record["raw_data_id"] = raw_id
    return record


def _instrument_method(body):
    record = {"name": _text(_first(body, 28))}
    details = _first(body, 11)
    details = _message(details) if isinstance(details, bytes) else None
    root = None
    if details:
        instrument = _text(_first(details, 1))
        if instrument:
            record["instrument"] = instrument
        root = _xml(_first(details, 3) or b"")
    version = _version(body)
    if version:
        record["chromeleon_version"] = version
    record["steps"] = method_steps(root) if root is not None else []
    record["devices"] = method_devices(root) if root is not None else []
    return record


def _creation_date(text):
    try:
        ticks = int(text)
    except (TypeError, ValueError):
        return None
    return (_FILETIME_EPOCH + dt.timedelta(microseconds=ticks // 10)
            ).isoformat()


def read(path):
    """
    Reads a Chromeleon backup (.cmbx).

    Args:
        path (str): Path of the .cmbx file.

    Returns:
        dict: ``{'chromeleon_version', 'created', 'sequences'}``, each
        sequence ``{'name', 'url', 'instrument', 'controller', 'channel',
        'injections', 'instrument_methods'}``, each injection ``{'name',
        'url', 'type', 'status', 'position', 'inject_time',
        'injection_volume', 'instrument_method', 'processing_method',
        'channels', 'ms', 'audit_trail'}`` and each instrument method
        ``{'name', 'instrument', 'steps', 'devices'}``. An injection's
        ``channels`` describe its channels (name, unit, quantity, device,
        points, range) without their points, which :func:`read_injections`
        reads; ``ms`` names its mass spectra. A key the backup does not state
        is left out.

    """
    with _open(path) as archive:
        backup, _ = _read_backup(path, archive)
    return backup


def _open(path):
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if not is_cmbx(path):
        raise Exception(f"{path} is not a Chromeleon backup.")
    return zipfile.ZipFile(path)


def _read_backup(path, archive):
    """The backup as :func:`read` returns it, and the raw data of each
    injection: a list, in sequence order, of (sequence, injection, items),
    each item ``{'kind', 'name', 'member', 'channel'}``."""
    header = ET.fromstring(archive.read(_HEADER))
    names = set(archive.namelist())
    backup = {}
    for key, attribute in (("chromeleon_version", "GeneratorVersion"),
                           ("description", "Description")):
        if header.get(attribute):
            backup[key] = header.get(attribute)
    created = _creation_date(header.get("CreationDate"))
    if created:
        backup["created"] = created

    sequences, raw, undecoded = [], [], []
    for element in header.iter("ChromeleonElement"):
        item_type = element.get("ItemType") or ""
        if item_type.endswith(".Data.Sequence"):
            sequences.append(_read_sequence(archive, names, element, raw,
                                            undecoded))
    backup["sequences"] = sequences
    if undecoded:
        warnings.warn(
            f"{os.path.basename(path)} holds raw data rainbow cannot decode "
            f"({', '.join(sorted(set(undecoded)))}); it is left out.")
    return backup, raw


def _read_sequence(archive, names, element, raw, undecoded):
    sequence = {"name": element.get("Name")}
    if element.get("Url"):
        sequence["url"] = element.get("Url")
    filename = element.get("Filename")
    records = []
    if filename in names:
        try:
            records = _records(archive.read(filename))
        except ValueError:
            records = []
    by_type = {}
    for record in records:
        by_type.setdefault(record["type"], []).append(record)
    for record in by_type.get("Sequence", [])[:1]:
        sequence.update({k: v for k, v in _sequence(record["body"]).items()
                         if v and k != "name"})

    injections_by_name = {}
    for record in by_type.get("Injection", []):
        injection = _injection(record["body"])
        injections_by_name.setdefault(injection["name"], []).append(injection)
    # A channel's record names its raw data file as header.xml does.
    channels = {}
    for record in by_type.get("Signal", []):
        channel = _channel(record["body"])
        if channel.get("raw_data_id"):
            channels[channel["raw_data_id"]] = channel

    # The header lists the injections in sequence order, with their URLs
    # and raw data files; the records add what each one is.
    injections = []
    for child in element.findall("ChromeleonElement"):
        item_type = child.get("ItemType") or ""
        if not item_type.endswith(".Data.Injection"):
            continue
        found = injections_by_name.get(child.get("Name")) or [{}]
        injection = dict(found.pop(0)) if found else {}
        injection["name"] = child.get("Name")
        if child.get("Url"):
            injection["url"] = child.get("Url")
        if child.get("InjectionType") and "type" not in injection:
            injection["type"] = child.get("InjectionType")
        items = []
        for data in child.findall("ChromeleonElement"):
            raw_name = data.get("RawDataFilename")
            if not raw_name:
                continue
            data_type = data.get("ItemType") or ""
            if raw_name not in names:
                undecoded.append(f"{data_type or raw_name} (missing)")
            elif data_type.endswith(_AUDIT_ITEM):
                injection["audit_trail"] = audit_trail(archive.read(raw_name))
            elif data_type.endswith(_SIGNAL_ITEM):
                channel = dict(channels.get(data.get("RawDataFileId"), {}))
                channel.pop("raw_data_id", None)
                channel["name"] = data.get("Name") or channel.get("name")
                items.append({"kind": "signal", "name": channel["name"],
                              "member": raw_name, "channel": channel})
            elif data_type.endswith(_MS_ITEM):
                items.append({"kind": "ms", "name": data.get("Name"),
                              "member": raw_name, "channel": {}})
            else:
                undecoded.append(data_type or raw_name)
        channel_list = [item["channel"] for item in items
                        if item["kind"] == "signal"]
        if channel_list:
            injection["channels"] = channel_list
        ms = [item["name"] for item in items if item["kind"] == "ms"]
        if ms:
            injection["ms"] = ms
        injections.append(injection)
        raw.append((sequence, injection, items))
    sequence["injections"] = injections

    sequence["instrument_methods"] = [
        _instrument_method(record["body"])
        for record in by_type.get("InstrumentMethod", [])]
    return sequence


def read_metadata(path):
    """
    The backup's contents in rainbow's metadata shape.

    A backup can hold several sequences of many injections, so it is not
    one run: its metadata is the backup as :func:`read` returns it, with
    the vendor and software beside it, and its datafiles the channels and
    mass spectra of its injections, by name, once each.

    Returns:
        dict: ``{'datafiles': [...], 'metadata': {...}}``.

    """
    backup = read(path)
    metadata = {"vendor": "Thermo Fisher Scientific", "format": "cmbx"}
    if backup.get("chromeleon_version"):
        metadata["software"] = f"Chromeleon {backup['chromeleon_version']}"
    metadata.update(backup)
    datafiles = []
    for sequence in backup["sequences"]:
        for injection in sequence["injections"]:
            for name in [c["name"] for c in injection.get("channels", [])] + \
                    injection.get("ms", []):
                if name not in datafiles:
                    datafiles.append(name)
    return {"datafiles": datafiles, "metadata": metadata}


# Injections as runs --------------------------------------------------------

def _iso_time(text):
    """Chromeleon's injection time (seven fraction digits) as ISO 8601."""
    if not text:
        return None
    match = re.match(r"(.*T\d\d:\d\d:\d\d)(?:\.(\d+))?(.*)$", text)
    if not match:
        return text
    base, fraction, zone = match.groups()
    try:
        moment = dt.datetime.fromisoformat(
            base + (f".{fraction[:6]}" if fraction else "") + zone)
    except ValueError:
        return text
    return moment.isoformat()


def _run_metadata(backup, sequence, injection):
    """An injection's metadata as a run's, in rainbow's usual keys."""
    metadata = {"vendor": "Thermo Fisher Scientific", "format": "cmbx"}
    if backup.get("chromeleon_version"):
        metadata["software"] = f"Chromeleon {backup['chromeleon_version']}"
    metadata["sample_name"] = injection["name"]
    date = _iso_time(injection.get("inject_time"))
    if date:
        metadata["date"] = date
    if injection.get("injection_volume") is not None:
        metadata["injection_volume"] = {
            "value": injection["injection_volume"], "unit": "uL"}
    for key, source in (("acq_method", "instrument_method"),
                        ("processing_method", "processing_method"),
                        ("injection_type", "type"), ("status", "status"),
                        ("vial", "position"), ("url", "url")):
        if injection.get(source):
            metadata[key] = injection[source]
    for key, source in (("sequence", "name"), ("instrument", "instrument"),
                        ("controller", "controller")):
        if sequence.get(source):
            metadata[key] = sequence[source]
    ends = [c["end_time"] for c in injection.get("channels", [])
            if c.get("end_time") is not None]
    if ends:
        metadata["run_time"] = {"value": max(ends), "unit": "min"}
    if injection.get("audit_trail"):
        metadata["audit_trail"] = injection["audit_trail"]
    return metadata


def _channel_datafile(name, channel, times, values):
    """A channel as a DataFile: a detector's signal when its name says which
    detector (``CAD_1``, ``UV_VIS_1``), else an analog trace. Built by the
    rules an AIA export of the channel is read with."""
    from rainbow import aia
    metadata = {}
    for key in ("unit", "quantity", "device"):
        if channel.get(key):
            metadata[key] = channel[key]
    if len(times) > 2:
        steps = np.diff(times)
        if steps.min() > 0 and steps.max() - steps.min() < 1e-6 * steps.min():
            metadata["sampling_rate"] = round(
                1 / (float(np.median(steps)) * 60), 9)
    return aia.channel_datafile(name, times, values, metadata)


def _ms_labels(ms_items):
    """A distinct label for each MS item of an injection, by ``id``: its
    name, or "MS" where it has none, numbered where two would be the same."""
    labels, seen = {}, {}
    for item in ms_items:
        base = item["name"] or "MS"
        seen[base] = seen.get(base, 0) + 1
        labels[id(item)] = base if seen[base] == 1 else f"{base} ({seen[base]})"
    return labels


def _is_telemetry(name):
    from rainbow import aia
    return aia.detector_of(name) is None


def read_injections(path, display_precision=0, requested_files=None,
                    bin_width=1.0, telemetry=False, labels_only=False):
    """
    Reads the injections of a Chromeleon backup as runs.

    Each injection with raw data is a DataDirectory: one DataFile per
    detector channel (``CAD_1``, ``UV_VIS_1``; the detector read from the
    name, as for an AIA export) and the mass spectra, which the backup keeps
    as a Thermo .raw file, read as :func:`rainbow.thermo.finnigan.read`
    reads one. The instrument's other channels (pump pressures,
    temperatures, a CAD's background current) are analog DataFiles, read
    when ``telemetry`` is set or when ``requested_files`` names them.

    Args:
        path (str): Path of the .cmbx file.
        display_precision (int, optional): Decimals for the displayed m/z.
        requested_files (list, optional): Lower-case DataFile names to read.
        bin_width (float or 'recorded', optional): m/z bin width for the
            mass spectra.
        telemetry (bool, optional): Also read the instrument's traces.
        labels_only (bool, optional): Read the m/z labels without the data.

    Returns:
        list: ``(name, datafiles, metadata)`` per injection with raw data,
        in sequence order.

    """
    return _read_runs(path, display_precision, requested_files, bin_width,
                      telemetry, labels_only)[1]


def read_run(path, display_precision=0, requested_files=None,
             bin_width=1.0, telemetry=False, labels_only=False):
    """
    Reads a backup of one injection, as :func:`read_injections` reads each
    of several.

    A backup of no injection, or of several, raises before any of its raw
    data is decoded.

    Returns:
        ``(name, datafiles, metadata)`` of the one injection.

    """
    return _read_runs(path, display_precision, requested_files, bin_width,
                      telemetry, labels_only, single=True)[1][0]


def _read_runs(path, display_precision=0, requested_files=None,
               bin_width=1.0, telemetry=False, labels_only=False,
               single=False):
    """The backup as :func:`read` returns it, and its injections as
    :func:`read_injections` does. With ``single``, a backup that is not of
    exactly one injection raises, before its raw data is decoded."""
    from rainbow.thermo import finnigan
    runs = []
    with _open(path) as archive:
        backup, raw = _read_backup(path, archive)
        raw = [entry for entry in raw if entry[2]]
        if single and len(raw) != 1:
            name = os.path.basename(path)
            if not raw:
                raise Exception(
                    f"{name} is a Chromeleon backup with no injection data; "
                    f"rb.read_metadata() reads its sequence, injections, "
                    f"instrument methods and audit trails.")
            raise Exception(
                f"{name} is a Chromeleon backup of {len(raw)} injections, "
                f"a sequence rather than one run: rb.read_sequence() reads "
                f"them all.")
        for sequence, injection, items in raw:
            datafiles = []
            metadata = _run_metadata(backup, sequence, injection)
            ms_labels = _ms_labels(
                [item for item in items if item["kind"] == "ms"])
            # Two MS items in one injection would both name their DataFiles
            # "MS"; each is then prefixed with its item's name.
            prefixed = len(ms_labels) > 1
            instruments = []
            unmatched = False
            for item in items:
                name = item["name"]
                if item["kind"] == "ms":
                    label = ms_labels[id(item)]
                    data = archive.read(item["member"])
                    where = f"{os.path.basename(path)}:{injection['name']}/" \
                            f"{label}"
                    # Every MS DataFile's name starts with "ms" (or, prefixed,
                    # with its item's label); the scans are decoded only when
                    # requested_files names one of them. The instrument is
                    # read either way, so the run's metadata does not depend
                    # on which channels were asked for.
                    if prefixed:
                        wanted = not requested_files or any(
                            r.startswith(label.lower() + " ")
                            for r in requested_files)
                        unmatched = unmatched or bool(requested_files) and \
                            any(r.startswith("ms") for r in requested_files)
                    else:
                        wanted = not requested_files or any(
                            r.startswith("ms") for r in requested_files)
                    if wanted:
                        ms_files, ms_metadata = finnigan.read_bytes(
                            data, where, display_precision,
                            None if prefixed else requested_files,
                            bin_width, labels_only)
                    else:
                        ms_files, ms_metadata = [], finnigan.instrument_bytes(
                            data, where)
                    if prefixed:
                        for datafile in ms_files:
                            datafile.name = f"{label} {datafile.name}"
                        if requested_files:
                            ms_files = [f for f in ms_files
                                        if f.name.lower() in requested_files]
                    datafiles.extend(ms_files)
                    instrument = {
                        key: ms_metadata[key] for key in (
                            "instrument", "instrument_model",
                            "instrument_serial", "instrument_software",
                            "mz_range") if key in ms_metadata}
                    if prefixed:
                        instrument["item"] = label
                    instruments.append(instrument)
                    continue
                wanted = name.lower() in requested_files \
                    if requested_files else (telemetry
                                             or not _is_telemetry(name))
                if not wanted:
                    continue
                try:
                    times, values = signal(archive.read(item["member"]))
                except (ValueError, lzma.LZMAError) as error:
                    warnings.warn(
                        f"{name} in {os.path.basename(path)} "
                        f"({injection['name']}) cannot be decoded ({error}); "
                        f"it is skipped.")
                    continue
                datafiles.append(_channel_datafile(name, item["channel"],
                                                   times, values))
            if unmatched and not any(f.name.lower().startswith(
                    tuple(label.lower() + " " for label in ms_labels.values()))
                    for f in datafiles):
                names = ", ".join(f"'{label} MS'"
                                  for label in ms_labels.values())
                warnings.warn(
                    f"{injection['name']} in {os.path.basename(path)} has "
                    f"several MS detectors, whose DataFiles are named for "
                    f"each ({names}); name those in requested_files.")
            if instruments:
                # The first (usually only) MS detector; every one of several.
                metadata["ms_instrument"] = instruments[0]
                if prefixed:
                    metadata["ms_instruments"] = instruments
            runs.append((injection["name"], datafiles, metadata))
    return backup, runs
