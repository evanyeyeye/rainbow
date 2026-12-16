"""
Reads AIA (ANDI) chromatography files (.cdf).

AIA, the Analytical Data Interchange format for chromatography (ASTM E1947),
is the export nearly every chromatography data system writes: Thermo
Chromeleon, DataApex Clarity, Waters Empower and Agilent OpenLab among them.
One file holds one detector signal, its sampling, the sample's details and,
optionally, the peak table the data system integrated.

It is a netCDF-3 file. netCDF-3 is small and fully specified, so it is read
here with numpy alone rather than with a netCDF library: see
:func:`read_netcdf`. See :doc:`/aia` for how the AIA variables map onto
rainbow.

"""
import datetime as dt
import os
import re
import struct

import numpy as np

from rainbow.datadirectory import DataDirectory
from rainbow.datafile import DataFile


# netCDF-3 magic: "CDF" and a version byte, 1 (classic) or 2 (64-bit offset).
MAGIC = b"CDF"
_VERSIONS = (1, 2)

# netCDF-3 header tags.
_ZERO, _DIMENSION, _VARIABLE, _ATTRIBUTE = 0, 0x0A, 0x0B, 0x0C

# netCDF-3 external types: (numpy dtype, size in bytes).
_TYPES = {
    1: (">i1", 1),   # NC_BYTE
    2: ("S1", 1),    # NC_CHAR
    3: (">i2", 2),   # NC_SHORT
    4: (">i4", 4),   # NC_INT
    5: (">f4", 4),   # NC_FLOAT
    6: (">f8", 8),   # NC_DOUBLE
}

# The default fill value of NC_FLOAT. Clarity writes raw_data_retention full
# of it, meaning "not stated", when the signal is sampled uniformly.
_FLOAT_FILL = np.float32(9.9692099683868690e+36)


class NetCDF:
    """
    The dimensions, attributes and variables of a netCDF-3 file.

    Attributes:
        version (int): 1 for the classic format, 2 for 64-bit offsets.
        dimensions (dict): Dimension name to length (0 for the record
            dimension).
        attributes (dict): Global attribute name to value: a str for text,
            a numpy scalar for a single number, else a numpy array.
        variables (dict): Variable name to its data, a numpy array of the
            variable's shape (text variables as arrays of str, one per row).
        variable_attributes (dict): Variable name to its attributes.

    """
    def __init__(self, version, dimensions, attributes, variables,
                 variable_attributes):
        self.version = version
        self.dimensions = dimensions
        self.attributes = attributes
        self.variables = variables
        self.variable_attributes = variable_attributes


class _Reader:
    """Reads the big-endian header fields of a netCDF-3 file."""

    def __init__(self, data, version):
        self.data = data
        self.offset = 4
        self.version = version

    def u32(self):
        value, = struct.unpack_from(">I", self.data, self.offset)
        self.offset += 4
        return value

    def offset_value(self):
        if self.version == 2:
            value, = struct.unpack_from(">Q", self.data, self.offset)
            self.offset += 8
        else:
            value = self.u32()
        return value

    def padded(self, size):
        start = self.offset
        if start + size > len(self.data):
            raise ValueError("the netCDF header runs past the end of the file")
        self.offset += (size + 3) // 4 * 4
        return self.data[start:start + size]

    def name(self):
        return self.padded(self.u32()).decode("utf-8", "replace")

    def values(self, nc_type, count):
        if nc_type not in _TYPES:
            raise ValueError(f"unknown netCDF type {nc_type}")
        dtype, size = _TYPES[nc_type]
        raw = self.padded(count * size)
        if nc_type == 2:
            return _text(raw)
        array = np.frombuffer(raw, dtype=dtype, count=count).astype(dtype[1:])
        return array[0] if count == 1 else array

    def attributes(self):
        tag, count = self.u32(), self.u32()
        if tag == _ZERO:
            return {}
        if tag != _ATTRIBUTE:
            raise ValueError("malformed netCDF attribute list")
        attributes = {}
        for _ in range(count):
            name = self.name()
            nc_type, length = self.u32(), self.u32()
            attributes[name] = self.values(nc_type, length)
        return attributes


