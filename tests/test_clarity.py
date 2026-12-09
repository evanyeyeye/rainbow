"""
Tests for the DataApex Clarity chromatogram (.prm) reader.

The fixtures in tests/inputs/clarity are real runs from four instruments,
anonymised in place (see tests/inputs/README_clarity.md):

- azure.prm: Clarity 8.6.1.69, Agilent 1100 DAD, two signals and spectra.
- beige.prm: Clarity 8.6.0.46, Agilent 1120 DAD and four Colibrick A/D
  inputs (a CAD detector), one at 100 Hz and three at 12.5 Hz.
- cerise.prm: Clarity 8.6.1.69, Agilent 1100 VWD at 3.434 Hz, whose PDA
  method slot holds a stale method from a different instrument (an 1120).
  cerise.cdf is Clarity's AIA export of it.
- denim.prm: Clarity 8.5.0.64, Agilent 1260 DAD; its PDA method slot holds
  an older revision of the method. denim.cdf is its AIA export.

Set RAINBOW_CLARITY_EXAMPLES to a folder of other .prm files, each
optionally beside its AIA export, to check those too.
"""
import datetime as dt
import glob
import gzip
import os
import shutil
import struct
import warnings

import numpy as np
import pytest

import rainbow as rb
from rainbow.dataapex import clarity

INPUTS = os.path.join("tests", "inputs", "clarity")
AZURE = os.path.join(INPUTS, "azure.prm")
BEIGE = os.path.join(INPUTS, "beige.prm")
CERISE = os.path.join(INPUTS, "cerise.prm")
DENIM = os.path.join(INPUTS, "denim.prm")
RUNS = (AZURE, BEIGE, CERISE, DENIM)


def _copy(tmp_path, source, name, edits=()):
    """A copy of a fixture, each ``(old, new)`` byte run replaced once."""
    data = open(source, "rb").read()
    for old, new in edits:
        assert len(old) == len(new) and data.count(old) >= 1
        data = data.replace(old, new)
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def _utf16(text):
    return text.encode("utf-16le")


# --------------------------------------------------------------------------
# The archive


def test_fields_decode_every_type():
    found = list(clarity.fields(AZURE))
    by_key = {}
    for f in found:
        by_key.setdefault(f.key, f)
    assert {f.type for f in found} == {1, 2, 3, 4, 5, 6}
    assert by_key["VialNumber"].value == 21
    assert by_key["InjVolume"].value == 0.005
    assert by_key["InstrumentName"].value == "HPLC1"
    assert isinstance(by_key["RAWData6"].value, (bytes, bytearray, memoryview))
    # Dates: Int64 Unix seconds (UTC) where the key says so, else an OLE
    # date in local time.
    assert by_key["Date1"].value.isoformat(timespec="seconds") \
        == "2025-02-06T09:22:23"
    assert by_key["Created@#$Int64$#@"].value.year == 2025


def test_cstrings_in_every_length_form():
    # Short names take a one-byte length and the XML a two-byte one.
    data = clarity.read_bytes(AZURE)
    forms = set()
    longest = ""
    for f in clarity.iter_fields(data):
        if f.type != 3:
            continue
        start = f.offset + 2 + len(f.key) + 3
        forms.add(1 if data[start] < 0xFF else 2)
        assert data[start:start + 3] != b"\xff\xff\xff"
        assert clarity.read_cstring(data, start - 3)[0] == f.value
        longest = max(longest, f.value, key=len)
    assert forms == {1, 2}
    # No run holds a string of 65535 characters or more, which MFC writes
    # with a four-byte length: the method XML three times over is one.
    text = longest * 3
    assert len(text) >= 0xFFFF
    encoded = (b"\xff\xfe\xff\xff\xff\xff" + struct.pack("<I", len(text))
               + _utf16(text))
    assert clarity.read_cstring(encoded + b"tail", 0) == (text, len(encoded))


def test_a_cstring_cut_short_is_not_read():
    data = clarity.read_bytes(AZURE)
    start = data.index(b"\xff\xfe\xff" + bytes([len("HPLC1")]) + _utf16("HPLC1"))
    assert clarity.read_cstring(data, start)[0] == "HPLC1"
    assert clarity.read_cstring(data[:start + 8], start)[0] is None
    assert clarity.read_cstring(b"\x00\x01\x02", 0) == (None, 0)


