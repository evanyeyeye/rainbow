"""
Tests for the AIA (ANDI) chromatography reader and its netCDF-3 decoder.

- tests/inputs/chromeleon/ivory.cdf: Chromeleon 7.3's AIA export of a
  Vanquish CAD channel, with its peak table (anonymised, see
  tests/inputs/README_chromeleon.md).
- tests/inputs/clarity/cerise.cdf and denim.cdf: Clarity's AIA exports of
  cerise.prm and denim.prm, whose signals the .prm reader decodes on its own,
  so the two readers check each other.
- tests/inputs/aia: small netCDF files, and what scipy reads from the
  exports above, written by tests/inputs/aia/make_fixtures.py so the suite
  needs no scipy of its own.
"""
import json
import os
import shutil

import numpy as np
import pytest

import rainbow as rb
from rainbow import aia

IVORY = os.path.join("tests", "inputs", "chromeleon", "ivory.cdf")
CLARITY = os.path.join("tests", "inputs", "clarity")
CERISE = os.path.join(CLARITY, "cerise.cdf")
DENIM = os.path.join(CLARITY, "denim.cdf")
FILES = (IVORY, CERISE, DENIM)
FIXTURES = os.path.join("tests", "inputs", "aia")


def _fixture(name):
    return os.path.join(FIXTURES, name)


def _reference():
    with open(_fixture("scipy_reference.json")) as f:
        described = json.load(f)
    return described, np.load(_fixture("scipy_reference.npz"))


@pytest.mark.parametrize("path", FILES)
def test_netcdf_matches_scipy(path):
    """Every variable and attribute decodes as scipy's reader decodes it
    (as make_fixtures.py recorded it)."""
    described, arrays = _reference()
    theirs = described[os.path.basename(path)]
    ours = aia.read_netcdf(path)
    assert set(ours.variables) == set(theirs["variables"])
    for name in theirs["variables"]:
        if name in theirs["text_variables"]:
            continue
        np.testing.assert_array_equal(
            np.asarray(ours.variables[name]),
            arrays[f"{os.path.basename(path)}/{name}"], err_msg=name)
    for name, value in theirs["attributes"].items():
        if isinstance(value, str):
            assert ours.attributes[name] == value, name
        else:
            np.testing.assert_array_equal(ours.attributes[name], value)
    assert ours.dimensions == theirs["dimensions"]


def test_netcdf_record_variables():
    """Record variables (on the unlimited dimension) are de-interleaved,
    and a 64-bit-offset file reads like a classic one."""
    for version in (1, 2):
        cdf = aia.read_netcdf(_fixture(f"records{version}.cdf"))
        assert cdf.version == version
        np.testing.assert_array_equal(cdf.variables["a"], np.arange(5))
        np.testing.assert_array_equal(cdf.variables["b"],
                                      np.arange(10).reshape(5, 2) / 4)
        np.testing.assert_array_equal(cdf.variables["c"], [7, 9])
        assert cdf.attributes["title"] == "records"


def test_netcdf_streaming_record_count():
    """A file whose record count was left as 'streaming' has its records
    counted from the file's size, not read as none."""
    datafile = rb.read(_fixture("points_streaming.cdf")).datafiles[0]
    np.testing.assert_array_equal(datafile.data.reshape(-1), [1, 2, 3, 4])
    np.testing.assert_allclose(datafile.xlabels,
                               np.arange(4) * 0.5 / 60)


def test_netcdf_streaming_lone_record_variable_is_packed():
    """A lone record variable's records are packed, not padded to 4 bytes:
    five 2-byte points are five records, not two and a half."""
    cdf = aia.read_netcdf(_fixture("short_streaming.cdf"))
    np.testing.assert_array_equal(cdf.variables["ordinate_values"],
                                  [1, 2, 3, 4, 5])