def _text(raw):
    """NC_CHAR bytes as text: cut at the first NUL, decoded as latin-1 if
    they are not UTF-8 (the AIA writers predate any agreement on it)."""
    raw = bytes(raw).split(b"\x00", 1)[0]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def is_netcdf(path):
    """Whether ``path`` is a file that starts with the netCDF-3 magic."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return len(head) == 4 and head[:3] == MAGIC and head[3] in _VERSIONS


def read_netcdf(path):
    """
    Reads a netCDF-3 file (classic or 64-bit offset).

    netCDF-4 (an HDF5 file) is a different format and is not read; no AIA
    writer uses it.

    Args:
        path (str): Path of the file.

    Returns:
        :class:`NetCDF` holding every dimension, attribute and variable.

    """
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 8 or data[:3] != MAGIC:
        raise Exception(f"{path} is not a netCDF file.")
    version = data[3]
    if version not in _VERSIONS:
        raise Exception(
            f"{path} is netCDF version {version}; rainbow reads netCDF-3 "
            f"(versions 1 and 2) only.")
    reader = _Reader(data, version)
    records = reader.u32()

    tag, count = reader.u32(), reader.u32()
    if tag not in (_ZERO, _DIMENSION):
        raise Exception(f"{path} has a malformed netCDF header.")
    dimensions = []
    for _ in range(count if tag == _DIMENSION else 0):
        dimensions.append((reader.name(), reader.u32()))

    attributes = reader.attributes()

    tag, count = reader.u32(), reader.u32()
    if tag not in (_ZERO, _VARIABLE):
        raise Exception(f"{path} has a malformed netCDF header.")
    layout = []
    for _ in range(count if tag == _VARIABLE else 0):
        name = reader.name()
        dimids = [reader.u32() for _ in range(reader.u32())]
        var_attributes = reader.attributes()
        nc_type, vsize = reader.u32(), reader.u32()
        begin = reader.offset_value()
        layout.append((name, dimids, var_attributes, nc_type, vsize, begin))

    # A record variable (one whose first dimension is the unlimited one) is
    # stored a record at a time, interleaved with the other record variables.
    is_record = [bool(dimids) and dimensions[dimids[0]][1] == 0
                 for _, dimids, *_ in layout]
    record_vars = sum(is_record)
    record_size = sum(entry[4] for entry, rec in zip(layout, is_record) if rec)
    if records == 0xFFFFFFFF:          # still being written: count them
        # The records run from the first record variable to the end of the
        # file, each as long as the stride the variables are read with below.
        record_layout = [entry for entry, rec in zip(layout, is_record)
                         if rec]
        stride = record_size
        if record_vars == 1:
            _, dimids, _, nc_type, _, _ = record_layout[0]
            if nc_type in _TYPES:
                stride = _TYPES[nc_type][1] * int(np.prod(
                    [dimensions[i][1] for i in dimids[1:]], dtype=np.int64))
        if record_layout and stride > 0:
            first = min(entry[5] for entry in record_layout)
            records = max(0, (len(data) - first) // stride)
        else:
            records = 0

    variables, variable_attributes = {}, {}
    for (name, dimids, var_attributes, nc_type, vsize, begin), record \
            in zip(layout, is_record):
        if nc_type not in _TYPES:
            raise Exception(f"{path}: variable {name} has unknown type "
                            f"{nc_type}.")
        dtype, size = _TYPES[nc_type]
        shape = [dimensions[i][1] for i in dimids]
        if record:
            shape[0] = records
            per_record = int(np.prod(shape[1:], dtype=np.int64))
            if record_vars == 1:
                # The one exception to padding: a lone record variable's
                # records are packed.
                stride = per_record * size
            else:
                stride = record_size
            chunks = [data[begin + i * stride:begin + i * stride
                           + per_record * size] for i in range(records)]
            raw = b"".join(chunks)
        else:
            count = int(np.prod(shape, dtype=np.int64))
            raw = data[begin:begin + count * size]
        count = int(np.prod(shape, dtype=np.int64))
        if len(raw) < count * size:
            raise Exception(f"{path}: variable {name} runs past the end of "
                            f"the file.")
        array = np.frombuffer(raw, dtype=dtype, count=count).reshape(shape)
        if nc_type == 2:
            # Text: one string along the last dimension.
            if array.ndim == 0:
                array = _text(array.tobytes())
            else:
                rows = array.reshape(-1, shape[-1] if shape else 1)
                array = np.array([_text(row.tobytes()) for row in rows],
                                 dtype=object).reshape(shape[:-1])
                if array.ndim == 0:
                    array = array.item()
        else:
            array = array.astype(dtype[1:])
            if array.ndim == 0:
                array = array[()]
        variables[name] = array
        variable_attributes[name] = var_attributes

    return NetCDF(version, dict(dimensions), attributes, variables,
                  variable_attributes)


# What a detector's name or unit says it is. Each data system names its
# channels its own way: Chromeleon "UV_VIS_1", "CAD_1", "FLD_1"; Clarity
# "DAD: Signal A"; Empower "PDA Ch1 254nm@4.8nm"; OpenLab "DAD1 A".
_DETECTORS = (
    ("CAD", re.compile(r"\bCAD|CORONA|CHARGED.?AEROSOL", re.I)),
    ("ELSD", re.compile(r"ELSD|EVAP.*LIGHT", re.I)),
    ("FLD", re.compile(r"\bFLD|FLUOR|\bEX\d", re.I)),
    ("RID", re.compile(r"\bRID|\bRI\b|REFRACT", re.I)),
    ("FID", re.compile(r"\bFID", re.I)),
    ("UV", re.compile(r"UV|VIS|DAD|PDA|VWD|MWD|\bTUV|ABSORB|\bSIGNAL [A-H]\b",
                      re.I)),
)
_UV_UNITS = {"au", "mau", "µau", "uau"}

# A wavelength written in a channel name: "254nm", "UV_VIS_1 254 nm",
# "DAD1 A, Sig=254,4".
_WAVELENGTH_RE = re.compile(
    r"(?<![\d.])(\d{3}(?:\.\d+)?)\s*nm\b|\bSig\s*=\s*(\d{3}(?:\.\d+)?)", re.I)


def _detector(name, unit):
    """The rainbow detector a channel's name (and unit) names, or None."""
    for detector, pattern in _DETECTORS:
        if pattern.search(name or ""):
            return detector
    if (unit or "").strip().lower() in _UV_UNITS:
        return "UV"
    return None