def test_compressed_contents_are_not_scanned():
    # A gzip block stored (level 0) keeps its bytes, so a field inside it
    # would be found if the scan did not step over the block.
    data = clarity.read_bytes(AZURE)
    vial = data[data.index(b"\x0aVialNumber\x01"):][:16]
    assert vial[-4:] == struct.pack("<i", 21)
    blob = gzip.compress((vial[:-4] + struct.pack("<i", 99)) * 4,
                         compresslevel=0)
    block = b"\x08RAWData6\x05" + struct.pack("<I", len(blob)) + blob
    vials = [f.value for f in clarity.iter_fields(data[:256] + block + vial)
             if f.key == "VialNumber"]
    assert vials == [21]


def test_not_a_clarity_file(tmp_path):
    path = tmp_path / "other.prm"
    path.write_bytes(b"PK\x03\x04" + open(AZURE, "rb").read()[4:4096])
    with pytest.raises(Exception, match="not a Clarity chromatogram"):
        rb.read(str(path))


# --------------------------------------------------------------------------
# Finding a run


def test_dispatches_on_the_extension():
    assert rb._detect_vendor(AZURE) == "dataapex"
    datadir = rb.read(AZURE)
    assert datadir.metadata["vendor"] == "DataApex"
    assert datadir.name == "azure.prm"


def test_a_renamed_file_is_known_by_its_magic(tmp_path):
    renamed = _copy(tmp_path, CERISE, "cerise.bak")
    assert rb._detect_vendor(renamed) == "dataapex"
    assert rb.read(renamed).metadata["vendor"] == "DataApex"
    assert rb.read(renamed, format="dataapex").metadata["vendor"] \
        == "DataApex"
    assert rb.read_metadata(renamed, format="DataApex")["datafiles"]


def test_a_sequence_and_other_files_are_not_runs(tmp_path):
    # A Clarity sequence shares the archive's magic.
    sequence = _copy(tmp_path, CERISE, "Run 5.seq")
    other = tmp_path / "notes.txt"
    other.write_text("nothing to parse here")
    for path in (sequence, str(other)):
        assert rb._detect_vendor(path) is None
        with pytest.raises(Exception, match="reads a file only as"):
            rb.read(path)


def test_a_prm_must_be_a_file(tmp_path):
    folder = tmp_path / "folder.prm"
    folder.mkdir()
    with pytest.raises(Exception, match="is not a file"):
        rb.read(str(folder))


# --------------------------------------------------------------------------
# Signals and spectra


def test_dad_signals():
    datadir = rb.read(AZURE)
    a = datadir.get_file("DAD: Signal A")
    assert a.detector == "UV"
    assert a.data.shape == (4495, 1)
    assert a.data.dtype == np.float64
    np.testing.assert_allclose(a.data[:2, 0], [17.131805419921875,
                                               18.28098297119140])
    np.testing.assert_allclose(a.data.sum(), 437910.894924, rtol=1e-9)
    np.testing.assert_allclose(a.data.max(), 333.7616882324219)
    assert a.ylabels.tolist() == [220.0]
    # 5 Hz, 300 points a minute: point i is at i / 300 minutes.
    np.testing.assert_allclose(a.xlabels, np.arange(4495) / 300)
    assert a.metadata == {"signal": "DAD: Signal A", "sampling_rate": 5.0,
                          "unit": "mAU", "wavelength": 220.0,
                          "bandwidth": 4.0, "reference_wavelength": None}
    np.testing.assert_allclose(a.extract_traces(220.0)[0], a.data[:, 0])

    b = datadir.get_file("dad: signal b")
    assert b.ylabels.tolist() == [254.0]
    np.testing.assert_allclose(b.data.sum(), 8962.427139, rtol=1e-9)
    assert {f.name for f in datadir.by_detector["UV"]} == \
        {"DAD: Signal A", "DAD: Signal B", "DAD: Spectrum"}


