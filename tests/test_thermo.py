"""
Tests for the Thermo readers: Finnigan .raw (MS) and Chromeleon backups
(.cmbx).

- tests/inputs/chromeleon/ivory.raw: the MS data of a Vanquish run with an
  ISQ EC single quadrupole, as Chromeleon 7.3 exported it (format version
  66, ESI positive full scan, m/z 100-1000, centroids). ivory.cdf beside it
  is the same injection's CAD channel (see test_aia.py). Anonymised: see
  tests/inputs/README_chromeleon.md.

- tests/inputs/chromeleon/jade.cmbx: a Chromeleon backup of one injection
  of another such run, holding its seven channels (CAD_1 and the CAD's
  background current, two pump pressures, three temperatures) as the real
  backup holds them, byte for byte, with their real records, in a sequence
  and injection written for the test. jade.cdf is the same injection's CAD
  channel as Chromeleon's AIA export, anonymised.

The real backups name clients, so they are not bundled; the other parts of
the backup reader are tested on backups built here with the same structure.
Set RAINBOW_CHROMELEON_EXAMPLES to a folder of real Chromeleon files (.cmbx,
Thermo .raw, .cdf) to check those too.
"""
import glob
import io
import lzma
import os
import shutil
import struct
import uuid
import warnings
import zipfile

import numpy as np
import pytest

import rainbow as rb
from rainbow.thermo import chromeleon, finnigan

INPUTS = os.path.join("tests", "inputs", "chromeleon")
IVORY = os.path.join(INPUTS, "ivory.raw")
IVORY_CDF = os.path.join(INPUTS, "ivory.cdf")
JADE = os.path.join(INPUTS, "jade.cmbx")
JADE_CDF = os.path.join(INPUTS, "jade.cdf")

# Where the version and the first scan index entry are, in ivory.raw.
_VERSION_OFFSET = 0x24


def _copy(tmp_path, name="run.raw", edits=()):
    """A copy of ivory.raw with ``(offset, bytes)`` edits applied."""
    path = str(tmp_path / name)
    shutil.copy(IVORY, path)
    with open(path, "r+b") as f:
        for offset, data in edits:
            f.seek(offset)
            f.write(data)
    return path


def _layout():
    """ivory.raw's controller table, run header and scan index."""
    with open(IVORY, "rb") as f:
        data = f.read()
    raw = finnigan._Bytes(data)
    _, data_address, controllers = finnigan._file_info(raw, len(data))
    header = finnigan._run_header(raw, controllers[0][2], len(data))
    index = finnigan._scan_index(raw, header, len(data))
    return raw, data_address, controllers, header, index


# Thermo .raw ---------------------------------------------------------------

def test_detection(tmp_path):
    assert finnigan.is_finnigan(IVORY)
    assert rb._detect_vendor(IVORY) == "thermo"
    # A Waters .raw is a folder, and still read as Waters.
    assert rb._detect_vendor(os.path.join("tests", "inputs", "blue.raw")) \
        == "waters"
    renamed = _copy(tmp_path, "run")
    assert rb._detect_vendor(renamed) == "thermo"
    assert rb.read(renamed).datafiles[0].name == "MS"
    assert rb.read(IVORY, format="thermo").datafiles[0].name == "MS"


def test_read_ms():
    datadir = rb.read(IVORY)
    assert [f.name for f in datadir.datafiles] == ["MS"]
    assert datadir.detectors == {"MS"}
    ms = datadir.datafiles[0]
    assert ms.data.shape == (717, 901)
    assert ms.data.dtype == np.float64
    assert ms.xlabels[0] == pytest.approx(0.01038)
    assert ms.xlabels[-1] == pytest.approx(5.977045)
    assert ms.ylabels[0] == 100 and ms.ylabels[-1] == 1000
    assert ms.metadata == {
        "polarity": "+", "scan_mode": "centroid", "ms_order": 1,
        "scan_type": "Full", "ionization": "ESI",
        "mass_ranges": [[100.0, 1000.0]], "name": "Positive",
        "acquisition_mode": "Scan", "unit": "counts"}


def test_scans_match_the_index():
    """Binning sums each scan, so every row is its scan's total ion current
    as the index states it, and the largest pair is the base peak."""
    _, _, _, _, index = _layout()
    ms = rb.read(IVORY).datafiles[0]
    np.testing.assert_allclose(ms.data.sum(axis=1), index["tic"], rtol=1e-9)
    np.testing.assert_array_equal(ms.xlabels, index["time"])
    recorded = rb.read(IVORY, bin_width="recorded").datafiles[0]
    for i in (0, 1, 358, 716):
        mz, intensity = recorded.scan(i)
        assert intensity.sum() == pytest.approx(index["tic"][i], rel=1e-9)
        assert intensity.max() == np.float32(index["base_intensity"][i])
        assert mz[intensity.argmax()] == np.float32(index["base_mz"][i])
        assert np.all(np.diff(mz) > 0)
        assert mz.min() >= index["low_mz"][i]