def _wavelength(*texts):
    """A wavelength in nm written in any of ``texts``, or None."""
    for text in texts:
        match = _WAVELENGTH_RE.search(text or "")
        if match:
            return float(match.group(1) or match.group(2))
    return None


def _minutes_per_unit(unit):
    """Minutes in one ``retention_unit``. AIA writes seconds; a unit it
    does not name is taken as seconds, the standard's default."""
    unit = (unit or "").strip().lower()
    if unit.startswith("min"):
        return 1.0
    if unit in ("ms", "msec", "milliseconds"):
        return 1 / 60000
    return 1 / 60


def _timestamp(text):
    """An AIA date-time stamp, ``YYYYMMDDhhmmss±hhmm`` (the offset optional),
    as an ISO 8601 string, or None if it is not one."""
    match = re.fullmatch(
        r"\s*(\d{14})(?:\.\d+)?\s*(?:([+-])(\d{2})(\d{2}))?\s*", text or "")
    if not match:
        return None
    try:
        stamp = dt.datetime.strptime(match.group(1), "%Y%m%d%H%M%S")
    except ValueError:
        return None
    if match.group(2):
        offset = dt.timedelta(hours=int(match.group(3)),
                              minutes=int(match.group(4)))
        if match.group(2) == "-":
            offset = -offset
        stamp = stamp.replace(tzinfo=dt.timezone(offset))
    return stamp.isoformat()