def test_spectra():
    datadir = rb.read(AZURE)
    spectrum = datadir.get_file("DAD: Spectrum")
    assert spectrum.detector == "UV"
    assert spectrum.data.shape == (4483, 106)
    np.testing.assert_array_equal(spectrum.ylabels, np.arange(190.0, 402.0, 2))
    # Spectrum j is j / SampleRate seconds in: the signals' own time axis.
    np.testing.assert_allclose(spectrum.xlabels, np.arange(4483) / 300)
    assert spectrum.metadata == {"signal": "DAD: Spectrum", "unit": "mAU",
                                 "sampling_rate": 5.0}
    np.testing.assert_allclose(spectrum.data[0, :2], [-6.880283355712891,
                                                      24.31201934814453])
    np.testing.assert_allclose(spectrum.data.sum(), 4655548.360157,
                               rtol=1e-9)
    # The spectra and the 220 nm signal are the same absorbance (Clarity
    # stores them from separate DAD channels, so not bit for bit).
    signal = datadir.get_file("DAD: Signal A").data[:4483, 0]
    trace = spectrum.extract_traces(220.0)[0]
    slope = np.polyfit(signal, trace, 1)[0]
    assert 0.98 < slope < 1.03


def test_ad_inputs_are_analog():
    datadir = rb.read(BEIGE)
    assert [f.name for f in datadir.datafiles] == ["DAD: Signal A"]
    assert [f.name for f in datadir.analog] == [
        "Colibrick - 1", "Colibrick - 2", "Colibrick - 3", "Colibrick - 4"]
    first, second = datadir.analog[:2]
    assert first.detector is None
    assert first.ylabels.tolist() == [""]
    assert first.metadata == {"signal": "Colibrick - 1",
                              "sampling_rate": 100.0, "unit": "mV"}
    assert first.data.shape == (108073, 1)
    np.testing.assert_allclose(first.xlabels[-1], 108072 / 6000)
    np.testing.assert_allclose(first.data.max(), 998.4313354492188)
    assert second.metadata["sampling_rate"] == 12.5
    assert second.data.shape == (13509, 1)
    np.testing.assert_allclose(second.xlabels[-1], 13508 / 750)
    # The DAD in the same run is in mAU, at its own rate.
    dad = datadir.get_file("DAD: Signal A")
    assert dad.metadata["unit"] == "mAU"
    assert dad.metadata["sampling_rate"] == 2.5
    assert dad.ylabels.tolist() == [250.0]


def test_a_vwd_signal():
    datadir = rb.read(CERISE)
    vwd = datadir.get_file("VWD: Signal A")
    assert vwd.detector == "UV"
    assert vwd.ylabels.tolist() == [260.0]
    assert vwd.data.shape == (6888, 1)
    # 206.04 points a minute, as the AIA export's 0.29124 s interval says.
    np.testing.assert_allclose(vwd.metadata["sampling_rate"], 3.434065934)
    np.testing.assert_allclose(vwd.xlabels[-1], 33.42490666666667)
    assert vwd.metadata["unit"] == "mAU"
    np.testing.assert_allclose(vwd.data.sum(), 283759.526721, rtol=1e-9)


def test_requested_files():
    datadir = rb.read(AZURE, requested_files=["dad: spectrum"])
    assert [f.name for f in datadir.datafiles] == ["DAD: Spectrum"]
    datadir = rb.read(BEIGE, requested_files=["Colibrick - 2"])
    assert datadir.datafiles == []
    assert [f.name for f in datadir.analog] == ["Colibrick - 2"]


def test_a_signal_without_a_rate_is_skipped(tmp_path):
    rate = b"\x08MinTicks\x02" + struct.pack("<d", 750.0)
    path = _copy(tmp_path, BEIGE, "norate.prm",
                 [(rate, rate[:-8] + struct.pack("<d", 0.0))])
    with pytest.warns(UserWarning, match="sampling rate"):
        datadir = rb.read(path)
    assert [f.name for f in datadir.analog] == ["Colibrick - 1"]


# --------------------------------------------------------------------------
# The AIA exports