def test_metadata():
    expected = {
        "vendor": "Thermo Fisher Scientific",
        "format": "Finnigan",
        "file_version": 66,
        "date": "2026-10-29T13:53:03.615000",
        "source_file": "C:\\ProgramData\\Dionex\\Chromeleon\\DataVaults\\"
                       "ChromeleonLocal\\RawFiles\\2026\\10\\29\\"
                       "135303490.raw",
        "instrument": "LABPC00001_Vanquish_ISQEC",
        "instrument_model": "ISQ EC",
        "instrument_serial": "0000000",
        "instrument_software": "7.2.10.5",
        "mz_range": [100.0, pytest.approx(999.978197)],
        "run_time": {"value": pytest.approx(5.977045), "unit": "min"},
    }
    assert rb.read(IVORY).metadata == expected
    assert rb.read_metadata(IVORY) == {"datafiles": ["MS"],
                                       "metadata": expected}


def test_bin_width():
    coarse = rb.read(IVORY, bin_width=10).datafiles[0]
    nominal = rb.read(IVORY).datafiles[0]
    assert coarse.data.shape == (717, 91)
    np.testing.assert_allclose(coarse.data.sum(axis=1),
                               nominal.data.sum(axis=1), rtol=1e-12)
    fine = rb.read(IVORY, bin_width=0.1, display_precision=1).datafiles[0]
    assert fine.ylabels[1] - fine.ylabels[0] == pytest.approx(0.1)


def test_recorded_is_per_scan():
    """Calibrated float32 m/z have no lattice, so 'recorded' keeps each
    scan's centroids rather than a column for each distinct m/z."""
    ms = rb.read(IVORY, bin_width="recorded").datafiles[0]
    assert isinstance(ms, finnigan.PerScanDataFile)
    assert ms.pair_counts.size == 717
    assert ms.pair_counts[:3].tolist() == [419, 603, 692]
    assert ms.mz.size == ms.pair_counts.sum() == 713081
    with pytest.raises(AttributeError, match="Thermo"):
        ms.data
    assert "mz_spacing" not in ms.metadata


def test_mz_resolution_reports_no_grid():
    assert rb.mz_resolution(IVORY) == {}


def test_requested_files():
    assert rb.read(IVORY, requested_files=["ms"]).datafiles
    assert not rb.read(IVORY, requested_files=["MS 1 +"]).datafiles


def test_peaks_warns():
    with pytest.warns(UserWarning, match="no integrated peaks"):
        datadir = rb.read(IVORY, peaks=True)
    assert datadir.peaks == []


def test_unsupported_version(tmp_path):
    path = _copy(tmp_path, edits=[(_VERSION_OFFSET, struct.pack("<I", 57))])
    with pytest.raises(Exception, match="format version 57"):
        rb.read(path)


def test_other_controllers_are_skipped(tmp_path):
    """A UV, PDA or analog controller is named and skipped, not misread."""
    raw, _, controllers, _, _ = _layout()
    data = raw.data
    # The controller table follows the date; find its first entry.
    offset = data.find(struct.pack("<iiQ", 0, 0, controllers[0][2]))
    path = _copy(tmp_path, edits=[(offset, struct.pack("<i", 4))])
    with pytest.warns(UserWarning, match="UV controller data"):
        datadir = rb.read(path)
    assert datadir.datafiles == []


def test_unknown_packet_type_is_skipped(tmp_path):
    _, _, _, header, index = _layout()
    stride = index.dtype.itemsize
    edits = [(header["scan_index"] + i * stride + 16, struct.pack("<I", 14))
             for i in range(index.size)]
    path = _copy(tmp_path, edits=edits)
    with pytest.warns(UserWarning, match="packet type 14"):
        datadir = rb.read(path)
    assert datadir.datafiles == []


def test_not_a_thermo_file(tmp_path):
    path = tmp_path / "x.raw"
    path.write_bytes(b"\x01\xa1" + bytes(64))
    with pytest.raises(Exception):
        rb.thermo.read(str(path))


# Chromeleon backups --------------------------------------------------------

def _varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(number, value):
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _enum(name):
    return _field(3, name)


def _guid(value):
    raw = value.bytes_le
    return (_varint(1 << 3 | 1) + raw[:8] + _varint(2 << 3 | 1) + raw[8:])


def _lzma2(data):
    return lzma.compress(data, format=lzma.FORMAT_RAW, filters=[
        {"id": lzma.FILTER_LZMA2, "dict_size": 1 << 20}])


def _diac(data):
    stream = _lzma2(data)
    return (b"DIAC" + struct.pack("<III", 0x10010, len(stream) + 1,
                                  len(data)) + b"\x08" + stream)


