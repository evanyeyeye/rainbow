"""
Tests for the Thermo readers: Finnigan .raw (MS) and Chromeleon backups
(.cmbx).

- tests/inputs/chromeleon/ivory.raw: the MS data of a Vanquish run with an
  ISQ EC single quadrupole, as Chromeleon 7.3 exported it (format version
  66, ESI positive full scan, m/z 100-1000, centroids). ivory.cdf beside it
  is the same injection's CAD channel (see test_aia.py). Anonymised: see
  tests/inputs/README_chromeleon.md.

No real .cmbx is bundled (the one the reader was worked out from names a
client), so the backup reader is tested on one built here with the same
structure. Set RAINBOW_CHROMELEON_EXAMPLES to a folder of real Chromeleon
files (.cmbx, Thermo .raw, .cdf) to check those too.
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
    with pytest.raises(Exception, match="rb.read_metadata"):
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
            assert backup["sequences"], path
            for sequence in backup["sequences"]:
                for method in sequence["instrument_methods"]:
                    assert method["steps"], (path, method["name"])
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