@pytest.mark.parametrize("run", [CERISE, DENIM])
def test_matches_the_aia_export(run):
    netcdf = pytest.importorskip("scipy.io").netcdf_file
    with netcdf(run[:-4] + ".cdf", "r", mmap=False) as handle:
        name = handle.detector_name.decode("latin-1")
        values = handle.variables["ordinate_values"].data.copy()
        interval = float(
            handle.variables["actual_sampling_interval"].getValue())
        stamp = handle.injection_date_time_stamp.decode("latin-1")
        sample = handle.sample_name.decode("latin-1")
    datadir = rb.read(run)
    datafile = datadir.get_file(name)
    # The export is the run's signal, bit for bit, on the same time axis.
    np.testing.assert_array_equal(datafile.data[:, 0], values)
    np.testing.assert_allclose((datafile.xlabels[1] - datafile.xlabels[0])
                               * 60, interval, rtol=1e-6)
    # Clarity exports the time the acquisition ended (Date1) as the
    # injection time; rainbow's date is the start of acquisition instead.
    ended = next(field.value for field in clarity.fields(run)
                 if field.key == "Date1")
    assert abs(dt.datetime.strptime(stamp[:14], "%Y%m%d%H%M%S")
               - ended) <= dt.timedelta(seconds=1)
    assert datadir.metadata["sample_name"] == sample


def test_the_exported_signal_without_scipy():
    # What the AIA export holds, for when scipy is not installed.
    data = rb.read(DENIM).get_file("DAD: Signal A").data[:, 0]
    assert data.shape == (2046,)
    np.testing.assert_allclose(data[:2], [-0.36992132663726807,
                                          -0.37073343992233276])
    np.testing.assert_allclose(data.sum(), 28676.554049, rtol=1e-9)
    np.testing.assert_allclose(data.max(), 360.86090087890625)


# --------------------------------------------------------------------------
# Metadata


def test_metadata():
    metadata = rb.read(AZURE).metadata
    expected = {
        "vendor": "DataApex", "software": "Clarity 8.6.1.69",
        "instrument": "HPLC1", "operator": "Administrator",
        "date": "2025-02-06T09:07:21",
        "sample": "ELN0000-001_Col2_DEA_5IPA_EtOH_blank_T3",
        "sample_name": "ELN0000-001_Col2_DEA_5IPA_EtOH_blank_T3",
        "column": "Column 2",
        "method_description": "Demo NP method for compound X",
        "vialpos": "21", "injection_number": 1,
        "injection_volume": {"value": 5.0, "unit": "uL"},
        "sample_amount": 0.0, "dilution": 1.0,
        # The method's name, without its revision, date and folder.
        "acq_method": "Demo1_CPD-0001_NPChiral_MD3",
        "sequence": "ELN0000-001_250205_CPD-0001_Stability",
        "technique": "LC",
        "run_time": {"value": 15.0, "unit": "min"},
    }
    assert {key: metadata[key] for key in expected} == expected


def test_metadata_with_the_method_in_a_folder():
    metadata = rb.read(BEIGE).metadata
    assert metadata["software"] == "Clarity 8.6.0.46"
    assert metadata["instrument"] == "LC-2"
    assert metadata["acq_method"] == "Demo_CAD_18mins"
    assert metadata["sequence"] == "02Feb2022"
    assert metadata["sample"] == "SMP-001 01-ELN000-0125_02_202212_29"
    assert metadata["sample_name"] == "SMP-001 01-ELN000-01"
    assert metadata["injection_volume"] == {"value": 7.0, "unit": "uL"}
    # The method's own stop time is off; Clarity's acquisition stop holds.
    assert "pump_stop_time" not in metadata
    assert metadata["run_time"] == {"value": 18.0, "unit": "min"}


def test_metadata_from_clarity_8_5():
    metadata = rb.read(DENIM).metadata
    assert metadata["software"] == "Clarity 8.5.0.64"
    assert metadata["instrument"] == "HPLC4"
    assert metadata["date"] == "2021-05-25T12:36:42"
    assert metadata["acq_method"] == "Atlantis T3_Ch1_release"
    assert metadata["sequence"] == "XX release method 240521"
    assert metadata["injection_volume"] == {"value": 5.0, "unit": "uL"}
    # This run's vial is not in the file as a field of its own.
    assert "vialpos" not in metadata