def _cpxm(data):
    return b"CpXm" + struct.pack("<HH", 8, 1) + b"\x10" + _lzma2(data)


def _cpau(data):
    stream = _lzma2(data)
    return (b"CpAu" + struct.pack("<HHIII", 0x14, 2, 0x8080, len(data), 1)
            + b"\x10" + stream)


_METHOD = b"""<CmData><Method type="Method">
<Children>
 <Item type="StageNode"><StageName value="InstrumentSetup" /><Children>
  <Item type="TimeStepNode"><Time type="MethodTime"><InternalValue
    value="-Infinity" /></Time><Children>
   <Item type="PropertyStepNode"><NodeType value="PropertyStep" />
    <SymbolPath value="ColumnComp.CC.Temperature.Nominal" />
    <Value value="40.00 [\xc2\xb0C]" /></Item>
  </Children></Item>
 </Children></Item>
 <Item type="StageNode"><StageName value="Run" /><Children>
  <Item type="TimeStepNode"><Time type="MethodTime"><InternalValue
    value="0.00000000000000000E+000" /></Time><Children>
   <Item type="PropertyStepNode"><NodeType value="PropertyStep" />
    <SymbolPath value="Pump.Flow.Nominal" />
    <Value value="0.500 [ml/min]" /></Item>
   <Item type="CommandStepNode"><NodeType value="CommandStep" />
    <SymbolPath value="CAD.CAD_1.AcqOn" /><Value value="" /></Item>
  </Children></Item>
  <Item type="TimeStepNode"><Time type="MethodTime"><InternalValue
    value="5.00000000000000000E+000" /></Time><Children>
   <Item type="PropertyStepNode"><NodeType value="PropertyStep" />
    <SymbolPath value="Pump.%B.Value" /><Value value="95.0 [%]" /></Item>
  </Children></Item>
 </Children></Item>
</Children>
<SymbolTable><Symbols System="LC1">
 <Device Name="Pump" Description="Vanquish Pump" />
 <Device Name="CAD" Description="Vanquish CAD" />
</Symbols></SymbolTable>
</Method></CmData>"""


def _audit(times):
    items = "".join(
        f'<Item type="AuditTrailMessage"><Level value="Normal" />'
        f'<Category value="Command" /><Time value="{t}" />'
        f'<Message value="Message {i}" /><Device value="Pump" /></Item>'
        for i, t in enumerate(times))
    return f"<CmData><Messages>{items}</Messages></CmData>".encode()


