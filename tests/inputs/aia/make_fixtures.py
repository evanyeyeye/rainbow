"""
Writes the netCDF fixtures in this folder, and the scipy reference the AIA
tests compare rainbow's netCDF reader against.

The test suite does not need scipy: it reads what this script wrote. Run it
again (with scipy installed, from the repository root) only to change a
fixture:

    python tests/inputs/aia/make_fixtures.py
"""
import json
import os
import struct

import numpy as np
from scipy.io import netcdf_file

HERE = os.path.dirname(os.path.abspath(__file__))
REFERENCE_FILES = (os.path.join("tests", "inputs", "chromeleon", "ivory.cdf"),
                   os.path.join("tests", "inputs", "clarity", "cerise.cdf"),
                   os.path.join("tests", "inputs", "clarity", "denim.cdf"))


def records(version):
    """Record variables (on the unlimited dimension), interleaved."""
    path = os.path.join(HERE, f"records{version}.cdf")
    with netcdf_file(path, "w", version=version) as f:
        f.createDimension("time", None)
        f.createDimension("pair", 2)
        a = f.createVariable("a", "f", ("time",))
        b = f.createVariable("b", "d", ("time", "pair"))
        c = f.createVariable("c", "i", ("pair",))
        a[:] = np.arange(5, dtype=np.float32)
        b[:] = np.arange(10, dtype=np.float64).reshape(5, 2) / 4
        c[:] = [7, 9]
        f.title = b"records"
    return path


def _name(text):
    raw = text.encode("ascii")
    return struct.pack(">I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def lone_record_variable(name, values, streaming, short=False):
    """An AIA chromatogram whose points are the records of its one record
    variable, written by hand to the netCDF-3 classic layout: scipy's writer
    garbles a lone record variable beside scalars. With ``streaming`` its
    record count is left as a writer still streaming leaves it
    (0xFFFFFFFF). With ``short`` the points are 2-byte integers, whose
    packed records (2 bytes each) are narrower than a padded one (4)."""
    NC_DIMENSION, NC_VARIABLE, NC_ATTRIBUTE, NC_CHAR, NC_SHORT, NC_FLOAT = \
        10, 11, 12, 2, 3, 5

    def attribute(key, text):
        raw = text.encode("ascii")
        return _name(key) + struct.pack(">II", NC_CHAR, len(raw)) + raw + \
            b"\0" * (-len(raw) % 4)

    dimensions = struct.pack(">II", NC_DIMENSION, 1) + _name("point_number") \
        + struct.pack(">I", 0)
    attributes = struct.pack(">II", NC_ATTRIBUTE, 3) + \
        attribute("retention_unit", "Seconds") + \
        attribute("detector_name", "CAD_1") + \
        attribute("detector_unit", "pA")

    def variable(key, dimids, begin, nc_type=NC_FLOAT):
        return _name(key) + struct.pack(">I", len(dimids)) + \
            b"".join(struct.pack(">I", d) for d in dimids) + \
            struct.pack(">IIII", 0, 0, nc_type, 4) + struct.pack(">I", begin)

    def header(begin_scalar, begin_records):
        return b"CDF\x01" + struct.pack(
            ">I", 0xFFFFFFFF if streaming else len(values)) + dimensions + \
            attributes + struct.pack(">II", NC_VARIABLE, 2) + \
            variable("actual_sampling_interval", [], begin_scalar) + \
            variable("ordinate_values", [0], begin_records,
                     NC_SHORT if short else NC_FLOAT)

    size = len(header(0, 0))
    data = header(size, size + 4) + struct.pack(">f", 0.5) + \
        b"".join(struct.pack(">h" if short else ">f", v) for v in values)
    with open(os.path.join(HERE, name), "wb") as f:
        f.write(data)


def other():
    with netcdf_file(os.path.join(HERE, "other.cdf"), "w") as f:
        f.createDimension("x", 2)
        f.createVariable("y", "f", ("x",))[:] = [1, 2]


def uniform():
    with netcdf_file(os.path.join(HERE, "uniform.cdf"), "w") as f:
        f.createDimension("point_number", 4)
        f.createVariable("ordinate_values", "f", ("point_number",))[:] = \
            [1, 2, 3, 4]
        f.createVariable("actual_sampling_interval", "f", ()).data[...] = 0.5
        f.createVariable("actual_delay_time", "f", ()).data[...] = 6.0
        f.retention_unit = b"Seconds"
        f.detector_name = b"UV_VIS_1"
        f.detector_unit = b"mAU"
        f.dataset_origin = b"Thermo Fisher Scientific"


def aia_on_records(name, values, retention):
    """An AIA chromatogram whose points are records, with each point's time
    stated as well as the sampling interval when ``retention`` is set.
    (scipy's writer garbles two record variables filled one after the
    other, so a file with points has one.)"""
    path = os.path.join(HERE, name)
    with netcdf_file(path, "w") as f:
        f.createDimension("point_number", None)
        # The scalars first: scipy lays the variables out in the order they
        # are made, and a scalar after a record variable lands in its records.
        f.createVariable("actual_sampling_interval", "f", ()).data[...] = 0.5
        f.createVariable("actual_delay_time", "f", ()).data[...] = 0.0
        ordinate = f.createVariable("ordinate_values", "f",
                                    ("point_number",))
        if retention:
            f.createVariable("raw_data_retention", "f", ("point_number",))
        if len(values):
            ordinate[:] = np.asarray(values, dtype=np.float32)
        f.retention_unit = b"Seconds"
        f.detector_name = b"CAD_1"
        f.detector_unit = b"pA"
    return path


def reference():
    """What scipy reads from each real export: every non-text variable,
    every attribute and every dimension."""
    arrays, described = {}, {}
    for path in REFERENCE_FILES:
        key = os.path.basename(path)
        with netcdf_file(path, "r", mmap=False) as f:
            text = []
            for name, variable in f.variables.items():
                if variable.typecode() == "c":
                    text.append(name)
                    continue
                arrays[f"{key}/{name}"] = np.array(variable.data)
            attributes = {}
            for name, value in f._attributes.items():
                if isinstance(value, bytes):
                    attributes[name] = value.split(b"\x00")[0].decode(
                        "latin-1")
                else:
                    attributes[name] = np.asarray(value).tolist()
            described[key] = {"variables": sorted(f.variables),
                              "text_variables": text,
                              "attributes": attributes,
                              "dimensions": dict(f.dimensions)}
    np.savez_compressed(os.path.join(HERE, "scipy_reference.npz"), **arrays)
    with open(os.path.join(HERE, "scipy_reference.json"), "w") as f:
        json.dump(described, f, indent=1, sort_keys=True)


if __name__ == "__main__":
    records(1)
    records(2)
    other()
    uniform()
    lone_record_variable("points_streaming.cdf", [1, 2, 3, 4], True)
    lone_record_variable("short_streaming.cdf", [1, 2, 3, 4, 5], True, True)
    aia_on_records("empty.cdf", [], True)
    reference()