def test_method_settings():
    metadata = rb.read(AZURE).metadata
    assert metadata["flow_rate"] == {"value": 1.0, "unit": "mL/min"}
    assert metadata["pump_stop_time"] == {"value": 15.0, "unit": "min"}
    assert metadata["method_injection_volume"] == {"value": 10.0,
                                                   "unit": "uL"}
    assert metadata["column_temperature"] == {"value": 30.0,
                                              "unit": "\u00b0C"}
    assert metadata["solvents"] == {"A": "0.1% DEA in Hexane",
                                    "B": "0.1% DEA in IPA"}
    assert metadata["gradient"] == [
        {"time": 0.0, "A": 95.0, "B": 5.0},
        {"time": 15.0, "A": 95.0, "B": 5.0, "C": 0.0, "D": 0.0}]
    assert metadata["modules"] == [
        {"name": "DAD", "model": "G1315A", "serial_no": "DE00000002",
         "firmware": "A.06.50 [003]", "manufacturer": "Agilent"},
        {"name": "Binary Pump", "model": "G1312B", "serial_no": "DE00000003",
         "firmware": "A.06.55 [004]", "manufacturer": "Agilent"},
        {"name": "HiP Sampler", "model": "G1367A", "serial_no": "DE00000004",
         "firmware": "A.07.02 [005]", "manufacturer": "Agilent"},
        {"name": "Column Comp.", "model": "G1316C", "serial_no": "DE00000001",
         "firmware": "A.07.02 [001]", "manufacturer": "Agilent"}]


def test_the_gradient_is_in_time_order():
    # The method's timetable holds its 0.5 min row after the 25 min one, in
    # the order it was entered.
    assert rb.read(CERISE).metadata["gradient"] == [
        {"time": 0.0, "A": 85.0, "B": 15.0},
        {"time": 0.5, "A": 85.0, "B": 15.0, "C": 0.0, "D": 0.0},
        {"time": 24.5, "A": 50.0, "B": 50.0, "C": 0.0, "D": 0.0},
        {"time": 25.0, "A": 5.0, "B": 95.0, "C": 0.0, "D": 0.0},
        {"time": 28.0, "A": 5.0, "B": 95.0, "C": 0.0, "D": 0.0},
        {"time": 28.5, "A": 85.0, "B": 15.0, "C": 0.0, "D": 0.0},
        {"time": 33.5, "A": 85.0, "B": 15.0, "C": 0.0, "D": 0.0}]


@pytest.mark.parametrize("run, slots, package, flow, stop, models", [
    # The stale copy is a method for another instrument, an 1120.
    (CERISE, [0, 1, 0, 0, 0, 0, 0, 1, 1], "AGILENT_1100_1200", 1.0, 33.5,
     ["G1312A", "G1329A", "G1316A", "G1314A"]),
    # The stale copy is an older revision of the same method.
    (DENIM, [0, 1] + [0] * 10, "AGILENT_1100_1200", 1.0, 55.0,
     ["G1312B", "G1329B", "G1316A", "G4212B"]),
])
def test_the_method_most_slots_hold(run, slots, package, flow, stop, models):
    fields = list(clarity.fields(run))
    texts = clarity.method_xmls(fields)
    assert len(texts) == 2
    assert [texts.index(f.value) for f in fields
            if f.key == "m_sMethodXML"] == slots
    root = clarity.parse_method(texts[0])
    assert clarity._text(root, "PackageID") == package
    # The DAD/VWD section was escaped XML, and is now part of the tree.
    assert next(clarity._iter_named(root, "PumpMethod"), None) is not None
    metadata = rb.read(run).metadata
    assert metadata["flow_rate"] == {"value": flow, "unit": "mL/min"}
    assert metadata["pump_stop_time"] == {"value": stop, "unit": "min"}
    assert [module["model"] for module in metadata["modules"]] == models
    stale = clarity.method_metadata(clarity.parse_method(texts[1]))
    assert stale["gradient"] != metadata["gradient"]
    assert clarity.parse_method("<unclosed>") is None


def test_audit_trail():
    records = clarity.audit_trail(clarity.fields(AZURE))
    messages = [record["m_sMsg"] for record in records]
    assert messages[0].startswith("Method 'C:\\Clarity\\DataFiles\\")
    acquired = next(r for r in records if r["m_sMsg"].startswith("Acquired"))
    assert acquired["m_sMsg"].startswith("Acquired Vial: #21 (21), Inj: 1")
    assert acquired["Chann"] == "HPLC1"
    assert acquired["Info"] == "Clarity 8.6.1.69 FULL, SN: 000-000000"
    assert messages[-1].startswith("Save File ")


