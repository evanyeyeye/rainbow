"""
Reads Thermo Fisher mass spectrometry files (Finnigan .raw).

A Thermo .raw is one file (not a folder, as a Waters .raw is) that starts with
``01 A1`` and "Finnigan" in UTF-16. Chromeleon writes its MS data in it, both
in its data vault and when a run is exported, and Xcalibur writes the same
format.

The layout was worked out from a file Chromeleon 7.3 wrote for an ISQ EC
single quadrupole (file format version 66), with the reverse-engineered
description of the format by the unfinnigan project as a guide. Every scan
it decodes is checked against the file's own scan index: the summed
intensity is the index's total ion current and the largest pair is its base
peak. See :doc:`/thermo/raw` for the format.

What is read:

- every mass spectrometer controller's scans, as centroid (m/z, intensity)
  pairs, binned onto a shared m/z axis as rainbow does for every vendor;
- each scan event's polarity, ionization, scan type and mass range;
- the acquisition date, the instrument's name, model, serial number and
  software version, and the run's time and m/z range.

Not read: profile scans and other packet layouts not yet seen (a scan event
holding them is skipped with a warning), UV, PDA and analog controllers (an
Xcalibur LC-MS file can carry them; Chromeleon keeps those channels itself),
the status log, the tune file and per-scan trailer records.

"""
import datetime as dt
import struct
import warnings

import numpy as np

from rainbow._binning import bin_datapairs, is_recorded
from rainbow.datafile import DataFile
from rainbow.waters.masslynx import PerScanDataFile as _PerScan


MAGIC = b"\x01\xa1" + "Finnigan".encode("utf-16-le")

# The fixed-size file header that every version starts with.
_FILE_HEADER_SIZE = 1356

# Versions whose addresses are 64-bit, the only ones read. Older files
# (Xcalibur 2.x and earlier) keep 32-bit addresses in another layout.
_SUPPORTED_VERSIONS = range(64, 67)

# Virtual controller (device) types, as the file numbers them.
_DEVICE_TYPES = {-1: "none", 0: "MS", 1: "MS analog", 2: "analog", 3: "PDA",
                 4: "UV", 5: "status"}

# The packet layouts read, by the type in the scan index. Type 24 is a
# centroid list: (m/z, intensity) float32 pairs, one flag byte per pair, and
# a 56-byte descriptor after them that the index points at.
_CENTROID_PACKETS = {24}

# Scan event fields, by the value the preamble stores.
_POLARITY = {0: "-", 1: "+"}
_SCAN_MODE = {0: "centroid", 1: "profile"}
_SCAN_TYPE = {0: "Full", 1: "Zoom", 2: "SIM", 3: "SRM", 4: "CRM", 6: "Q1MS",
              7: "Q3MS"}
_IONIZATION = {0: "EI", 1: "CI", 2: "FAB", 3: "ESI", 4: "APCI", 5: "NSI",
               6: "TSP", 7: "FD", 8: "MALDI", 9: "GD"}
# The rainbow acquisition mode of a scan type, as the other readers name it.
_ACQUISITION_MODE = {"Full": "Scan", "SIM": "SIM", "SRM": "MRM"}

# Bytes in a scan event's preamble, by version. Only where it is known can
# the reader step from one scan event to the next.
_PREAMBLE_SIZE = {66: 136}


class PerScanDataFile(_PerScan):
    """
    A Thermo scan event read as recorded (``bin_width='recorded'``): each
    scan its own centroid list, as the .raw stores it.

    The m/z are calibrated float32 values on no shared lattice, so keeping
    each distinct one as a column would make a matrix as wide as the run has
    peaks. As for the other continuous-m/z channels rainbow reads, the scans
    stay as they are: read one with :meth:`scan` or :meth:`mass_labels`, or
    all of them from the flat ``mz``, ``intensities`` and ``pair_counts``.
    """
    _mz_is_continuous = True

    def _no_shared_axis(self, what):
        return AttributeError(
            f"{what} needs one shared m/z axis, but a Thermo scan event read "
            "with bin_width='recorded' keeps each scan's own centroids. Use "
            "scan(i) or mass_labels(i) for one scan, or the flat mz, "
            "intensities and pair_counts; or read with a numeric bin_width "
            "for the (lossy) shared-grid DataFile.")