def test_a_run_of_no_points_reads_empty():
    """An export of no points, with each point's time stated, reads as an
    empty signal rather than failing."""
    datafile = rb.read(_fixture("empty.cdf")).datafiles[0]
    assert datafile.data.size == 0
    assert datafile.xlabels.size == 0


def test_netcdf_rejects_other_files(tmp_path):
    path = tmp_path / "not.cdf"
    path.write_bytes(b"CDF\x05" + bytes(32))
    with pytest.raises(Exception, match="netCDF-3"):
        aia.read_netcdf(str(path))
    assert not aia.is_netcdf(str(path))
    assert aia.is_netcdf(IVORY)


def test_chromeleon_cad():
    datadir = rb.read(IVORY)
    assert [f.name for f in datadir.datafiles] == ["CAD_1"]
    assert datadir.detectors == {"CAD"}
    cad = datadir.datafiles[0]
    assert cad.data.shape == (3601, 1)
    assert cad.ylabels.tolist() == [""]
    # Chromeleon writes each point's retention time, in seconds.
    assert cad.xlabels[0] == 0 and cad.xlabels[-1] == pytest.approx(6.0)
    # Each point's stated time is a float32 rounding of the 0.1 s grid, so
    # the grid itself is the axis.
    np.testing.assert_allclose(cad.xlabels, np.arange(3601) * 0.1 / 60,
                               rtol=0, atol=1e-12)
    stated = aia.read_netcdf(IVORY).variables["raw_data_retention"]
    np.testing.assert_allclose(cad.xlabels * 60, stated, rtol=0, atol=1e-4)
    assert cad.metadata == {"signal": "CAD_1", "unit": "pA",
                            "sampling_rate": 10.0}
    np.testing.assert_allclose(cad.data[:3, 0],
                               [-0.553324, -0.562984, -0.578112], rtol=1e-6)
    assert datadir.metadata == {
        "format": "AIA",
        "vendor": "Thermo Fisher Scientific",
        "sample_name": "SST_Sample_Anonymised1",
        "sample": "SST_Sample_Anonymised1",
        "sample_type": "SAMPLE",
        "experiment_title": "SST_Sample_Anonymised1",
        "date": "2026-10-29T13:53:54+00:00",
        "export_date": "2026-10-29T13:53:54+00:00",
        "injection_volume": {"value": 0.5, "unit": "uL"},
        "sample_amount": 1.0,
        "run_time": {"value": 6.0, "unit": "min"},
    }
    assert rb.read_metadata(IVORY) == {"datafiles": ["CAD_1"],
                                      "metadata": datadir.metadata}


def test_chromeleon_peaks():
    datadir = rb.read(IVORY, peaks=True)
    group, = datadir.peaks
    assert group["signal"] == "CAD_1" and group["detector"] == "CAD"
    assert group["metadata"]["unit"] == "pA"
    peaks = group["peaks"]
    # Retention times come in seconds and are returned in minutes.
    assert [p["retention_time"] for p in peaks] == pytest.approx(
        [7.3 / 60, 116.5 / 60, 252.1 / 60, 270.3 / 60])
    assert [p["area"] for p in peaks] == pytest.approx(
        [3.4279149, 12.726412, 1.0068471, 2.0771892])
    assert peaks[1]["height"] == pytest.approx(8.849885)
    assert peaks[1]["height_unit"] == "pA"
    assert peaks[1]["baseline_start_time"] == pytest.approx(115.0 / 60)
    assert peaks[1]["baseline_end_time"] == pytest.approx(119.0 / 60)
    assert peaks[1]["baseline_start_code"] == "B"
    assert [p["index"] for p in peaks] == [1, 2, 3, 4]
    # Without the flag, no peaks attribute is set.
    assert not hasattr(rb.read(IVORY), "peaks")


