"""
Reads DataApex Clarity chromatogram files (.prm).

A .prm is Clarity's whole chromatogram, not only its parameters: the sample
and sequence details, the instrument method, every detector's signal, the DAD
spectra when the method acquired them, the processing settings and the audit
trail. It is an MFC archive and is not encrypted; only the numeric data blocks
are compressed, with gzip.

The layout was worked out from Clarity 8.5 and 8.6 files written for Agilent
LCs controlled through the Agilent Instrument Control Framework (ICF), with
and without a DataApex Colibrick A/D converter, and checked against the AIA
(.cdf) export of the same runs: every signal is bit for bit the .cdf's, and
its sampling interval is the .cdf's. See :doc:`/dataapex/prm` for the format.

The archive's tree framing is not decoded. Its values are typed fields,
``<name length><ASCII name><type code><value>``, and they are found by
scanning the file for that pattern, the way the format was worked out. A
string or a compressed block is stepped over once read, so its contents are
never taken for fields.

"""
import datetime as dt
import re
import struct
import warnings
import xml.etree.ElementTree as ET
import zlib
from collections import Counter, namedtuple

import numpy as np

from rainbow.datafile import DataFile


MAGIC = b"\x5a\xa5"

# <1-byte name length><ASCII name><1-byte type code>. The length byte is
# checked against the name before a match is used.
_FIELD_RE = re.compile(
    rb"([\x03-\x40])([A-Za-z_][A-Za-z0-9_@#$]{2,63})([\x01-\x06])")
_CSTRING = b"\xff\xfe\xff"
_GZIP = b"\x1f\x8b\x08"
_INT64_SUFFIX = "@#$Int64$#@"
_OLE_EPOCH = dt.datetime(1899, 12, 30)

# Type codes.
_INT32, _FLOAT64, _STRING, _BYTES, _COMPRESSED, _DATE = 1, 2, 3, 4, 5, 6

Field = namedtuple("Field", "offset key type value")
Field.__doc__ = """One typed field of a Clarity archive.

``type`` is the archive's type code: 1 int32, 2 float64, 3 string, 4 bytes,
5 compressed bytes, 6 date (a naive datetime). Bytes are a memoryview into
the file's contents, so listing the fields copies none of the data blocks.
"""

# What a detector's name says it is. Clarity names a detector "<module>:
# <signal>" (DAD: Signal A, VWD: Signal A) when the instrument control driver
# supplies it, and after the acquisition device otherwise (Colibrick - 1, an
# A/D input, which says nothing about what is wired into it).
_DETECTOR_PREFIXES = {
    "DAD": "UV", "PDA": "UV", "VWD": "UV", "MWD": "UV", "UV": "UV",
    "FLD": "FLD", "RID": "RID", "RI": "RID", "ELSD": "ELSD", "CAD": "CAD",
}

# The ICF method section holding each module's signal table.
_SIGNAL_METHODS = {"DAD": "DadMethod", "PDA": "DadMethod",
                   "VWD": "VwdMethod", "MWD": "MwdMethod"}

_SAMPLE_KEYS = ("SampleID", "Sample", "VialNumber", "InjectionNumber",
                "InjVolume", "Amount", "Dilution", "MethodFileName", "Analyst",
                "Column", "Description", "AStop", "EnAStop", "Date1")

AUDIT_KEYS = ("m_sMsg", "m_sMsgEN", "Date", "Type", "Group", "Severity",
              "Comp", "Usr", "Chann", "Analyst", "Info", "DetectorName",
              "Row", "Vial", "Inj", "SampleID", "Volume", "Unit", "File",
              "Method")

# The audit record type of "Acquisition was started by start of a detector":
# the detector's start signal, which the autosampler gives at injection.
_ACQUISITION_STARTED = 19716


# --------------------------------------------------------------------------
# The archive