def _scalar(value):
    """A number the file states, or None for an absent or fill value."""
    if value is None:
        return None
    try:
        value = np.asarray(value).ravel()[0]
        # A float32 is read as the decimal it was written from (0.1, not
        # 0.10000000149011612), which is what the data system meant.
        value = float(str(value)) if value.dtype == np.float32 \
            else float(value)
    except (TypeError, ValueError, IndexError, AttributeError):
        return None
    if not np.isfinite(value) or abs(value) >= 9.9e36:
        return None
    return value


def _string(attributes, *names):
    """The first of ``names`` that is a non-empty text attribute."""
    for name in names:
        value = attributes.get(name)
        # Clarity writes "-" for a field it leaves empty.
        if isinstance(value, str) and value.strip() not in ("", "-"):
            return value.strip()
    return None


def _signal(cdf):
    """``(times in minutes, values)`` of the file's one signal.

    The time axis is ``actual_delay_time + i * actual_sampling_interval``.
    A file that also states each point's time (``raw_data_retention``) is
    read on those times instead where they differ, which is a non-uniform
    sampling; where they only differ by their float32 rounding (Chromeleon
    writes them all, as float32 seconds, so 16.2 s is 16.199999 s) the
    uniform axis is the one meant.
    """
    variables, attributes = cdf.variables, cdf.attributes
    values = np.asarray(variables["ordinate_values"], dtype=np.float64)
    values = values.reshape(-1)
    unit = _string(attributes, "retention_unit", "retention_units")
    per_unit = _minutes_per_unit(unit)

    uniform = None
    interval = _scalar(variables.get("actual_sampling_interval"))
    if interval is not None and interval > 0:
        delay = _scalar(variables.get("actual_delay_time")) or 0.0
        uniform = delay + np.arange(values.size) * interval

    stated = variables.get("raw_data_retention")
    if stated is not None:
        stated = np.asarray(stated, dtype=np.float64).reshape(-1)
        if stated.size != values.size or not np.all(np.isfinite(stated)) \
                or np.any(np.abs(stated) >= 9.9e36):
            stated = None           # absent, or the fill value (Clarity)
    if stated is not None and stated.size == 0:
        return stated, values       # a run that recorded no points
    if stated is not None:
        if uniform is not None:
            # Two float32 steps of the largest time: rounding, not sampling.
            tolerance = 2 * np.spacing(np.float32(np.abs(stated).max()))
            if np.all(np.abs(stated - uniform) <= tolerance):
                return uniform * per_unit, values
        return stated * per_unit, values
    if uniform is None:
        raise Exception("The AIA file states neither the retention time of "
                        "each point nor a sampling interval.")
    return uniform * per_unit, values


# The unit of sample_injection_volume, by the data system that wrote it.
_VOLUME_UNITS = {"chromeleon": "uL"}


def _writer(origin):
    """Which data system wrote a file, from its ``dataset_origin``."""
    origin = (origin or "").lower()
    if "thermo" in origin or "dionex" in origin or "chromeleon" in origin:
        return "chromeleon"
    return None


def _metadata(cdf):
    """The run's metadata from the global attributes."""
    attributes, variables = cdf.attributes, cdf.variables
    metadata = {"format": "AIA"}
    origin = _string(attributes, "dataset_origin")
    if origin:
        metadata["vendor"] = origin
    for key, names in (
            ("sample_name", ("sample_name",)),
            ("sample", ("sample_id", "sample_name")),
            ("sample_type", ("sample_type",)),
            ("operator", ("operator_name",)),
            ("acq_method", ("detection_method_name",)),
            ("experiment_title", ("experiment_title",)),
            ("source_file", ("source_file_reference",)),
    ):
        value = _string(attributes, *names)
        if value:
            metadata[key] = value
    stamp = _timestamp(_string(attributes, "injection_date_time_stamp"))
    if stamp:
        metadata["date"] = stamp
    stamp = _timestamp(_string(attributes, "dataset_date_time_stamp",
                               "date_time_stamp"))
    if stamp:
        metadata["export_date"] = stamp
    volume = _scalar(attributes.get("sample_injection_volume"))
    if volume is not None and volume > 0:
        # The writers disagree on the unit, and the file does not say:
        # Chromeleon writes microlitres (0.5 for a 0.5 uL injection), Clarity
        # millilitres (0.01 for 10 uL). The unit is stated only for a writer
        # whose unit is known; otherwise the number is kept as written.
        unit = _VOLUME_UNITS.get(_writer(origin))
        if unit:
            metadata["injection_volume"] = {"value": volume, "unit": unit}
        else:
            metadata["sample_injection_volume"] = volume
    amount = _scalar(attributes.get("sample_amount"))
    if amount is not None:
        metadata["sample_amount"] = amount
    run_time = _scalar(variables.get("actual_run_time_length"))
    if run_time is not None and run_time > 0:
        per_unit = _minutes_per_unit(
            _string(attributes, "retention_unit", "retention_units"))
        metadata["run_time"] = {"value": round(run_time * per_unit, 9),
                                "unit": "min"}
    return metadata


