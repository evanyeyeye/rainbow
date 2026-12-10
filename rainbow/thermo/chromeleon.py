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
version), each injection (name, type, status, position, injection time,
instrument method), each instrument method as Chromeleon's timed steps (the
script its method editor shows) and each injection's audit trail.

Not read: chromatogram channel data. The one backup this reader was worked
out from holds a single shutdown blank, whose raw data is its audit trail
alone, so the layout of a channel's signal in a backup has not been seen. A
backup whose items list raw data other than audit trails says so in a
warning. Export the channels as AIA (.cdf) and the MS data as Thermo .raw
to read the signals.

"""
import datetime as dt
import lzma
import os
import struct
import warnings
import xml.etree.ElementTree as ET
import zipfile
import zlib


_HEADER = "header.xml"

# Chromeleon's compressed blocks: a four-letter magic, then a small header,
# then the LZMA2 dictionary-size byte and a raw LZMA2 stream. The offset of
# that byte from the magic, by magic.
_DICTIONARY_BYTE = {b"DIAC": 16, b"CpXm": 8, b"CpAu": 20}
_GZIP = b"\x1f\x8b\x08"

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
        time = _text(_first(details, 7, 1))
        if time:
            record["inject_time"] = time
    method = _text(_first(body, 40, 2, 5))
    if method:
        record["instrument_method"] = method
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
        'instrument_method', 'audit_trail'}`` and each instrument method
        ``{'name', 'instrument', 'steps', 'devices'}``. A key the backup
        does not state is left out.

    """
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if not is_cmbx(path):
        raise Exception(f"{path} is not a Chromeleon backup.")
    with zipfile.ZipFile(path) as archive:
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

        sequences = []
        undecoded = []
        for element in header.iter("ChromeleonElement"):
            item_type = element.get("ItemType") or ""
            if item_type.endswith(".Data.Sequence"):
                sequences.append(_read_sequence(archive, names, element,
                                                undecoded))
        backup["sequences"] = sequences
    if undecoded:
        warnings.warn(
            f"{os.path.basename(path)} holds raw data rainbow cannot decode "
            f"({', '.join(sorted(set(undecoded)))}); only the sequence, "
            f"injections, methods and audit trails are read.")
    return backup


def _read_sequence(archive, names, element, undecoded):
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
        for data in child.findall("ChromeleonElement"):
            raw_name = data.get("RawDataFilename")
            if not raw_name:
                continue
            if (data.get("ItemType") or "").endswith(".Data.AuditTrail"):
                if raw_name in names:
                    injection["audit_trail"] = audit_trail(
                        archive.read(raw_name))
            else:
                undecoded.append(data.get("ItemType") or raw_name)
        injections.append(injection)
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
    the vendor and software beside it. It holds no DataFiles rainbow reads.

    Returns:
        dict: ``{'datafiles': [], 'metadata': {...}}``.

    """
    backup = read(path)
    metadata = {"vendor": "Thermo Fisher Scientific", "format": "cmbx"}
    if backup.get("chromeleon_version"):
        metadata["software"] = f"Chromeleon {backup['chromeleon_version']}"
    metadata.update(backup)
    return {"datafiles": [], "metadata": metadata}