@pytest.mark.parametrize("name", ["cerise", "denim"])
def test_clarity_export_matches_prm(name):
    """Clarity's AIA export holds the .prm's signal bit for bit, on the
    same time axis."""
    exported = rb.read(os.path.join(CLARITY, name + ".cdf"))
    native = rb.read(os.path.join(CLARITY, name + ".prm"))
    signal = exported.datafiles[0]
    assert signal.detector == "UV"
    assert signal.metadata["unit"] == "mAU"
    prm = {f.metadata["signal"]: f
           for f in native.datafiles + native.analog}[signal.name]
    np.testing.assert_array_equal(signal.data[:, 0], prm.data[:, 0])
    np.testing.assert_allclose(signal.xlabels, prm.xlabels, rtol=1e-6,
                               atol=1e-9)
    assert signal.metadata["sampling_rate"] == pytest.approx(
        prm.metadata["sampling_rate"], rel=1e-6)
    # Clarity writes the volume in millilitres without saying so, so the
    # number is kept as written and given no unit.
    assert "injection_volume" not in exported.metadata
    assert exported.metadata["sample_injection_volume"] == pytest.approx(
        native.metadata["injection_volume"]["value"] / 1000)
    # "-" is Clarity's empty field.
    assert "vendor" not in exported.metadata


def test_clarity_peaks_have_start_and_end():
    group, = rb.read(CERISE, peaks=True).peaks
    first = group["peaks"][0]
    assert first["start_time"] == pytest.approx(66.3936 / 60)
    assert first["end_time"] == pytest.approx(117.936 / 60)
    assert first["area_percent"] == pytest.approx(0.2976932)


def test_detection_and_format(tmp_path):
    assert rb._detect_vendor(IVORY) == "aia"
    renamed = str(tmp_path / "export")
    shutil.copy(IVORY, renamed)
    assert rb._detect_vendor(renamed) == "aia"
    assert rb.read(renamed, format="aia").datafiles[0].name == "CAD_1"


def test_requested_files():
    assert rb.read(IVORY, requested_files=["cad_1"]).datafiles
    assert not rb.read(IVORY, requested_files=["UV_VIS_1"]).datafiles


@pytest.mark.parametrize("name, unit, detector, wavelength", [
    ("UV_VIS_1", "mAU", "UV", None),
    ("UV_VIS_2 254nm", "mAU", "UV", 254.0),
    ("PDA Ch1 254nm@4.8nm", "AU", "UV", 254.0),
    ("DAD1 A, Sig=210,4 Ref=off", "mAU", "UV", 210.0),
    ("VWD: Signal A", "mAU", "UV", None),
    ("CAD_1", "pA", "CAD", None),
    ("Corona Veo", "pA", "CAD", None),
    ("ELSD", "LSU", "ELSD", None),
    ("FLD_1", "EU", "FLD", None),
    ("RID", "nRIU", "RID", None),
    ("FID", "pA", "FID", None),
    ("Channel 1", "mAU", "UV", None),
    ("Pressure", "bar", None, None),
])
def test_detector_from_name(name, unit, detector, wavelength):
    assert aia._detector(name, unit) == detector
    assert aia._wavelength(name) == wavelength


def test_timestamp():
    assert aia._timestamp("20261029135354+0000") == \
        "2026-10-29T13:53:54+00:00"
    assert aia._timestamp("20210525133143-0500") == \
        "2021-05-25T13:31:43-05:00"
    assert aia._timestamp("20210525133143") == "2021-05-25T13:31:43"
    assert aia._timestamp("yesterday") is None


def test_not_an_aia_file():
    with pytest.raises(Exception, match="not an AIA"):
        rb.read(_fixture("other.cdf"))


def test_uniform_sampling_without_retention_times():
    """A file that states only the sampling interval and delay (as the AIA
    standard allows) gets its time axis from them."""
    path = _fixture("uniform.cdf")
    datafile = rb.read(path).datafiles[0]
    np.testing.assert_allclose(datafile.xlabels,
                               [0.1, 0.1 + 0.5 / 60, 0.1 + 1 / 60, 0.125])
    assert datafile.detector == "UV"
    assert datafile.metadata["sampling_rate"] == 2.0