def _peaks(cdf, signal, unit, wavelength):
    """The file's peak table as one rainbow signal group, or None."""
    variables = cdf.variables
    times = variables.get("peak_retention_time")
    if times is None or np.size(times) == 0:
        return None
    per_unit = _minutes_per_unit(
        _string(cdf.attributes, "retention_unit", "retention_units"))

    def column(name, scale=1.0):
        values = variables.get(name)
        if values is None or np.size(values) != np.size(times):
            return [None] * np.size(times)
        out = []
        for value in np.asarray(values).reshape(-1):
            if isinstance(value, str):
                out.append(value or None)
                continue
            value = _scalar(value)
            out.append(None if value is None else value * scale)
        return out

    names = column("peak_name")
    retention = column("peak_retention_time", per_unit)
    start = column("peak_start_time", per_unit)
    end = column("peak_end_time", per_unit)
    area = column("peak_area")
    area_percent = column("peak_area_percent")
    height = column("peak_height")
    height_percent = column("peak_height_percent")
    base_start = column("baseline_start_time", per_unit)
    base_end = column("baseline_stop_time", per_unit)
    start_height = column("baseline_start_value")
    end_height = column("baseline_stop_value")
    start_code = column("peak_start_detection_code")
    end_code = column("peak_stop_detection_code")

    peaks = []
    for i in range(np.size(times)):
        peaks.append({
            "name": names[i],
            "identifier": None,
            "index": i + 1,
            "retention_time": retention[i],
            "start_time": start[i],
            "end_time": end[i],
            "area": area[i],
            "area_unit": None,
            "area_percent": area_percent[i],
            "height": height[i],
            "height_unit": unit if height[i] is not None else None,
            "height_percent": height_percent[i],
            "symmetry": None,
            "start_height": start_height[i],
            "end_height": end_height[i],
            "baseline_start_code": start_code[i],
            "baseline_end_code": end_code[i],
            "baseline_start_time": base_start[i],
            "baseline_end_time": base_end[i],
        })
    return {"signal": signal, "wavelength": wavelength, "description": None,
            "channel_file": signal, "peaks": peaks, "detector": None,
            "metadata": None, "processing": None, "alternates": []}


def detector_of(name, unit=None):
    """The detector a channel's name (or its absorbance unit) says, as
    rainbow names detectors, or None for an analog trace."""
    return _detector(name, unit)


def channel_datafile(name, times, values, metadata, unit=None,
                     comments=None):
    """
    One chromatogram channel as a DataFile, by the rules an AIA export and
    a Chromeleon backup share: the detector from the channel's name (or its
    absorbance unit), and a UV signal labelled with the wavelength its name
    (or ``comments``) states.

    Args:
        name (str): The channel's name (``CAD_1``, ``UV_VIS_1``).
        times (array): Retention times in minutes.
        values (array): The signal.
        metadata (dict): The DataFile's metadata; ``signal`` and, for a UV
            signal, ``wavelength`` are added.
        unit (str, optional): The signal's unit.
        comments (str, optional): Further text that may state a wavelength.

    """
    detector = _detector(name, unit)
    metadata = {"signal": name, **metadata}
    wavelength = _wavelength(name, comments) if detector == "UV" else None
    if wavelength is not None:
        metadata["wavelength"] = wavelength
        ylabels = np.array([wavelength])
    else:
        ylabels = np.array([""])
    return DataFile(name, detector, np.asarray(times, dtype=np.float64),
                    ylabels,
                    np.asarray(values, dtype=np.float64).reshape(-1, 1),
                    metadata)