def read_bytes(path):
    """The contents of a .prm, having checked that it is a Clarity archive."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] != MAGIC:
        raise Exception(f"{path} is not a Clarity chromatogram.")
    return data


def read_cstring(data, offset):
    """
    Reads an MFC Unicode CString.

    ``FF FE FF``, then the length in characters (one byte; 0xFF means a uint16
    follows, and 0xFFFF a uint32), then that many UTF-16LE characters.

    Returns:
        ``(text, end)``, or ``(None, offset)`` if no string starts there.

    """
    if data[offset:offset + 3] != _CSTRING:
        return None, offset
    try:
        position = offset + 3
        length = data[position]
        position += 1
        if length == 0xFF:
            length = struct.unpack_from("<H", data, position)[0]
            position += 2
            if length == 0xFFFF:
                length = struct.unpack_from("<I", data, position)[0]
                position += 4
    except (IndexError, struct.error):
        return None, offset
    end = position + 2 * length
    if end > len(data):
        return None, offset
    return bytes(data[position:end]).decode("utf-16le", "replace"), end


def _value(data, offset, type_code, key):
    """Decodes the value of a field. Returns ``(value, end)`` or None."""
    try:
        if type_code == _INT32:
            return struct.unpack_from("<i", data, offset)[0], offset + 4
        if type_code == _FLOAT64:
            return struct.unpack_from("<d", data, offset)[0], offset + 8
        if type_code == _STRING:
            text, end = read_cstring(data, offset)
            return None if text is None else (text, end)
        if type_code in (_BYTES, _COMPRESSED):
            length = struct.unpack_from("<I", data, offset)[0]
            start = offset + 4
            if length > len(data) - start:
                return None
            return memoryview(data)[start:start + length], start + length
        if type_code == _DATE:
            if key.endswith(_INT64_SUFFIX):
                # Unix seconds, UTC.
                seconds = struct.unpack_from("<q", data, offset)[0]
                value = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=seconds)
            else:
                # An OLE automation date: days since 1899-12-30, local time.
                days = struct.unpack_from("<d", data, offset)[0]
                value = _OLE_EPOCH + dt.timedelta(days=days)
            return value, offset + 8
    except (struct.error, OverflowError, ValueError):
        pass
    return None


def iter_fields(data):
    """
    Yields every typed field of a Clarity archive, in file order.

    Fields are found by scanning for their pattern rather than by walking the
    archive's tree, whose framing is not decoded. A string, and a block of
    compressed data, is stepped over once read, so neither's contents are
    mistaken for fields; a stray match elsewhere in binary data is possible
    but rare, so look fields up by name.

    Args:
        data (bytes): The file's contents.

    Yields:
        :class:`Field` tuples.

    """
    search = _FIELD_RE.search
    position = 0
    while True:
        match = search(data, position)
        if match is None:
            return
        name = match.group(2)
        if len(name) != match.group(1)[0]:
            position = match.start() + 1
            continue
        key = name.decode("ascii")
        type_code = match.group(3)[0]
        decoded = _value(data, match.end(), type_code, key)
        if decoded is None:
            position = match.start() + 1
            continue
        value, end = decoded
        yield Field(match.start(), key, type_code, value)
        if type_code == _STRING or (
                type_code == _COMPRESSED and value[:3] == _GZIP):
            position = end
        else:
            position = match.end()


def fields(path):
    """
    Every typed field of a .prm (or .seq), for inspecting what a file holds.

    Args:
        path (str): Path of the file.

    Returns:
        list of :class:`Field`.

    """
    return list(iter_fields(read_bytes(path)))


def _first(fields, key, default=None):
    """The value of the first field named ``key``."""
    for field in fields:
        if field.key == key:
            return field.value
    return default


# --------------------------------------------------------------------------
# Detector signals and spectra


def _decompress(blob):
    """A gzip block of little-endian float32 values, as float64, or None."""
    if blob is None or blob[:3] != _GZIP:
        return None
    try:
        raw = zlib.decompress(blob, 31)
    except zlib.error:
        return None
    if len(raw) % 4:
        return None
    return np.frombuffer(raw, "<f4").astype(np.float64)


def _detector_blocks(fields):
    """
    The data block of each detector, in file order.

    A detector's block holds ``RAWData6`` (its signal), ``RAWSize``,
    ``DStep``, ``DSize``, ``MinTicks`` (points per minute), ``PRMData`` (a
    processed copy), ``RangeFactor``, ``Zero`` and lastly ``DetName``.
    """
    blocks = []
    current = None
    for field in fields:
        if field.key == "RAWData6" and field.type == _COMPRESSED:
            current = {"RAWData6": field.value}
            blocks.append(current)
        elif current is not None and field.key not in current and \
                field.key in ("RAWSize", "DStep", "DSize", "MinTicks",
                              "PRMData", "RangeFactor", "DetName"):
            current[field.key] = field.value
            if field.key == "DetName":
                current = None
    return blocks


def _units(fields):
    """
    The unit each named detector records in, from the configuration.

    A detector's configuration states a base unit and the factor from its
    values to that unit (AU and 0.001 for a DAD's mAU, V and 0.001 for an
    A/D input's mV) shortly before its ``Name``. ``BaseUnit`` is the
    detector's own; ``strBaseUnit`` is the acquisition channel's, which the
    ICF driver states as volts even for an absorbance signal, so it is only
    used where nothing else is stated.
    """
    stated, channel = {}, {}
    seen = {}
    for field in fields:
        if field.key in ("BaseUnit", "CoefToBase", "strBaseUnit",
                         "nCoefToBase"):
            seen[field.key] = field.value
        elif field.key == "Name" and field.type == _STRING:
            unit = _scaled_unit(seen.get("BaseUnit"), seen.get("CoefToBase"))
            if unit:
                stated.setdefault(field.value, unit)
            unit = _scaled_unit(seen.get("strBaseUnit"),
                                seen.get("nCoefToBase"))
            if unit:
                channel.setdefault(field.value, unit)
            seen = {}
    return stated, channel


def _scaled_unit(base, coefficient):
    """A base unit and the factor to it, as one unit: ('V', 0.001) is mV."""
    if not isinstance(base, str) or not base:
        return None
    prefixes = {1.0: "", 1e-3: "m", 1e-6: "µ", 1e-9: "n"}
    for factor, prefix in prefixes.items():
        if isinstance(coefficient, float) and \
                abs(coefficient - factor) <= 1e-9 * factor:
            return prefix + base
    return None


def _classify(name):
    """The rainbow detector a Clarity detector name stands for, or None."""
    if ":" not in name:
        return None
    module = name.split(":", 1)[0].strip().upper()
    return _DETECTOR_PREFIXES.get(module)


def _signal_settings(name, method):
    """
    The optical settings the ICF method gives the signal ``name``.

    "DAD: Signal A" is the DAD method's signal ``SigA``. Returns a dict of
    any of ``wavelength``, ``bandwidth``, ``reference_wavelength`` and
    ``reference_bandwidth`` (nm); a reference the method turns off is None.
    """
    if method is None or ":" not in name:
        return {}
    module, signal = (part.strip() for part in name.split(":", 1))
    section = _SIGNAL_METHODS.get(module.upper())
    letter = re.fullmatch(r"Signal\s+([A-Z])", signal)
    if section is None or letter is None:
        return {}
    wanted = "Sig" + letter.group(1)
    for element in _iter_named(method, section):
        for entry in _iter_named(element, "Signal"):
            if _text(entry, "ID") != wanted:
                continue
            settings = {}
            for key, tag in (("wavelength", "Wavelength"),
                             ("bandwidth", "Bandwidth")):
                value = _number(_text(entry, tag))
                if value is not None:
                    settings[key] = value
            if _text(entry, "UseReference") == "true":
                for key, tag in (("reference_wavelength",
                                  "ReferenceWavelength"),
                                 ("reference_bandwidth",
                                  "ReferenceBandwidth")):
                    value = _number(_text(entry, tag))
                    if value is not None:
                        settings[key] = value
            elif _text(entry, "UseReference") == "false":
                settings["reference_wavelength"] = None
            return settings
    return {}


def parse_signals(fields, method=None, requested_files=None, used=None):
    """
    Reads each detector's signal into a DataFile.

    A signal is stored as float32 values in the detector's own unit, with no
    time axis: point ``i`` is ``i / MinTicks`` minutes after the start of
    acquisition, ``MinTicks`` being the detector's points per minute.

    A diode-array or variable-wavelength signal is UV, labelled with the
    wavelength the ICF method sets for it. Any other detector, such as a
    Colibrick A/D input, is returned with no detector (rainbow keeps it among
    a DataDirectory's analog traces), because the file does not say what is
    connected to it.

    Args:
        fields (list): The file's :class:`Field` tuples.
        method (Element, optional): The parsed instrument method.
        requested_files (list, optional): Lowercase names to read.
        used (set, optional): Names already taken, which this adds to,
            requested or not, so a file's names do not depend on the request.

    Returns:
        list of DataFile.

    """
    stated_units, channel_units = _units(fields)
    datafiles = []
    used = set() if used is None else used
    for index, block in enumerate(_detector_blocks(fields), 1):
        name = block.get("DetName") or f"Detector {index}"
        name = _unique(name, used)
        if requested_files and name.lower() not in requested_files:
            continue
        values = _decompress(block.get("RAWData6"))
        if values is None:
            values = _decompress(block.get("PRMData"))
        if values is None:
            warnings.warn(f"The signal of {name} could not be decompressed; "
                          f"it is skipped.")
            continue
        per_minute = block.get("MinTicks")
        if not isinstance(per_minute, float) or not per_minute > 0:
            warnings.warn(f"{name} records no sampling rate; it is skipped.")
            continue
        if block.get("DStep", 1) != 1:
            warnings.warn(
                f"{name} records a DStep of {block['DStep']}, which rainbow "
                f"has not seen; its time axis assumes every point is kept.")

        detector = _classify(block.get("DetName") or "")
        metadata = {"signal": block.get("DetName") or name,
                    "sampling_rate": per_minute / 60}
        unit = stated_units.get(block.get("DetName"))
        if unit is None:
            unit = "mAU" if detector == "UV" else \
                channel_units.get(block.get("DetName"))
        if unit:
            metadata["unit"] = unit
        settings = _signal_settings(block.get("DetName") or "", method)
        metadata.update(settings)
        wavelength = settings.get("wavelength")
        if detector == "UV" and wavelength is not None:
            ylabels = np.array([float(wavelength)])
        else:
            ylabels = np.array([""])

        times = np.arange(values.size) / per_minute
        datafiles.append(DataFile(
            name, detector, times, ylabels, values.reshape(-1, 1), metadata))
    return datafiles


def _spectrum_blocks(fields):
    """Each spectral block's ``DataFloat`` and the fields that describe it."""
    blocks = []
    described = {}
    for field in fields:
        if field.key in ("WaveFrom", "WaveTo", "SPoints", "TPoints",
                         "SampleRate", "SpectrumName", "AbsorbanceMultiplier"):
            described[field.key] = field.value
        elif field.key == "DataFloat" and field.type == _COMPRESSED:
            blocks.append(dict(described, DataFloat=field.value))
            described = {}
    return blocks


def parse_spectra(fields, requested_files=None, used=None):
    """
    Reads the DAD spectra, when the method acquired them, into DataFiles.

    The spectra are a float32 matrix of ``TPoints`` spectra (rows, time) by
    ``SPoints`` wavelengths (columns), evenly spaced from ``WaveFrom`` to
    ``WaveTo``. Spectrum ``j`` is ``j / SampleRate`` seconds after the start
    of acquisition, so the spectra line up with the DAD's own signals point
    for point.

    Args:
        fields (list): The file's :class:`Field` tuples.
        requested_files (list, optional): Lowercase names to read.
        used (set, optional): Names already taken, which this adds to.

    Returns:
        list of DataFile.

    """
    used = set() if used is None else used
    datafiles = []
    for block in _spectrum_blocks(fields):
        name = _unique(block.get("SpectrumName") or "Spectrum", used)
        if requested_files and name.lower() not in requested_files:
            continue
        points, spectra = block.get("SPoints"), block.get("TPoints")
        start, stop = block.get("WaveFrom"), block.get("WaveTo")
        rate = block.get("SampleRate")
        values = _decompress(block["DataFloat"])
        if values is None or not isinstance(points, int) or \
                not isinstance(spectra, int) or points < 1 or \
                values.size != points * spectra or \
                not isinstance(rate, float) or not rate > 0 or \
                not isinstance(start, float) or not isinstance(stop, float):
            warnings.warn(f"The spectra {name} do not match their own "
                          f"description; they are skipped.")
            continue
        multiplier = block.get("AbsorbanceMultiplier")
        if isinstance(multiplier, float) and multiplier not in (0.0, 1.0):
            values *= multiplier
        wavelengths = np.linspace(start, stop, points)
        times = np.arange(spectra) / rate / 60
        metadata = {"signal": name, "unit": "mAU", "sampling_rate": rate}
        datafiles.append(DataFile(
            name, "UV", times, wavelengths, values.reshape(spectra, points),
            metadata))
    return datafiles


def _unique(name, used):
    """``name``, or it with a number, so no two DataFiles share a name."""
    candidate, number = name, 2
    while candidate.upper() in used:
        candidate = f"{name} ({number})"
        number += 1
    used.add(candidate.upper())
    return candidate


# --------------------------------------------------------------------------
# The instrument method


def method_xmls(fields):
    """
    The distinct ICF instrument-method documents in a file, most used first.

    An Agilent LC driven through the Instrument Control Framework stores its
    whole method as XML in ``m_sMethodXML``, once for each module's slot of the
    Clarity method and again for each detector. The copies normally agree. A
    file can also carry a stale one: the slot of a PDA method the instrument
    no longer has can hold the XML of the instrument the method was written
    on. The copy the most slots hold is the one the run used.

    Args:
        fields (list): The file's :class:`Field` tuples.

    Returns:
        list of str.

    """
    counts = Counter(field.value for field in fields
                     if field.key == "m_sMethodXML" and field.type == _STRING
                     and field.value.lstrip().startswith("<"))
    order = {}
    for field in fields:
        if field.key == "m_sMethodXML" and field.value in counts:
            order.setdefault(field.value, len(order))
    return sorted(counts, key=lambda text: (-counts[text], order[text]))


def parse_method(text):
    """
    Parses an ICF method document whose elements may hold escaped XML.

    Some elements' text is itself a document, escaped, up to three levels
    deep. Each such text is parsed and put in its element's place as a child.

    Returns:
        The root Element, or None if the document does not parse.

    """
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        return None
    _expand(root, depth=0)
    return root


def _expand(element, depth):
    """Parses escaped XML in ``element``'s descendants, in place."""
    if depth > 8:
        return
    for child in list(element.iter()):
        text = (child.text or "").strip()
        if not text.startswith("<"):
            continue
        try:
            nested = ET.fromstring(text)
        except (ET.ParseError, ValueError):
            continue
        _expand(nested, depth + 1)
        child.text = None
        child.append(nested)


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _iter_named(element, name):
    return (child for child in element.iter() if _local(child.tag) == name)


def _child(element, name):
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _text(element, name):
    """The text of ``element``'s first descendant called ``name``, or None."""
    for child in _iter_named(element, name):
        if child.text is not None:
            return child.text.strip()
    return None


def _number(text):
    """Text as a float, or None."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _quantity(value, unit):
    return None if value is None else {"value": value, "unit": unit}


def method_metadata(root):
    """
    The run settings an ICF instrument method states.

    Returns:
        dict: Any of ``modules`` (each module's ``name``, ``model``,
        ``serial_no``, ``firmware`` and ``manufacturer``), ``flow_rate``,
        ``column_temperature``, ``method_injection_volume`` and
        ``pump_stop_time`` (quantities, ``{"value", "unit"}``), ``solvents``
        (each channel's name) and ``gradient`` (the composition timetable,
        each row ``{"time": minutes, "A": percent, ...}`` in time order, its
        first row the initial composition).

    """
    out = {}
    package = _text(root, "PackageID") or ""
    manufacturer = "Agilent" if package.upper().startswith("AGILENT") \
        else None
    modules = []
    seen = set()
    for config in _iter_named(root, "InstrumentConfiguration"):
        for module in _iter_named(config, "Module"):
            fields = {key: (_child(module, tag).text or "").strip()
                      for key, tag in (("name", "Name"),
                                       ("model", "ModuleType"),
                                       ("serial_no", "SerialNumber"),
                                       ("firmware", "FirmwareRevision"))
                      if _child(module, tag) is not None}
            fields = {key: value for key, value in fields.items() if value}
            identity = (fields.get("name"), fields.get("serial_no"))
            if not fields or identity in seen:
                continue
            seen.add(identity)
            if manufacturer:
                fields["manufacturer"] = manufacturer
            modules.append(fields)
        break
    if modules:
        out["modules"] = modules

    pump = next(_iter_named(root, "PumpMethod"), None)
    if pump is not None:
        flow = _number(_text(pump, "Flow"))
        if flow is not None:
            out["flow_rate"] = _quantity(flow, "mL/min")
        stop = _child(pump, "StopTime")
        if stop is not None and _text(stop, "StopTimeMode") == \
                "StopTime_Set":
            value = _number(_text(stop, "StopTimeValue"))
            if value is not None:
                out["pump_stop_time"] = _quantity(value, "min")
        solvents, initial = {}, {}
        for element in _iter_named(pump, "SolventElement"):
            channel = (_text(element, "Channel") or "").replace("Channel_", "")
            if not channel:
                continue
            used = _text(element, "Used")
            names = [child.text.strip() for child in element
                     if _local(child.tag).endswith("UserName")
                     and child.text and child.text.strip()]
            if names:
                solvents[channel] = names[0]
            percent = _number(_text(element, "Percentage"))
            if percent is not None and used != "false":
                initial[channel] = percent
        if solvents:
            out["solvents"] = solvents
        gradient = [dict(time=0.0, **initial)] if initial else []
        for entry in _iter_named(pump, "TimetableEntry"):
            row = {}
            for child in entry:
                match = re.fullmatch(r"Percent([A-D])", _local(child.tag))
                value = _number(child.text)
                if match and value is not None:
                    row[match.group(1)] = value
            time = _number(_text(entry, "Time"))
            if row and time is not None:
                gradient.append(dict(time=time, **row))
        if gradient:
            # The timetable keeps its rows in the order they were entered,
            # not by time; the pump runs them by time. A stable sort keeps
            # the initial row first.
            out["gradient"] = sorted(gradient, key=lambda row: row["time"])

    sampler = next(_iter_named(root, "SamplerMethod"), None)
    if sampler is not None:
        volume = _number(_text(sampler, "InjectionVolume"))
        # A volume of 0 is a method that leaves it to the sequence.
        if volume:
            out["method_injection_volume"] = _quantity(volume, "uL")

    oven = next(_iter_named(root, "ColumnCompMethod"), None)
    if oven is not None:
        left = _child(oven, "LeftTemperatureControl")
        temperature = _number(_text(left, "Temperature")) \
            if left is not None else None
        if temperature is not None:
            out["column_temperature"] = _quantity(temperature, "°C")
    return out


# --------------------------------------------------------------------------
# The audit trail and the run's metadata


def audit_trail(fields):
    """
    The audit trail: one record per message, with the fields that follow it.

    Each record has the message (``m_sMsg``), its time (``Date``, local),
    the PC (``Comp``), Windows user (``Usr``), instrument (``Chann``) and
    Clarity user (``Analyst``), Clarity's version and licence (``Info``), and
    for a sequence its row, vial, injection, sample and file.

    Args:
        fields (list): The file's :class:`Field` tuples.

    Returns:
        list of dict, keyed by the fields' own names.

    """
    records, current = [], None
    for field in fields:
        if field.key == "m_sMsg":
            current = {"m_sMsg": field.value}
            records.append(current)
        elif current is not None and field.key in AUDIT_KEYS and \
                field.key not in current:
            current[field.key] = field.value
    return records


def _method_name(path, extension=".met"):
    """A method's (or sequence's) name from Clarity's ``path - #version;
    date`` spelling."""
    if not path:
        return None
    # The version and date first: the date's slashes are not the path's.
    name = re.sub(r"\s+-\s+#\d+;.*$", "", path.strip())
    name = re.split(r"[\\/]", name)[-1]
    if name.lower().endswith(extension):
        name = name[:-len(extension)]
    return name or None


def parse_metadata(fields, method=None):
    """
    The run's metadata: sample, sequence, method and instrument.

    Returns:
        dict: ``vendor`` ("DataApex") and any of ``software``,
        ``instrument``, ``operator``, ``date``, ``sample`` (the sample ID),
        ``sample_name``, ``vialpos``, ``injection_number``,
        ``injection_volume``, ``sample_amount``, ``dilution``,
        ``acq_method``, ``method_description``, ``column``, ``sequence``,
        ``run_time``, ``technique`` and what :func:`method_metadata` gives.

        ``date`` is when the run was injected (local time, with no UTC
        offset): the start of acquisition in the audit trail. The time
        Clarity stamps on the chromatogram (``Date1``), which its AIA export
        gives as the injection time, is when the acquisition ended, and is
        used only when the trail has no start. ``injection_volume`` is the sequence's (the volume
        Clarity asked for), in microlitres; the method's own autosampler
        setting, which can differ, is ``method_injection_volume``.

    """
    found = {}
    for field in fields:
        # The first value, skipping empty strings: a file can hold an empty
        # copy of a field (Clarity 8.5's first MethodFileName) before the
        # one that is filled in.
        empty = isinstance(field.value, str) and not field.value.strip()
        if field.key in _SAMPLE_KEYS and field.key not in found and \
                not empty:
            found[field.key] = field.value

    metadata = {"vendor": "DataApex"}
    records = audit_trail(fields)
    acquired = next((record for record in records
                     if record["m_sMsg"].startswith("Acquired")), None)
    info = next((record.get("Info") for record in records
                 if record.get("Info")), "")
    version = re.search(r"Clarity\s+[\d.]+", info or "")
    if version:
        metadata["software"] = version.group(0)
    instrument = (acquired or {}).get("Chann") or next(
        (record["Chann"] for record in records if record.get("Chann")), None)
    if instrument:
        metadata["instrument"] = instrument
    operator = (acquired or {}).get("Analyst") or found.get("Analyst")
    if operator:
        metadata["operator"] = operator

    # When the run was injected: the start of acquisition, which the audit
    # trail records. Date1 is stamped when the acquisition ends, a whole run
    # later, so it stands in only for a file whose trail lacks the start.
    started = next((record.get("Date") for record in records
                    if record.get("Type") == _ACQUISITION_STARTED
                    and isinstance(record.get("Date"), dt.datetime)), None)
    date = started or found.get("Date1")
    if isinstance(date, dt.datetime):
        metadata["date"] = date.replace(microsecond=0).isoformat()

    for key, source in (("sample", "SampleID"), ("sample_name", "Sample"),
                        ("column", "Column"),
                        ("method_description", "Description")):
        value = found.get(source)
        if isinstance(value, str) and value.strip():
            metadata[key] = value.strip()
    if isinstance(found.get("VialNumber"), int):
        metadata["vialpos"] = str(found["VialNumber"])
    if isinstance(found.get("InjectionNumber"), int):
        metadata["injection_number"] = found["InjectionNumber"]
    volume = found.get("InjVolume")
    if isinstance(volume, float) and volume > 0:
        # Stored in millilitres.
        metadata["injection_volume"] = {"value": round(volume * 1000, 6),
                                        "unit": "uL"}
    if isinstance(found.get("Amount"), float):
        metadata["sample_amount"] = found["Amount"]
    if isinstance(found.get("Dilution"), float):
        metadata["dilution"] = found["Dilution"]
    name = _method_name(found.get("MethodFileName"))
    if name:
        metadata["acq_method"] = name
    sequence = re.search(r"\(Sequence ([^)]*)\)",
                         (acquired or {}).get("m_sMsg", ""))
    if sequence:
        metadata["sequence"] = _method_name(sequence.group(1).strip(),
                                            ".seq")

    if method is not None:
        settings = method_metadata(method)
        metadata.update(settings)
        if any(True for _ in _iter_named(method, "PumpMethod")):
            metadata["technique"] = "LC"
    if found.get("EnAStop") == 1 and isinstance(found.get("AStop"), float):
        metadata["run_time"] = _quantity(found["AStop"], "min")
    elif "pump_stop_time" in metadata:
        metadata["run_time"] = dict(metadata["pump_stop_time"])
    return metadata


# --------------------------------------------------------------------------
# Entry points


def _method_root(fields):
    for text in method_xmls(fields):
        root = parse_method(text)
        if root is not None:
            return root
    return None


def read(path, requested_files=None):
    """
    Reads a Clarity .prm.

    Args:
        path (str): Path of the .prm.
        requested_files (list, optional): Lowercase DataFile names to read
            (``'dad: signal a'``, ``'dad: spectrum'``).

    Returns:
        ``(datafiles, metadata)``.

    """
    all_fields = list(iter_fields(read_bytes(path)))
    method = _method_root(all_fields)
    used = set()
    signals = parse_signals(all_fields, method, requested_files, used)
    spectra = parse_spectra(all_fields, requested_files, used)
    return signals + spectra, parse_metadata(all_fields, method)


def read_metadata(path):
    """
    Reads a .prm's metadata and the names of its DataFiles, without
    decompressing any data.

    Returns:
        dict: ``{'datafiles': [names], 'metadata': {...}}``.

    """
    all_fields = list(iter_fields(read_bytes(path)))
    used = set()
    names = [_unique(block.get("DetName") or f"Detector {index}", used)
             for index, block in enumerate(_detector_blocks(all_fields), 1)]
    names += [_unique(block.get("SpectrumName") or "Spectrum", used)
              for block in _spectrum_blocks(all_fields)]
    return {"datafiles": names,
            "metadata": parse_metadata(all_fields, _method_root(all_fields))}