def _backup(path, extra_raw=False):
    """Writes a Chromeleon backup with one sequence, one injection, one
    instrument method and the injection's audit trail."""
    sequence_id, injection_id, method_id = (uuid.uuid4() for _ in range(3))

    def header(kind, own, parent):
        return _field(18, _field(3, _enum(kind)) + _field(4, _enum(
            "GeneralChild")) + _field(5, _guid(own)) + _field(
            6, _guid(parent)) + _field(8, 100) + _field(18, 1))

    sequence = _field(19, _field(21, _field(2, "LC1") + _field(
        3, "labpc") + _field(4, "CAD_1")) + _field(27, _field(
        1, "7.3.1.6889")) + _field(28, "Demo sequence") + _field(
        15, _diac(b"<CmData />")))
    injection = _field(19, _field(19, _field(3, _enum("Unknown")) + _field(
        4, _enum("Finished")) + _field(5, "RA1") + _field(
        7, _field(1, "2026-01-02T03:04:05.0000000+00:00"))) + _field(
        28, "Sample 1") + _field(40, _field(1, 1) + _field(2, _field(
            2, _enum("RelativeUrl")) + _field(5, "Method A"))))
    method = _field(19, _field(11, _field(1, "LC1") + _field(
        2, "labpc") + _field(3, _cpxm(_METHOD))) + _field(
        27, _field(1, "7.3.1.6889")) + _field(28, "Method A"))
    cmd = (header("Sequence", sequence_id, uuid.UUID(int=0))
           + header("Injection", injection_id, sequence_id)
           + header("InstrumentMethod", method_id, sequence_id)
           + sequence + injection + method)
    audit = _cpau(_audit(["2026-01-02T03:04:05+00:00"])) + _cpau(
        _audit(["2026-01-02T03:05:00+00:00", "2026-01-02T03:06:00+00:00"]))
    extra = ('<ChromeleonElement Id="5" Name="CAD_1" ItemType='
             '"Dionex.Chromeleon.Data.Channel" RawDataFilename="3_1.raw" />'
             if extra_raw else "")
    xml = (
        '\ufeff<?xml version="1.0" encoding="UTF-8"?><ChromeleonHeader '
        'Description="" CreationDate="133663113454921206" ItemCount="1" '
        'GeneratorVersion="7.3.1.6889" ContainerVersion="2.0">'
        '<ChromeleonElement Id="1" Name="Demo sequence" '
        'Url="chrom://labpc/Vault/Demo sequence.seq" '
        'ItemType="Dionex.Chromeleon.Data.Sequence" Filename="seq.cmd">'
        '<ChromeleonElement Id="2" Name="Sample 1" '
        'Url="chrom://labpc/Vault/Demo sequence.seq/1.smp" '
        'ItemType="Dionex.Chromeleon.Data.Injection" InjectionType="Unknown">'
        '<ChromeleonElement Id="3" Name="Audit" '
        'ItemType="Dionex.Chromeleon.Data.AuditTrail" '
        'RawDataFilename="2_1.raw" />' + extra +
        '</ChromeleonElement>'
        '<ChromeleonElement Id="4" Name="Method A" '
        'ItemType="Dionex.Chromeleon.Data.InstrumentMethod" />'
        '</ChromeleonElement></ChromeleonHeader>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("seq.cmd", cmd)
        archive.writestr("2_1.raw", audit)
        if extra_raw:
            archive.writestr("3_1.raw", b"\x00" * 16)
        archive.writestr("header.xml", xml.encode("utf-8"))
    return path


def test_backup(tmp_path):
    path = _backup(str(tmp_path / "demo.cmbx"))
    assert chromeleon.is_cmbx(path)
    assert rb._detect_vendor(path) == "thermo"
    backup = chromeleon.read(path)
    assert backup["chromeleon_version"] == "7.3.1.6889"
    assert backup["created"].startswith("2024-07-24T16:15:45")
    sequence, = backup["sequences"]
    assert sequence["name"] == "Demo sequence"
    assert sequence["url"] == "chrom://labpc/Vault/Demo sequence.seq"
    assert sequence["instrument"] == "LC1"
    assert sequence["controller"] == "labpc"
    assert sequence["channel"] == "CAD_1"
    injection, = sequence["injections"]
    assert {k: v for k, v in injection.items() if k != "audit_trail"} == {
        "name": "Sample 1", "type": "Unknown", "status": "Finished",
        "position": "RA1", "inject_time": "2026-01-02T03:04:05.0000000+00:00",
        "instrument_method": "Method A",
        "url": "chrom://labpc/Vault/Demo sequence.seq/1.smp"}
    # Both audit blocks are read, in order.
    assert [m["time"] for m in injection["audit_trail"]] == [
        "2026-01-02T03:04:05+00:00", "2026-01-02T03:05:00+00:00",
        "2026-01-02T03:06:00+00:00"]
    assert injection["audit_trail"][0] == {
        "time": "2026-01-02T03:04:05+00:00", "level": "Normal",
        "category": "Command", "message": "Message 0", "device": "Pump"}
    method, = sequence["instrument_methods"]
    assert method["name"] == "Method A" and method["instrument"] == "LC1"
    assert method["devices"] == [
        {"name": "Pump", "description": "Vanquish Pump"},
        {"name": "CAD", "description": "Vanquish CAD"}]
    assert method["steps"] == [
        {"stage": "InstrumentSetup", "time": None, "kind": "property",
         "symbol": "ColumnComp.CC.Temperature.Nominal",
         "value": "40.00 [\u00b0C]"},
        {"stage": "Run", "time": 0.0, "kind": "property",
         "symbol": "Pump.Flow.Nominal", "value": "0.500 [ml/min]"},
        {"stage": "Run", "time": 0.0, "kind": "command",
         "symbol": "CAD.CAD_1.AcqOn", "value": ""},
        {"stage": "Run", "time": 5.0, "kind": "property",
         "symbol": "Pump.%B.Value", "value": "95.0 [%]"}]


def test_backup_through_rainbow(tmp_path):
    path = _backup(str(tmp_path / "demo.cmbx"))
    metadata = rb.read_metadata(path)
    assert metadata["datafiles"] == []
    assert metadata["metadata"]["vendor"] == "Thermo Fisher Scientific"
    assert metadata["metadata"]["software"] == "Chromeleon 7.3.1.6889"
    assert metadata["metadata"]["sequences"][0]["name"] == "Demo sequence"
    # Its one injection has an audit trail and no channels: no run to read.
    with pytest.raises(Exception, match="no injection data.*rb.read_metadata"):
        rb.read(path)
    renamed = str(tmp_path / "backup")
    shutil.copy(path, renamed)
    assert rb._detect_vendor(renamed) == "thermo"


def test_backup_with_undecoded_raw_data_warns(tmp_path):
    path = _backup(str(tmp_path / "demo.cmbx"), extra_raw=True)
    with pytest.warns(UserWarning, match="Data.Channel"):
        chromeleon.read(path)


def test_decompress_blocks():
    assert chromeleon.decompress(_diac(b"<CmData />")) == b"<CmData />"
    assert chromeleon.decompress(_cpxm(b"abc" * 1000)) == b"abc" * 1000
    assert chromeleon.decompress(_cpau(b"one") + _cpau(b"two")) == b"onetwo"
    import gzip
    assert chromeleon.decompress(gzip.compress(b"zipped")) == b"zipped"
    assert chromeleon.decompress(b"plain") == b"plain"


def test_not_a_backup(tmp_path):
    path = str(tmp_path / "other.cmbx")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("header.xml", "<Other />")
    assert not chromeleon.is_cmbx(path)
    assert not chromeleon.is_cmbx(IVORY)
    with pytest.raises(Exception, match="not a Chromeleon backup"):
        chromeleon.read(path)


# Backup channels -----------------------------------------------------------

_CHANNELS = ["Background_Current", "CAD_1", "CC_Temp", "Lower_Pump_Pressure",
             "PCC_Temp", "PrehtLeft_Temp", "Upper_Pump_Pressure"]


def _records(path):
    """Each channel's record, by name, as the backup states it."""
    backup = chromeleon.read(path)
    injection, = backup["sequences"][0]["injections"]
    return {channel["name"]: channel for channel in injection["channels"]}


def test_backup_cad_matches_the_aia_export():
    datadir = rb.read(JADE)
    assert rb._detect_vendor(JADE) == "thermo"
    cad = datadir.get_file("CAD_1")
    assert cad.detector == "CAD"
    assert cad.metadata == {"signal": "CAD_1", "unit": "pA",
                            "quantity": "Current", "device": "CAD",
                            "sampling_rate": 10.0}
    export = rb.read(JADE_CDF).get_file("CAD_1")
    assert cad.data.shape == export.data.shape == (3601, 1)
    # The backup keeps float64; the export writes float32.
    assert np.array_equal(cad.data.astype(np.float32), export.data)
    np.testing.assert_allclose(cad.xlabels, export.xlabels, atol=1e-12)
    assert cad.xlabels[0] == 0.0 and cad.xlabels[-1] == 6.0


def test_backup_channels_match_their_records():
    records = _records(JADE)
    datadir = rb.read(JADE, telemetry=True)
    files = {f.name: f for f in datadir.datafiles + datadir.analog}
    assert sorted(files) == _CHANNELS
    for name, datafile in files.items():
        record = records[name]
        assert datafile.data.shape == (record["points"], 1), name
        assert datafile.data.min() == pytest.approx(record["minimum"],
                                                    rel=1e-12), name
        assert datafile.data.max() == pytest.approx(record["maximum"],
                                                    rel=1e-12), name
        assert datafile.xlabels[-1] == pytest.approx(record["end_time"])
        assert np.all(np.diff(datafile.xlabels) > 0), name
        assert datafile.metadata["unit"] == record["unit"]


def test_backup_pressure_is_lossless():
    pressure = rb.read(JADE, requested_files=["Lower_Pump_Pressure"])
    datafile, = pressure.analog
    assert datafile.name == "Lower_Pump_Pressure"
    assert datafile.detector is None
    assert datafile.metadata == {
        "signal": "Lower_Pump_Pressure", "unit": "bar",
        "quantity": "Pressure", "device": "Analytical_Pump",
        "sampling_rate": 100.0}
    values = datafile.data[:, 0]
    # Stored as hundredths of a bar: each value is the float64 nearest to
    # its two-decimal number.
    assert np.array_equal(values, np.round(values * 100) / 100)
    assert (values.min(), values.max()) == (205.53, 420.96)


def test_backup_telemetry_flag():
    datadir = rb.read(JADE)
    assert [f.name for f in datadir.datafiles] == ["CAD_1"]
    assert datadir.analog == []
    with_traces = rb.read(JADE, telemetry=True)
    assert [f.name for f in with_traces.datafiles] == ["CAD_1"]
    assert len(with_traces.analog) == 6
    assert rb.read(JADE, requested_files=["cad_1"]).datafiles[0].name == \
        "CAD_1"


def test_backup_run_metadata():
    metadata = rb.read(JADE).metadata
    assert {k: v for k, v in metadata.items() if k != "audit_trail"} == {
        "vendor": "Thermo Fisher Scientific", "format": "cmbx",
        "software": "Chromeleon 7.3.1.6889",
        "sample_name": "SST_Sample_Anon02",
        "date": "2024-07-18T09:41:00+01:00",
        "injection_volume": {"value": 0.5, "unit": "uL"},
        "acq_method": "Method A", "processing_method": "Processing A",
        "injection_type": "Unknown", "status": "Finished", "vial": "R:A2",
        "url": "chrom://labpc00001/Vault/Demo sequence.seq/1.smp",
        "sequence": "Demo sequence", "instrument": "Vanquish",
        "controller": "labpc00001",
        "run_time": {"value": 6.0, "unit": "min"}}
    assert metadata["audit_trail"][0]["message"] == "Inject"
    # The AIA export states the same injection time and volume.
    export = rb.read_metadata(JADE_CDF)["metadata"]
    assert export["injection_volume"] == metadata["injection_volume"]
    import datetime as dt
    assert dt.datetime.fromisoformat(export["date"]) == \
        dt.datetime.fromisoformat(metadata["date"])


def test_backup_metadata_lists_channels():
    metadata = rb.read_metadata(JADE)
    assert sorted(metadata["datafiles"]) == _CHANNELS
    injection, = metadata["metadata"]["sequences"][0]["injections"]
    assert injection["injection_volume"] == 0.5
    assert injection["instrument_method"] == "Method A"
    assert injection["processing_method"] == "Processing A"
    cad = next(c for c in injection["channels"] if c["name"] == "CAD_1")
    assert cad["unit"] == "pA" and cad["device"] == "CAD"
    assert cad["points"] == 3601 and cad["end_time"] == 6.0


def test_backup_peaks_warns():
    with pytest.warns(UserWarning, match="Chromeleon backup holds no"):
        datadir = rb.read(JADE, peaks=True)
    assert datadir.peaks == []


def _rebuild(source, path, edit=lambda xml: xml, extra=()):
    """Copies a backup with its header.xml edited and members added."""
    with zipfile.ZipFile(source) as archive, \
            zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name in archive.namelist():
            data = archive.read(name)
            if name == "header.xml":
                data = edit(data.decode("utf-8")).encode("utf-8")
            out.writestr(name, data)
        for name, data in extra:
            out.writestr(name, data)
    return str(path)


def test_backup_with_mass_spectra(tmp_path):
    with open(IVORY, "rb") as f:
        raw = f.read()
    element = ('<ChromeleonElement Id="30" Name="ISQEC" ItemType='
               '"Dionex.Chromeleon.Data.MSRawItem" RawDataFilename="30_ms.raw"'
               ' />')
    path = _rebuild(JADE, tmp_path / "ms.cmbx",
                    lambda xml: xml.replace('<ChromeleonElement Id="9"',
                                            element + '<ChromeleonElement '
                                            'Id="9"'),
                    [("30_ms.raw", raw)])
    datadir = rb.read(path)
    assert [f.name for f in datadir.datafiles] == ["CAD_1", "MS"]
    ms = datadir.get_file("MS")
    expected = rb.read(IVORY).get_file("MS")
    assert np.array_equal(ms.data, expected.data)
    assert np.array_equal(ms.ylabels, expected.ylabels)
    assert ms.metadata == expected.metadata
    assert datadir.metadata["ms_instrument"]["instrument_model"] == "ISQ EC"
    assert "ISQEC" in rb.read_metadata(path)["datafiles"]
    recorded = rb.read(path, bin_width="recorded").get_file("MS")
    assert isinstance(recorded, finnigan.PerScanDataFile)


def test_backup_of_several_injections_is_a_sequence(tmp_path):
    def second(xml):
        start = xml.index('<ChromeleonElement Id="2"')
        end = xml.index('<ChromeleonElement Id="4"')
        injection = xml[start:end].replace('Name="SST_Sample_Anon02"',
                                           'Name="Second"', 1)
        return xml[:end] + injection + xml[end:]
    path = _rebuild(JADE, tmp_path / "two.cmbx", second)
    with pytest.raises(Exception, match="2 injections.*rb.read_sequence"):
        rb.read(path)
    sequence = rb.read_sequence(path)
    assert [i.name for i in sequence.injections] == [
        "SST_Sample_Anon02", "Second"]
    assert sequence.metadata["injection_count"] == 2
    assert sequence.metadata["software"] == "Chromeleon 7.3.1.6889"
    assert "injections" not in sequence.metadata["sequences"][0]
    first, other = sequence.injections
    assert np.array_equal(first.get_file("CAD_1").data,
                          other.get_file("CAD_1").data)
    assert sequence["Second"].metadata["sample_name"] == "Second"


def test_read_sequence_of_one_backup():
    sequence = rb.read_sequence(JADE, telemetry=True)
    injection, = sequence.injections
    assert injection.name == "SST_Sample_Anon02"
    assert len(injection.analog) == 6
    with pytest.warns(UserWarning, match="no integrated peaks"):
        rb.read_sequence(JADE, peaks=True)


def _signed(value, end=False):
    """A sign-magnitude varint, as a channel's sections write them."""
    magnitude = abs(value)
    first = (magnitude & 0x3F) | (0x40 if value < 0 or end else 0)
    magnitude >>= 6
    out = bytearray([first | (0x80 if magnitude else 0)])
    while magnitude:
        byte = magnitude & 0x7F
        magnitude >>= 7
        out.append(byte | (0x80 if magnitude else 0))
    return bytes(out)


def _section(tag, body):
    return tag + struct.pack("<Q", len(body) + 16) + body


def test_signal_sections():
    # A PtsDDCmp section of (time, value) float64 pairs.
    pairs = np.array([[0.0, 1.5], [0.1, -2.25], [0.2, 1e-9]])
    stream = lzma.compress(pairs.tobytes(), format=lzma.FORMAT_RAW,
                           filters=[{"id": lzma.FILTER_LZMA2,
                                     "dict_size": 1 << 20}])
    lzma_body = (_signed(1) + _signed(0) + _signed(pairs.nbytes)
                 + _signed(len(stream) + 1) + b"\x08" + stream)
    # A PtsLDiff section of hundredths, 600 points a minute, with
    # differences that need several bytes and go both ways.
    values = [12345, 12345 + 100000, 12345 + 100000 - 7, -3, 0]
    delta_body = struct.pack("<d", 0.3) + b"".join(
        _signed(v) for v in (1, 600, 1, 100, values[0])) + b"".join(
        _signed(b - a) for a, b in zip(values, values[1:])) + _signed(
        0, end=True)
    blob = (_section(b"SignHdr\x00", b"\x01\x02")
            + _section(b"PtsDDCmp", lzma_body)
            + _section(b"PtsLDiff", delta_body))
    times, data = chromeleon.signal(blob)
    np.testing.assert_array_equal(times[:3], pairs[:, 0])
    np.testing.assert_array_equal(data[:3], pairs[:, 1])
    np.testing.assert_allclose(times[3:], 0.3 + np.arange(5) / 600)
    np.testing.assert_array_equal(data[3:], np.array(values) / 100)
    with pytest.raises(ValueError, match="unknown channel section"):
        chromeleon.signal(_section(b"SignHdr\x00", b"") + _section(
            b"PtsOther", b"\x00"))
    with pytest.raises(ValueError, match="not a Chromeleon channel"):
        chromeleon.signal(b"\x00" * 32)


def test_undecodable_channel_warns(tmp_path):
    def corrupt(xml):
        return xml.replace('RawDataFilename="3_094101097.raw"',
                           'RawDataFilename="bad.raw"')
    path = _rebuild(JADE, tmp_path / "bad.cmbx", corrupt,
                    [("bad.raw", b"SignHdr\x00" + struct.pack("<Q", 16)
                      + _section(b"PtsDDCmp", b"\x01\x00\x10\x05\x08"
                                 + b"\xff" * 4))])
    with pytest.warns(UserWarning, match="CAD_1 .*cannot be decoded"):
        datadir = rb.read(path)
    assert datadir.datafiles == []


# Real files from elsewhere -------------------------------------------------

def test_examples_folder():
    folder = os.environ.get("RAINBOW_CHROMELEON_EXAMPLES")
    if not folder:
        pytest.skip("RAINBOW_CHROMELEON_EXAMPLES is not set")
    paths = [p for p in glob.glob(os.path.join(folder, "**", "*"),
                                  recursive=True) if os.path.isfile(p)]
    checked = 0
    for path in paths:
        if chromeleon.is_cmbx(path):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                backup = chromeleon.read(path)
                runs = chromeleon.read_injections(path, telemetry=True)
            assert backup["sequences"], path
            for sequence in backup["sequences"]:
                for method in sequence["instrument_methods"]:
                    assert method["steps"], (path, method["name"])
            # Each channel holds the points, and spans the values, its
            # record states.
            records = {c["name"]: c for s in backup["sequences"]
                       for i in s["injections"]
                       for c in i.get("channels", [])}
            for _, datafiles, _ in runs:
                for datafile in datafiles:
                    record = records.get(datafile.name)
                    if record is None:
                        continue
                    assert len(datafile.xlabels) == record["points"], path
                    assert datafile.data.min() == pytest.approx(
                        record["minimum"], rel=1e-9), (path, datafile.name)
                    assert datafile.data.max() == pytest.approx(
                        record["maximum"], rel=1e-9), (path, datafile.name)
            checked += 1
        elif finnigan.is_finnigan(path):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                datadir = rb.read(path)
            with open(path, "rb") as f:
                data = f.read()
            raw = finnigan._Bytes(data)
            _, _, controllers = finnigan._file_info(raw, len(data))
            ms = [c for c in controllers if c[0] == 0]
            for datafile, (_, _, address) in zip(datadir.datafiles, ms):
                header = finnigan._run_header(raw, address, len(data))
                index = finnigan._scan_index(raw, header, len(data))
                if datafile.xlabels.size == index.size:
                    np.testing.assert_allclose(
                        datafile.data.sum(axis=1), index["tic"], rtol=1e-6,
                        err_msg=path)
            checked += 1
        elif path.lower().endswith(".cdf"):
            datadir = rb.read(path, peaks=True)
            assert datadir.datafiles or datadir.analog, path
            checked += 1
    if not checked:
        pytest.skip(f"no Chromeleon files in {folder}")


# Review fixes ---------------------------------------------------------------

def _with_ms(tmp_path, items):
    """jade.cmbx with ivory.raw added as each of the MS raw items named."""
    with open(IVORY, "rb") as f:
        raw = f.read()
    elements = "".join(
        f'<ChromeleonElement Id="{30 + i}" Name="{name}" ItemType='
        f'"Dionex.Chromeleon.Data.MSRawItem" RawDataFilename="{30 + i}_ms.raw"'
        f' />' for i, name in enumerate(items))
    return _rebuild(JADE, tmp_path / "ms.cmbx",
                    lambda xml: xml.replace('<ChromeleonElement Id="9"',
                                            elements + '<ChromeleonElement '
                                            'Id="9"'),
                    [(f"{30 + i}_ms.raw", raw) for i in range(len(items))])


def test_backup_with_two_ms_items_names_each(tmp_path):
    path = _with_ms(tmp_path, ["ISQEC", "ISQEC_2"])
    datadir = rb.read(path)
    assert [f.name for f in datadir.datafiles] == [
        "CAD_1", "ISQEC MS", "ISQEC_2 MS"]
    assert [i["item"] for i in datadir.metadata["ms_instruments"]] == [
        "ISQEC", "ISQEC_2"]
    assert datadir.metadata["ms_instrument"] == \
        datadir.metadata["ms_instruments"][0]
    only = rb.read(path, requested_files=["ISQEC_2 MS"])
    assert [f.name for f in only.datafiles] == ["ISQEC_2 MS"]


def test_backup_ms_is_not_decoded_unless_requested(tmp_path, monkeypatch):
    path = _with_ms(tmp_path, ["ISQEC"])

    def refuse(*args, **kwargs):
        raise AssertionError("the .raw was decoded")
    monkeypatch.setattr(finnigan, "read_bytes", refuse)
    datadir = rb.read(path, requested_files=["CAD_1"])
    assert [f.name for f in datadir.datafiles] == ["CAD_1"]
    # The run's metadata does not depend on which channels were asked for.
    monkeypatch.undo()
    assert datadir.metadata["ms_instrument"] == \
        rb.read(path).metadata["ms_instrument"]


def test_two_ms_items_asked_for_as_ms_warns(tmp_path):
    path = _with_ms(tmp_path, ["ISQEC", "ISQEC_2"])
    with pytest.warns(UserWarning, match="'ISQEC MS', 'ISQEC_2 MS'"):
        datadir = rb.read(path, requested_files=["MS"])
    assert datadir.datafiles == []


def test_ms_items_without_distinct_names_are_numbered(tmp_path):
    path = _with_ms(tmp_path, ["ISQEC", "ISQEC"])
    assert [f.name for f in rb.read(path).datafiles] == [
        "CAD_1", "ISQEC MS", "ISQEC (2) MS"]
    labels = chromeleon._ms_labels([{"name": None}, {"name": None}])
    assert sorted(labels.values()) == ["MS", "MS (2)"]


def test_backup_of_several_injections_decodes_nothing(tmp_path, monkeypatch):
    def second(xml):
        start = xml.index('<ChromeleonElement Id="2"')
        end = xml.index('<ChromeleonElement Id="4"')
        injection = xml[start:end].replace('Name="SST_Sample_Anon02"',
                                           'Name="Second"', 1)
        return xml[:end] + injection + xml[end:]
    path = _rebuild(JADE, tmp_path / "two.cmbx", second)

    def refuse(*args, **kwargs):
        raise AssertionError("a channel was decoded")
    monkeypatch.setattr(chromeleon, "signal", refuse)
    with pytest.raises(Exception, match="2 injections"):
        rb.read(path)


def test_a_number_is_not_a_message():
    assert chromeleon._message(7) is None
    assert chromeleon._message(b"\x08\x07") == {1: [7]}
    # A path through a field that is a number, not a message, ends there.
    assert chromeleon._first({1: [7]}, 1, 2) is None


def test_short_scan_index_entries_are_refused():
    raw = finnigan._Bytes(bytes(400))
    header = {"first_scan": 1, "last_scan": 2, "scan_index": 0,
              "scan_trailer": 144}
    with pytest.raises(Exception, match="72-byte entries"):
        finnigan._scan_index(raw, header, 400)


def test_an_error_message_with_a_newline_is_stepped_over(monkeypatch):
    message = "a\nb".encode("utf-16-le")
    data = (struct.pack("<II", 1, 0) + struct.pack("<i", 3) + message
            + struct.pack("<II", 1, 1) + bytes(48))
    seen = []

    def describe(preamble):
        seen.append(preamble)
        return None
    monkeypatch.setattr(finnigan, "_describe", describe)
    finnigan._scan_events(finnigan._Bytes(data), {"error_log": 0}, 66)
    assert seen == [bytes(48)]