def parse(path, requested_files=None, peaks=False):
    """
    Parses an AIA chromatography file.

    Args:
        path (str): Path of the .cdf file.
        requested_files (list, optional): Lower-case DataFile names to read.
            The file's one DataFile is named after its detector.
        peaks (bool, optional): Also return the file's peak table.

    Returns:
        ``(datafiles, metadata, peak_groups)``: the signal as a list of at
        most one DataFile, the run's metadata, and the peak table as a list
        of signal groups (empty unless ``peaks`` is set and the file has one).

    """
    cdf = read_netcdf(path)
    if "ordinate_values" not in cdf.variables:
        raise Exception(f"{path} is a netCDF file but not an AIA "
                        f"chromatogram: it has no ordinate_values.")
    attributes = cdf.attributes
    metadata = _metadata(cdf)

    signal = _string(attributes, "detector_name") or \
        os.path.splitext(os.path.basename(path))[0]
    unit = _string(attributes, "detector_unit", "detector_units")
    detector = _detector(signal, unit)
    wavelength = _wavelength(signal, _string(attributes,
                                             "detector_method_comments"))

    groups = []
    if peaks:
        group = _peaks(cdf, signal, unit, wavelength)
        if group is not None:
            group["detector"] = detector
            groups.append(group)

    if requested_files and signal.lower() not in requested_files:
        return [], metadata, groups

    times, values = _signal(cdf)
    file_metadata = {}
    if unit:
        file_metadata["unit"] = unit
    interval = _scalar(cdf.variables.get("actual_sampling_interval"))
    if interval is not None and interval > 0:
        per_unit = _minutes_per_unit(
            _string(attributes, "retention_unit", "retention_units"))
        file_metadata["sampling_rate"] = round(1 / (interval * per_unit * 60),
                                               9)
    datafile = channel_datafile(
        signal, times, values, file_metadata, unit,
        _string(attributes, "detector_method_comments"))
    file_metadata = datafile.metadata
    for group in groups:
        group["metadata"] = dict(file_metadata)
    return [datafile], metadata, groups


def read(path, requested_files=None, peaks=False):
    """
    Reads an AIA chromatography file (.cdf).

    The file's one signal is a DataFile named as the data system named the
    detector (``CAD_1``, ``UV_VIS_1``, ``VWD: Signal A``). The detector is
    read from that name, or from an absorbance unit: CAD, ELSD, FLD, RID,
    FID or UV, else None (an analog trace). A UV signal is labelled with its
    wavelength where the channel's name or comments state one.

    Args:
        path (str): Path of the .cdf file.
        requested_files (list, optional): DataFile names to read.
        peaks (bool, optional): Read the file's peak table into
            ``DataDirectory.peaks``.

    Returns:
        DataDirectory representing the file.

    """
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if requested_files:
        requested_files = [str(name).lower() for name in requested_files]
    datafiles, metadata, groups = parse(path, requested_files, peaks)
    datadir = DataDirectory(path, datafiles, metadata)
    if peaks:
        datadir.peaks = groups
    return datadir


def read_metadata(path):
    """
    Reads the metadata of an AIA file and the name of its DataFile.

    Args:
        path (str): Path of the .cdf file.

    Returns:
        dict: ``{'datafiles': [name], 'metadata': {...}}``.

    """
    cdf = read_netcdf(path)
    if "ordinate_values" not in cdf.variables:
        raise Exception(f"{path} is a netCDF file but not an AIA "
                        f"chromatogram: it has no ordinate_values.")
    signal = _string(cdf.attributes, "detector_name") or \
        os.path.splitext(os.path.basename(path))[0]
    return {"datafiles": [signal], "metadata": _metadata(cdf)}