def test_a_run_without_its_acquisition_record(tmp_path):
    path = _copy(tmp_path, DENIM, "unacquired.prm",
                 [(_utf16("Acquired Vial"), _utf16("Archived Vial"))])
    metadata = rb.read(path).metadata
    # The first Analyst in the file stands; the sequence was only there.
    assert metadata["operator"] == "Administrator"
    assert "sequence" not in metadata
    assert metadata["instrument"] == "HPLC4"


def test_an_empty_method_file_name_is_passed_over():
    # Clarity 8.5 can leave the first MethodFileName empty.
    fields = list(clarity.fields(DENIM))
    first = next(f for f in fields if f.key == "MethodFileName")
    fields.insert(fields.index(first), first._replace(value=""))
    metadata = clarity.parse_metadata(fields)
    assert metadata["acq_method"] == "Atlantis T3_Ch1_release"


def test_read_metadata_names_without_reading_data():
    for run in RUNS:
        found = rb.read_metadata(run)
        datadir = rb.read(run)
        assert found["datafiles"] == [
            f.name for f in datadir.datafiles + datadir.analog
            if f.name != "DAD: Spectrum"] + [
            f.name for f in datadir.datafiles if f.name == "DAD: Spectrum"]
        assert found["metadata"] == datadir.metadata


def test_every_run_reads_cleanly():
    for run in RUNS:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            datadir = rb.read(run)
        for datafile in datadir.datafiles + datadir.analog:
            assert datafile.xlabels.size == datafile.data.shape[0], run
            assert np.isfinite(datafile.data).all(), run


def test_peaks_warn():
    with pytest.warns(UserWarning, match="integrated peaks"):
        datadir = rb.read(CERISE, peaks=True)
    assert datadir.peaks == []


def test_asm_export():
    with warnings.catch_warnings():
        # Clarity records local time with no offset, as most vendors do.
        warnings.filterwarnings("ignore", message=".*no UTC offset")
        document = rb.read(AZURE).to_asm()
    text = repr(document)
    assert "liquid chromatography" in text
    # The modules are Agilent's, whatever wrote the file.
    assert "'product manufacturer': 'Agilent'" in text
    assert "DataApex" not in text


# --------------------------------------------------------------------------
# Other real files, when provided

_EXAMPLES = os.environ.get("RAINBOW_CLARITY_EXAMPLES")


@pytest.mark.skipif(not _EXAMPLES, reason="RAINBOW_CLARITY_EXAMPLES not set")
def test_other_prm_files():
    paths = sorted(glob.glob(os.path.join(_EXAMPLES, "**", "*.prm"),
                             recursive=True))
    assert paths
    exports = _exports_by_source(_EXAMPLES)
    for path in paths:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            datadir = rb.read(path)
        assert datadir.datafiles or datadir.analog, path
        for datafile in datadir.datafiles + datadir.analog:
            assert datafile.xlabels.size == datafile.data.shape[0], path
        assert rb.read_metadata(path)["metadata"] == datadir.metadata, path
        signals = {datafile.metadata["signal"]: datafile
                   for datafile in datadir.datafiles + datadir.analog}
        for name, values, interval in exports.get(
                os.path.basename(path).lower(), ()):
            assert name in signals, (path, name)
            datafile = signals[name]
            np.testing.assert_array_equal(datafile.data[:, 0], values,
                                          err_msg=path)
            np.testing.assert_allclose(
                (datafile.xlabels[1] - datafile.xlabels[0]) * 60, interval,
                rtol=1e-6, err_msg=path)


def _exports_by_source(folder):
    """Every AIA export under ``folder``, keyed by the .prm it was written
    from: ``(detector name, values, sampling interval in s)`` each."""
    cdfs = glob.glob(os.path.join(folder, "**", "*.cdf"), recursive=True)
    if not cdfs:
        return {}
    netcdf = pytest.importorskip("scipy.io").netcdf_file
    exports = {}
    for cdf in cdfs:
        with netcdf(cdf, "r", mmap=False) as handle:
            source = handle.source_file_reference.decode("latin-1")
            name = handle.detector_name.decode("latin-1")
            values = handle.variables["ordinate_values"].data.copy()
            interval = float(
                handle.variables["actual_sampling_interval"].getValue())
        source = source.replace("\\", "/").rsplit("/", 1)[-1].lower()
        exports.setdefault(source, []).append((name, values, interval))
    return exports