def is_finnigan(path):
    """Whether ``path`` is a file that starts with the Finnigan magic."""
    try:
        with open(path, "rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


class _Bytes:
    """Little-endian reads from the file's bytes."""

    def __init__(self, data):
        self.data = data

    def u16(self, offset):
        return struct.unpack_from("<H", self.data, offset)[0]

    def u32(self, offset):
        return struct.unpack_from("<I", self.data, offset)[0]

    def i32(self, offset):
        return struct.unpack_from("<i", self.data, offset)[0]

    def u64(self, offset):
        return struct.unpack_from("<Q", self.data, offset)[0]

    def f64(self, offset):
        return struct.unpack_from("<d", self.data, offset)[0]

    def text(self, offset, limit=1024):
        """A length-prefixed UTF-16 string at ``offset``: (text, end), or
        (None, offset) if what is there is not one."""
        if offset + 4 > len(self.data):
            return None, offset
        length = self.i32(offset)
        if not 0 <= length <= limit or offset + 4 + 2 * length > len(self.data):
            return None, offset
        raw = self.data[offset + 4:offset + 4 + 2 * length]
        try:
            value = raw.decode("utf-16-le")
        except UnicodeDecodeError:
            return None, offset
        if not value.isprintable():
            return None, offset
        return value, offset + 4 + 2 * length

    def skip_text(self, offset, limit=1024):
        """The end of the length-prefixed UTF-16 string at ``offset``,
        whatever its characters are, or None if its length is not one."""
        if offset + 4 > len(self.data):
            return None
        length = self.i32(offset)
        if not 0 <= length <= limit or offset + 4 + 2 * length > len(self.data):
            return None
        return offset + 4 + 2 * length


def _file_info(raw, size):
    """
    The acquisition date and controllers from the file's RawFileInfo.

    The RawFileInfo follows the sample (sequence row) and autosampler
    records, whose layout varies with the version and the writer. Rather than
    parse those, the RawFileInfo is found by its own shape: a flag, a valid
    date and time, then a controller count whose controller entries point
    into the file.

    Returns:
        ``(date, data_address, controllers)``, each controller a
        ``(device type, index, run header address)``.

    """
    data = raw.data
    end = min(len(data) - 0x340 - 16, _FILE_HEADER_SIZE + 0x10000)
    for offset in range(_FILE_HEADER_SIZE, max(end, _FILE_HEADER_SIZE)):
        if data[offset + 1:offset + 4] != b"\x00\x00\x00" or data[offset] > 1:
            continue
        year, month, _, day, hour, minute, second, msec = struct.unpack_from(
            "<8H", data, offset + 4)
        if not (1990 <= year <= 2200 and 1 <= month <= 12 and 1 <= day <= 31
                and hour < 24 and minute < 60 and second < 60
                and msec < 1000):
            continue
        count = raw.u32(offset + 0x1c)
        if not 1 <= count <= 64:
            continue
        data_address = raw.u64(offset + 0x328)
        controllers = []
        for k in range(count):
            entry = offset + 0x330 + 16 * k
            kind, index = raw.i32(entry), raw.i32(entry + 4)
            address = raw.u64(entry + 8)
            if kind not in _DEVICE_TYPES or not 0 < address < size:
                break
            controllers.append((kind, index, address))
        if len(controllers) != count or not 0 < data_address < size:
            continue
        try:
            date = dt.datetime(year, month, day, hour, minute, second,
                               msec * 1000)
        except ValueError:
            continue
        return date, data_address, controllers
    raise Exception("The file's RawFileInfo could not be found.")


def _run_header(raw, address, size):
    """The fields of a controller's run header that the reader uses."""
    header = {
        "first_scan": raw.u32(address + 8),
        "last_scan": raw.u32(address + 12),
        "max_ion_current": raw.f64(address + 0x30),
        "low_mz": raw.f64(address + 0x38),
        "high_mz": raw.f64(address + 0x40),
        "start_time": raw.f64(address + 0x48),
        "end_time": raw.f64(address + 0x50),
        "scan_index": raw.u64(address + 0x1cf0),
        "data": raw.u64(address + 0x1cf8),
        "status_log": raw.u64(address + 0x1d00),
        "error_log": raw.u64(address + 0x1d08),
        "scan_trailer": raw.u64(address + 0x1d18),
        "scan_params": raw.u64(address + 0x1d20),
    }
    for key in ("scan_index", "data", "error_log"):
        if not 0 < header[key] < size:
            raise Exception(f"The run header's {key} address is out of the "
                            f"file.")
    if header["last_scan"] < header["first_scan"]:
        raise Exception("The run header records no scans.")
    return header


def _instrument(raw, start, size):
    """The name, model, serial number and software version of the
    instrument, from the InstID record after the run header."""
    for offset in range(start, min(start + 0x200, size - 4)):
        name, after = raw.text(offset, 256)
        if not name:
            continue
        model, after_model = raw.text(after, 256)
        if model is None:
            continue
        serial, after_serial = raw.text(after_model, 256)
        software, _ = raw.text(after_serial, 256) if serial is not None \
            else (None, None)
        found = {"instrument": name, "instrument_model": model,
                 "instrument_serial": serial, "instrument_software": software}
        return {key: value for key, value in found.items() if value}
    return {}


def _scan_index(raw, header, size):
    """The scan index as a numpy structured array, one row per scan."""
    count = header["last_scan"] - header["first_scan"] + 1
    start = header["scan_index"]
    # The entry size, from where the next structure starts: 88 bytes in
    # version 66.
    stride = 88
    trailer = header["scan_trailer"]
    if start < trailer <= size and (trailer - start) % count == 0 and \
            (trailer - start) // count in (72, 80, 88):
        stride = (trailer - start) // count
    if stride < 80:
        # The data offset is read from bytes 72-79 of an entry; a shorter
        # entry (as older versions may write) keeps it elsewhere, and no file
        # with one has been seen to say where.
        raise Exception(
            f"The scan index has {stride}-byte entries, a layout rainbow does "
            f"not read yet.")
    if start + stride * count > size:
        raise Exception("The scan index runs past the end of the file.")
    dtype = np.dtype({
        "names": ["event", "segment", "scan", "packet_type", "time", "tic",
                  "base_intensity", "base_mz", "low_mz", "high_mz", "offset"],
        "formats": ["<u2", "<u2", "<u4", "<u4", "<f8", "<f8", "<f8", "<f8",
                    "<f8", "<f8", "<u8"],
        "offsets": [8, 10, 12, 16, 24, 32, 40, 48, 56, 64, 72],
        "itemsize": stride,
    })
    index = np.frombuffer(raw.data, dtype=dtype, count=count, offset=start)
    scans = index["scan"].astype(np.int64)
    if not np.array_equal(scans, np.arange(header["first_scan"],
                                           header["last_scan"] + 1)):
        raise Exception("The scan index does not number the scans in order.")
    return index


def _scan_events(raw, header, version):
    """
    The scan events each scan's index entry refers to, by (segment, event).

    The scan event templates follow the error log. Each event's preamble
    says its polarity, scan mode, MS order, scan type and ionization; after
    it come the event's mass ranges and its name. Only for a version whose
    preamble size is known (66) can the reader step past the first event of
    a segment; otherwise later events are described as unknown.
    """
    data = raw.data
    offset = header["error_log"]
    errors = raw.u32(offset)
    offset += 4
    events = {}
    for _ in range(min(errors, 100000)):
        offset += 4                               # time
        # Skipped by its length alone: a message may hold a newline or a
        # tab, which text() refuses, and a refusal would leave the offset
        # where it is and misalign everything after it.
        offset = raw.skip_text(offset, 1 << 16)
        if offset is None:
            return events
    segments = raw.u32(offset)
    offset += 4
    if not 0 < segments <= 1024:
        return events
    preamble_size = _PREAMBLE_SIZE.get(version)
    for segment in range(segments):
        count = raw.u32(offset)
        offset += 4
        if not 0 < count <= 1024:
            return events
        for event in range(count):
            preamble = data[offset:offset + 48]
            description = _describe(preamble)
            if description is None:
                return events
            if preamble_size is None:
                events[(segment, event)] = description
                return events
            end = _event_end(raw, offset + preamble_size, description)
            if end is None:
                events[(segment, event)] = description
                return events
            offset = end
            events[(segment, event)] = description
    return events


def _describe(preamble):
    """A scan event's fields from its preamble, or None if the bytes are not
    a preamble."""
    if len(preamble) < 12:
        return None
    polarity, mode, order, scan_type = preamble[4:8]
    ionization = preamble[11]
    if polarity > 2 or mode > 2 or order > 10 or scan_type > 7 or \
            ionization > 10:
        return None
    description = {}
    if polarity in _POLARITY:
        description["polarity"] = _POLARITY[polarity]
    if mode in _SCAN_MODE:
        description["scan_mode"] = _SCAN_MODE[mode]
    if order:
        description["ms_order"] = int(order)
    if scan_type in _SCAN_TYPE:
        description["scan_type"] = _SCAN_TYPE[scan_type]
    if ionization in _IONIZATION:
        description["ionization"] = _IONIZATION[ionization]
    return description


def _event_end(raw, offset, description):
    """Reads the rest of a version 66 scan event after its preamble, adding
    its mass ranges and name to ``description``, and returns where it ends;
    None where the bytes do not have the expected shape."""
    data = raw.data
    try:
        precursors = raw.u32(offset)
        if precursors:
            # A single quadrupole has no precursors, and the layout of one
            # has not been seen: stop rather than guess.
            return None
        offset += 4
        ranges = raw.u32(offset)
        if ranges > 1000:
            return None
        offset += 4
        mass_ranges = []
        for _ in range(ranges):
            low, high = struct.unpack_from("<2d", data, offset)
            mass_ranges.append([low, high])
            offset += 16
        if mass_ranges:
            description["mass_ranges"] = mass_ranges
        offset += 4                               # unknown
        parameters = raw.u32(offset)
        if parameters > 1000:
            return None
        offset += 4 + 8 * parameters + 4 + 16
        name, end = raw.text(offset, 256)
        if name is None:
            return None
        if name:
            description["name"] = name
        return end
    except struct.error:
        return None


def _centroids(raw, data_address, entries):
    """
    The (m/z, intensity) pairs of centroid scans.

    The index entry of a scan points at a 56-byte descriptor that follows
    its pairs: the descriptor says where the pairs start, relative to the
    data, and how many bytes they take. One flag byte per pair sits between
    the pairs and the descriptor.

    Returns:
        ``(m/z, intensities, pair counts)`` as flat float32 arrays and an
        int64 count per scan.

    """
    data = raw.data
    size = len(data)
    mz, intensity, counts = [], [], []
    for entry in entries:
        descriptor = data_address + int(entry["offset"])
        if descriptor + 56 > size:
            raise Exception(f"Scan {entry['scan']}'s data is out of the "
                            f"file.")
        start = data_address + raw.u64(descriptor + 20)
        length = raw.u32(descriptor + 48)
        if length % 8 or start + length > descriptor:
            raise Exception(f"Scan {entry['scan']}'s data descriptor does "
                            f"not describe a centroid list.")
        pairs = np.frombuffer(data, dtype="<f4", count=length // 4,
                              offset=start)
        mz.append(pairs[0::2])
        intensity.append(pairs[1::2])
        counts.append(length // 8)
    if not counts:
        return (np.empty(0, np.float32), np.empty(0, np.float32),
                np.empty(0, np.int64))
    return (np.concatenate(mz), np.concatenate(intensity),
            np.asarray(counts, dtype=np.int64))


def _name(events, key, number, multiple):
    """The DataFile name of a scan event: "MS" for a run of one, else the
    event's number and polarity ("MS 1 +", "MS 2 -")."""
    if not multiple:
        return "MS"
    polarity = events.get(key, {}).get("polarity", "")
    return f"MS {number} {polarity}".rstrip()


def read(path, display_precision=0, requested_files=None, bin_width=1.0,
         labels_only=False):
    """
    Reads a Thermo .raw file.

    Each scan event of each mass spectrometer controller is a DataFile: "MS"
    for a run of one event, as a single quadrupole's full scan is, and
    "MS 1 +", "MS 2 -" (event number and polarity) for several.

    Args:
        path (str): Path of the .raw file.
        display_precision (int, optional): Decimals for the displayed m/z.
        requested_files (list, optional): Lower-case DataFile names to read.
        bin_width (float or 'recorded', optional): m/z bin width.
            ``'recorded'`` keeps each scan's centroids as stored, in a
            :class:`PerScanDataFile`.
        labels_only (bool, optional): Read the m/z labels without the data.

    Returns:
        ``(datafiles, metadata)``.

    """
    with open(path, "rb") as f:
        data = f.read()
    return read_bytes(data, path, display_precision, requested_files,
                      bin_width, labels_only)


def read_bytes(data, path, display_precision=0, requested_files=None,
               bin_width=1.0, labels_only=False):
    """
    Reads a Thermo .raw file held in memory, as :func:`read` reads one on
    disk: a Chromeleon backup keeps an injection's mass spectra as one.

    Args:
        data (bytes): The file's contents.
        path (str): What to call the file in messages.

    Returns:
        ``(datafiles, metadata)``.

    """
    if not data.startswith(MAGIC):
        raise Exception(f"{path} is not a Thermo .raw file.")
    raw = _Bytes(data)
    size = len(data)
    version = raw.u32(0x24)
    if version not in _SUPPORTED_VERSIONS:
        raise Exception(
            f"{path} is a Thermo .raw file of format version {version}; "
            f"rainbow reads versions 64 to 66 (Xcalibur 3 and later, "
            f"Chromeleon 7).")

    date, data_address, controllers = _file_info(raw, size)
    metadata = {"vendor": "Thermo Fisher Scientific", "format": "Finnigan",
                "file_version": version, "date": date.isoformat()}
    # Chromeleon stores the path of the file in its data vault.
    source, _ = raw.text(_FILE_HEADER_SIZE + 108, 1024)
    if source:
        metadata["source_file"] = source

    datafiles = []
    skipped = sorted({_DEVICE_TYPES[kind] for kind, _, _ in controllers
                      if kind not in (0, -1)})
    if skipped:
        warnings.warn(f"{path} holds {', '.join(skipped)} controller data, "
                      f"which rainbow does not read from a Thermo .raw; only "
                      f"its mass spectra are read.")
    ms_controllers = [c for c in controllers if c[0] == 0]
    for number, (_, _, address) in enumerate(ms_controllers):
        header = _run_header(raw, address, size)
        if number == 0:
            metadata.update(_instrument(raw, address + 0x1d38, size))
            metadata["mz_range"] = [header["low_mz"], header["high_mz"]]
            metadata["run_time"] = {"value": header["end_time"],
                                    "unit": "min"}
        index = _scan_index(raw, header, size)
        events = _scan_events(raw, header, version)
        keys = sorted(set(zip(index["segment"].tolist(),
                              index["event"].tolist())))
        multiple = len(keys) > 1 or len(ms_controllers) > 1
        for number_in_run, key in enumerate(keys, 1):
            name = _name(events, key, number_in_run, multiple)
            if len(ms_controllers) > 1:
                name = f"{name} ({number + 1})"
            if requested_files and name.lower() not in requested_files:
                continue
            chosen = (index["segment"] == key[0]) & (index["event"] == key[1])
            entries = index[chosen]
            types = set(entries["packet_type"].astype(np.int64) & 0xFFFF)
            if not types <= _CENTROID_PACKETS:
                warnings.warn(
                    f"{name} in {path} is stored as packet type "
                    f"{', '.join(map(str, sorted(types)))}, which rainbow "
                    f"cannot decode yet; it is skipped.")
                continue
            mz, intensity, counts = _centroids(raw, data_address, entries)
            file_metadata = dict(events.get(key, {}))
            if file_metadata.get("scan_type") in _ACQUISITION_MODE:
                file_metadata["acquisition_mode"] = \
                    _ACQUISITION_MODE[file_metadata["scan_type"]]
            file_metadata["unit"] = "counts"
            times = entries["time"].astype(np.float64)
            if is_recorded(bin_width):
                datafiles.append(PerScanDataFile(
                    name, "MS", times, mz, intensity, counts, file_metadata))
                continue
            ylabels, matrix = bin_datapairs(
                mz, intensity.astype(np.float64), counts, bin_width,
                display_precision=display_precision, data_dtype=np.float64,
                labels_only=labels_only)
            datafile = DataFile(name, "MS", times, ylabels, matrix,
                                file_metadata)
            # Calibrated float32 m/z on no lattice: no grid finer than the
            # bin_width describes the channel (see rainbow.mz_resolution).
            datafile._mz_is_continuous = True
            datafiles.append(datafile)
    return datafiles, metadata


def instrument_bytes(data, path):
    """
    The MS instrument of a Thermo .raw file held in memory, and its m/z
    range, as :func:`read_bytes` reports them, read from the file's headers
    without its scans.

    Returns:
        dict: ``instrument``, ``instrument_model``, ``instrument_serial``,
        ``instrument_software`` and ``mz_range``, where the file states them.

    """
    if not data.startswith(MAGIC):
        raise Exception(f"{path} is not a Thermo .raw file.")
    raw = _Bytes(data)
    size = len(data)
    _, _, controllers = _file_info(raw, size)
    for kind, _, address in controllers:
        if kind == 0:
            header = _run_header(raw, address, size)
            found = _instrument(raw, address + 0x1d38, size)
            found["mz_range"] = [header["low_mz"], header["high_mz"]]
            return found
    return {}


def read_metadata(path):
    """
    Reads a Thermo .raw file's metadata and DataFile names without its data.

    Returns:
        dict: ``{'datafiles': [names], 'metadata': {...}}``.

    """
    datafiles, metadata = read(path, labels_only=True)
    return {"datafiles": [datafile.name for datafile in datafiles],
            "metadata": metadata}
