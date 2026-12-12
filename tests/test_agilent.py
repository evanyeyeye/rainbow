"""
Unit tests for parsing Agilent .D directories.

"""
import os
import struct
import numpy as np

import pytest

import rainbow as rb
from tests.datatester import assert_data_directory


# Each case is (color, ext, telemetry). The docstrings of the former methods
# describe the contents of each fixture:
#   - red:    UV spectrum, 2 UV channels, CAD channel
#   - orange: ELSD channel, MS spectrum (LC format)
#   - yellow: FID channel, MS spectrum (GC format), MS SIM (GC format)
#   - green:  partial UV spectrum, 4 partial MS traces (LC format)
#   - brown:  31-version UV spectrum, 4 30-version MS traces (LC format)
#   - pink:   UV spectrum (131 OL format), 6 MS channels (179 OL format)
#   - silver: Agilent 8900 ICP-MS spectrum (MassHunter MSProfile.bin,
#             uncompressed); parsed with hrms=True to route through the
#             MassHunter parser (issue #25).
#   - teal:   Agilent OpenLab CDS .dx archive (DAD spectrum + 2 DAD signals +
#             2 instrument telemetry traces); parsed with telemetry=True so the
#             .IT analog traces are included.
#   - lime:   Agilent OpenLab CDS .sirslt result folder from an HPLC (one DAD
#             signal, no spectrum, no MS), anonymised; see
#             tests/inputs/README_sirslt.md.
@pytest.mark.parametrize(
    "color, ext, hrms, telemetry",
    [
        ("red", "D", False, False),
        ("orange", "D", False, False),
        ("yellow", "D", False, False),
        ("green", "D", False, False),
        ("brown", "D", False, False),
        ("pink", "D", False, False),
        ("silver", "D", True, False),
        ("teal", "dx", False, True),
        ("lime", "sirslt", False, False),
    ],
    ids=["red", "orange", "yellow", "green", "brown", "pink", "silver", "teal",
         "lime"],
)
def test_agilent(color, ext, hrms, telemetry):
    assert_data_directory(color, ext, hrms=hrms, telemetry=telemetry)


def test_teal_telemetry_off():
    """
    Tests that .dx telemetry (.IT) is skipped unless requested.

    """
    path = "tests/inputs/teal.dx"

    # By default the telemetry traces are not parsed.
    datadir = rb.read(path)
    assert datadir.analog == []
    assert all(df.detector == 'UV' for df in datadir.datafiles)

    # The telemetry flag includes them as analog data.
    datadir = rb.read(path, telemetry=True)
    assert sorted(df.name for df in datadir.analog) == sorted(
        ["WPS1A.IT", "PMP1B.IT"])

    # An explicitly requested telemetry trace is parsed even when the flag
    # is off.
    datadir = rb.read(path, requested_files=["PMP1B.IT"])
    assert sorted(df.name for df in datadir.analog) == sorted(["PMP1B.IT"])


@pytest.mark.parametrize(
    "signal,expected",
    [
        # A wavelength clause, and only a wavelength clause, makes a channel UV.
        ("DAD1A,Sig=210,4  Ref=off", ("UV", "210")),
        ("DAD1B, Sig=280.0,4.0  Ref=off", ("UV", "280.0")),
        # An "=" belonging to something else does not. These read as FID
        # because that is what the 179/181 container defaults to, and a wrong
        # answer here retypes the run's whole document: a gain setting taken
        # for a wavelength publishes picoamps as milli-absorbance in a liquid
        # chromatography document.
        ("FID1A, Front Signal (Gain=1)", ("FID", "")),
        ("Front Signal", ("FID", "")),
        ("=", ("FID", "")),
        # The ADC channels keep their own naming, unaffected by either.
        ("ADC1 CHANNEL A", ("ELSD", "")),
        ("ADC1", ("CAD", "")),
    ],
)
def test_detector_is_read_from_the_wavelength_clause(signal, expected):
    from rainbow.agilent.chemstation import _detector_from_signal

    metadata = {"signal": signal}
    assert _detector_from_signal(metadata, default="FID") == expected
    # A channel typed UV always carries the wavelength the ASM export needs for
    # its detector wavelength setting; nothing else invents one.
    assert ("wavelength" in metadata) == (expected[0] == "UV")


@pytest.mark.parametrize(
    "signal,expected",
    [
        # The 130/30 container holds no FID, so a settings clause in a
        # spelling other than Sig= is still an optical one. Requiring Sig=
        # here typed these as nothing, which is not a milder failure than
        # typing them wrong: a detector of None routes the channel into
        # analog, out of datafiles, out of by_detector, and out of the export.
        ("VWD1A, Wavelength=254 nm", ("UV", "254")),
        ("MWD1A, Wavelength=210.0 nm", ("UV", "210.0")),
        ("Wavelength = 280 nm", ("UV", "280")),
        # A clause rainbow cannot read a number out of still names a UV
        # channel, as it did before, but invents no wavelength for it.
        ("VWD1A, Signal=A", ("UV", "A")),
        # And the detectors that name themselves are unaffected.
        ("ADC1 CHANNEL A", ("ELSD", "")),
        ("DAD1A,Sig=210,4  Ref=off", ("UV", "210")),
        ("RID1A, Refractive Index Signal", (None, "")),
    ],
)
def test_a_uv_only_container_reads_a_wavelength_in_any_spelling(
        signal, expected):
    from rainbow.agilent.chemstation import _detector_from_signal

    metadata = {"signal": signal}
    assert _detector_from_signal(metadata, uv_only=True) == expected
    # The spelled-out wavelength reaches the ASM export the same way the Sig=
    # clause does.
    if "254" in signal:
        assert metadata["wavelength"] == 254.0
    if signal.endswith("Signal=A"):
        assert "wavelength" not in metadata


@pytest.mark.parametrize("uv_only", [True, False])
def test_a_fluorescence_signal_is_fld_with_its_wavelengths(uv_only):
    # Its first number is the excitation; reading it as a UV wavelength put a
    # fluorescence trace at 230 nm absorbance.
    from rainbow.agilent.chemstation import _detector_from_signal

    metadata = {"signal": "FLD1 A, Ex=230, Em=310"}
    detector, ylabel = _detector_from_signal(metadata, uv_only=uv_only)
    assert (detector, float(ylabel)) == ("FLD", 310.0)
    assert metadata["excitation_wavelength"] == 230.0
    assert metadata["emission_wavelength"] == 310.0
    assert "wavelength" not in metadata


@pytest.mark.parametrize("signal", ["FLD1 A, Ex=Scan, Em=310", "FLD1A"])
def test_an_fld_signal_is_fld_without_numeric_wavelengths(signal):
    # Named by its own prefix, as OpenLab types it by device, rather than
    # falling through to the FID default.
    from rainbow.agilent.chemstation import _detector_from_signal

    metadata = {"signal": signal}
    assert _detector_from_signal(metadata, default="FID") == ("FLD", "")
    assert "emission_wavelength" not in metadata


def test_a_chemstation_fluorescence_file_is_read_as_fld(tmp_path):
    # brown.D's dad1A.ch, a 30 container, with its signal string rewritten as
    # an FLD's: the read types it FLD, labelled by its emission.
    import shutil
    import struct

    import rainbow as rb

    run = tmp_path / "fld.D"
    shutil.copytree("tests/inputs/brown.D", str(run))
    path = run / "dad1A.ch"
    raw = bytearray(path.read_bytes())
    signal = b"FLD1 A, Ex=230, Em=310"
    struct.pack_into("<B", raw, 0x254, len(signal))
    raw[0x255:0x255 + len(signal)] = signal
    path.write_bytes(bytes(raw))

    datafile = rb.read(str(run)).get_file("dad1A.ch")
    assert datafile.detector == "FLD"
    assert datafile.ylabels.tolist() == [310.0]
    assert datafile.metadata["excitation_wavelength"] == 230.0
    assert datafile.metadata["emission_wavelength"] == 310.0


def test_the_uv_only_reading_is_not_applied_where_fid_lives():
    # The same leniency on the 179/181 container is the bug it was written to
    # fix: there a gain setting would be read as a wavelength, and the run
    # would be published as liquid chromatography measuring absorbance.
    from rainbow.agilent.chemstation import _detector_from_signal

    signal = {"signal": "FID1A, Front Signal (Gain=1)"}
    assert _detector_from_signal(signal, default="FID") == ("FID", "")
    assert _detector_from_signal(signal, default="FID", uv_only=True) \
        == ("UV", "1)")


def test_header_strings_decode_beyond_ascii():
    # Chemstation header slots with a gap of two are UTF-16LE. Reading every
    # other byte agrees with a proper decode only while the text is ASCII; for
    # anything else it produced invalid UTF-8, which the reader swallowed, so
    # the field came back empty rather than wrong.
    import io
    from rainbow.agilent.chemstation import read_string

    for text in ["Front Signal", "Café Münster", "样品-001",
                 "Проба 12"]:
        encoded = text.encode("utf-16-le")
        buf = b"\x00" * 8 + bytes([len(text)]) + encoded
        assert read_string(io.BytesIO(buf), offset=8, gap=2) == text.strip()


def test_an_undecodable_header_slot_still_returns_a_string():
    # A slot that is not valid UTF-16 at all must not raise; the stride remains
    # the fallback so a malformed header degrades rather than breaking the read.
    import io
    from rainbow.agilent.chemstation import read_string

    buf = b"\x00" * 8 + bytes([2]) + b"\xff\xdc\xff\xdc"
    assert isinstance(read_string(io.BytesIO(buf), offset=8, gap=2), str)


@pytest.mark.parametrize("path,name", [
    ("tests/inputs/pink.D", "DAD1A.ch"),      # Chemstation 130/30
    ("tests/inputs/red.D", "DAD1B.ch"),       # Chemstation, one decimal
    ("tests/inputs/teal.dx", "DAD1H.CH"),     # OpenLab .dx
    ("tests/inputs/bronze.D", "DAD1A.cg"),    # MassHunter, float all along
])
def test_a_single_wavelength_ylabel_is_a_number(path, name):
    # The label is the axis, and an axis is looked up by value. It arrived as
    # text out of the signal string, so extract_traces(254.0) raised on a
    # Chemstation channel and worked on the MassHunter channel beside it, and
    # the spelling followed the vendor's own ("210" against "210.0").
    import warnings

    import numpy as np

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        datafile = rb.read(path).get_file(name)

    assert datafile.ylabels.dtype.kind == "f"
    wavelength = float(datafile.ylabels[0])
    assert wavelength == datafile.metadata["wavelength"]
    # The lookup the axis exists for.
    traces = datafile.extract_traces(wavelength)
    assert np.asarray(traces).shape[-1] == datafile.data.shape[0]


@pytest.mark.parametrize("path,name", [
    ("tests/inputs/yellow.D", "FID1A.ch"),
    ("tests/inputs/red.D", "ADC1A.CH"),
    ("tests/inputs/orange.D", "ADC1A.CH"),
])
def test_a_channel_with_no_wavelength_keeps_its_empty_label(path, name):
    # FID, CAD and a bare analog input have no wavelength to report, so there
    # is no number to give and the label stays as it always was.
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        datafile = rb.read(path).get_file(name)

    assert list(datafile.ylabels) == [""]


# --- Scan sizes across the uint16 multiply (issue #75) ---------------------
#
# parse_ms held each scan's pair count in a numpy uint16 array. Read back out,
# pair_count * 4 was uint16 arithmetic and wrapped at 65536, so a scan of more
# than 16383 pairs read a fraction of its own bytes and the reader resumed
# inside it. The collected bytes then stopped matching the counts describing
# them, which surfaced as numpy refusing the short buffer: "strides is
# incompatible with shape of requested array". numpy 1 widened the multiply to
# int64 and hid it; numpy 2 keeps the uint16.


def _synthesize_ms(raw, pair_counts):
    """Build an LC .ms file with scans of the given sizes, reusing a real
    file's header so everything outside the scan records stays valid.

    A record is 18 bytes of header, then the mz-intensity pairs, then a 10 byte
    trailer, and it opens with its own length in 16-bit words.

    Args:
        raw (bytes): Contents of a "MSD Spectral File" .ms file, for its header.
        pair_counts (list): Number of pairs to write for each scan.

    """
    start = struct.unpack_from('>H', raw, 0x10A)[0] * 2 - 2
    out = bytearray(raw[:start])
    struct.pack_into('>I', out, 0x116, len(pair_counts))
    for i, count in enumerate(pair_counts):
        record = bytearray(18 + count * 4 + 10)
        struct.pack_into('>H', record, 0, len(record) // 2)
        struct.pack_into('>I', record, 2, (i + 1) * 60000)   # one minute apart
        struct.pack_into('>H', record, 12, count)
        for j in range(count):
            # m/z is stored twentyfold in a uint16, so it has to stay under
            # 3276 Da. Cycling keeps a big scan inside that without changing
            # what the row sums to. Every intensity is an unscaled 1.
            struct.pack_into('>H', record, 18 + j * 4, (100 + j % 2000) * 20)
            struct.pack_into('>H', record, 20 + j * 4, 1)
        out += record
    return bytes(out)


@pytest.mark.parametrize("count", [
    16383,   # the largest scan the uint16 multiply survived
    16384,   # the first it did not
    25201,   # the largest scan in the file reported in issue #75
])
def test_a_scan_larger_than_a_uint16_multiply_reads_whole(tmp_path, count):
    raw = open("tests/inputs/orange.D/MSD1.MS", "rb").read()
    path = tmp_path / "MSD1.MS"
    path.write_bytes(_synthesize_ms(raw, [count, count]))

    from rainbow.agilent.chemstation import parse_ms
    parsed = parse_ms(str(path))

    assert parsed.data.shape[0] == 2
    # Every pair carries an intensity of 1, so a scan has to total its own pair
    # count. A short read leaves the row summing to less.
    assert parsed.data.sum(axis=1).tolist() == [count, count]


def test_scan_sizes_either_side_of_the_wrap_read_the_same_way(tmp_path):
    # The wrap was harmless for small scans and fatal for large ones in the
    # same file, which is why it read as large files being the problem. Sizes
    # spanning the wrap have to behave alike.
    raw = open("tests/inputs/orange.D/MSD1.MS", "rb").read()
    counts = [3, 16383, 7, 16384, 20000, 11]
    path = tmp_path / "MSD1.MS"
    path.write_bytes(_synthesize_ms(raw, counts))

    from rainbow.agilent.chemstation import parse_ms
    parsed = parse_ms(str(path))

    assert parsed.data.shape[0] == len(counts)
    assert parsed.data.sum(axis=1).tolist() == counts


def test_ms_scans_state_their_scan_type():
    # yellow.D is a simultaneous SIM/Scan run: ChemStation writes the full
    # scans to data.ms and the monitored ions to dataSim.ms, and each scan's
    # record says which it is. orange.D's MSD1.MS is a full-scan LC/MSD file.
    from rainbow.agilent.chemstation import parse_ms
    sim = parse_ms("tests/inputs/yellow.D/dataSim.ms")
    full = parse_ms("tests/inputs/yellow.D/data.ms")
    lc = parse_ms("tests/inputs/orange.D/MSD1.MS")
    assert sim.metadata["acquisition_mode"] == "SIM"
    assert full.metadata["acquisition_mode"] == "Scan"
    assert lc.metadata["acquisition_mode"] == "Scan"
    for datafile, monitoring in ((sim, True), (full, False), (lc, False)):
        scans = datafile.metadata["scans"]
        assert len(scans["monitoring"]) == datafile.data.shape[0]
        assert set(scans["monitoring"].tolist()) == {monitoring}
        assert set(scans["scan_type"].tolist()) == {"SIM" if monitoring else "Scan"}


# Every Chemstation data file among the fixtures, as (directory, name).
_CHEMSTATION_FILES = [
    (color, name)
    for color in ("red", "orange", "yellow", "green", "brown", "pink")
    for name in sorted(os.listdir(os.path.join("tests", "inputs", f"{color}.D")))
    if name[-3:].lower() in (".ch", ".uv", ".ms")
]


@pytest.mark.parametrize("color, name", _CHEMSTATION_FILES)
def test_a_header_read_alone_states_what_the_parse_does(color, name):
    # parse_header reads the strings parse_file puts on the DataFile, from the
    # same offsets, without decoding the data.
    from rainbow.agilent import chemstation
    path = os.path.join("tests", "inputs", f"{color}.D", name)
    header = chemstation.parse_header(path)
    parsed = chemstation.parse_file(path)
    assert header
    assert {key: parsed.metadata[key] for key in header} == header


def test_a_header_too_short_to_read_states_nothing(tmp_path):
    from rainbow.agilent import chemstation
    for name, content in (("a.ch", b"\x03179"), ("b.ms", b"\x01\x32"),
                          ("c.uv", b"")):
        path = tmp_path / name
        path.write_bytes(content)
        assert chemstation.parse_header(str(path)) is None


@pytest.mark.parametrize("color", [
    "amber", "bronze", "brown", "copper", "cyan", "gold", "green", "magenta",
    "navy", "orange", "pink", "red", "silver", "yellow"])
def test_read_metadata_states_what_read_does(color):
    # The injection's date, vial position, sample setup and technique, read
    # from the headers and sidecars alone, and every file read() parses
    # without a flag.
    path = os.path.join("tests", "inputs", f"{color}.D")
    said = rb.read_metadata(path)
    full = rb.read(path)
    assert said["metadata"] == full.metadata
    names = [getattr(f, "name", f) for f in said["datafiles"]]
    assert set(f.name for f in full.datafiles
               if not f.name.endswith(".cg")) <= set(names)


def test_read_metadata_lists_a_masshunter_runs_own_chemstation_files():
    # yellow.D holds its MS scans twice: in AcqData (MSScan.bin, MSPeak.bin)
    # and as data.ms and dataSim.ms, the same scans at the same times. The
    # recording is listed once, by the files read() returns without a flag;
    # the centroid flag reads it from AcqData instead. Its date comes from
    # the files' headers.
    said = rb.read_metadata(os.path.join("tests", "inputs", "yellow.D"))
    assert said["datafiles"] == ["FID1A.ch", "data.ms", "dataSim.ms"]
    assert said["metadata"]["centroid_available"]
    assert said["metadata"]["date"] == "17 Dec 19  10:04 am"
    assert said["metadata"]["technique"] == "GC"


def test_one_ms_recording_is_read_once():
    # data.ms (Scan) and dataSim.ms (SIM) hold the very scans MSPeak.bin's
    # records time: every .ms scan time is one of AcqData's, to the
    # millisecond. With the centroid flag the recording comes from AcqData
    # alone, its Scan and SIM scans interleaved as recorded.
    from rainbow.agilent import chemstation, masshunter
    path = os.path.join("tests", "inputs", "yellow.D")
    acq = masshunter.scan_times(os.path.join(path, "AcqData"))
    full = chemstation.ms_scan_times(os.path.join(path, "data.ms"))
    sim = chemstation.ms_scan_times(os.path.join(path, "dataSim.ms"))
    assert full.size + sim.size == acq.size
    np.testing.assert_array_equal(
        np.sort(np.concatenate([full, sim])), np.round(acq * 60000))
    names = [f.name for f in rb.read(path, centroid=True).datafiles]
    assert names == ["FID1A.ch", "MSPeak.bin"]
    names = [f.name for f in rb.read(path).datafiles]
    assert names == ["FID1A.ch", "data.ms", "dataSim.ms"]
    # The run's date and method come from the .ms files' headers either way.
    plain = rb.read(path).metadata
    assert {k: v for k, v in rb.read(path, centroid=True).metadata.items()
            } == {k: v for k, v in plain.items() if k != "centroid_available"}
    # read_metadata names the copies the centroid read takes the place of.
    assert rb.read_metadata(path)["copies"] == {
        "MSPeak.bin": ["data.ms", "dataSim.ms"]}


def test_files_asked_for_by_name_are_the_files_read():
    # A caller naming an .ms file gets it, AcqData's copy beside it only when
    # named too; naming neither MS file reads no MS.
    path = os.path.join("tests", "inputs", "yellow.D")
    names = lambda **k: [f.name for f in rb.read(path, centroid=True, **k)
                         .datafiles]
    assert names(requested_files=["data.ms"]) == ["data.ms"]
    assert names(requested_files=["data.ms", "MSPeak.bin"]) == [
        "data.ms", "MSPeak.bin"]
    assert names(requested_files=["FID1A.ch"]) == ["FID1A.ch"]
    assert names(requested_files=["MSPeak.bin"]) == ["MSPeak.bin"]


def test_an_interleaved_scan_and_sim_recording_is_tagged_mixed():
    # yellow.D's MSScan.bin holds its Scan and SIM scans in one file: the
    # file states both, by scan program entry, and its ASM export carries
    # each SIM ion from the SIM scans alone, a requested ion from the full
    # scans alone.
    path = os.path.join("tests", "inputs", "yellow.D")
    datadir = rb.read(path, centroid=True, bin_width=0.1)
    f = datadir.get_file("MSPeak.bin")
    assert f.metadata["acquisition_mode"] == "mixed"
    assert f.metadata["acquisition_modes"] == {1: "Scan", 2: "SIM"}
    assert f.metadata["scans"]["monitoring"].sum() == 1309
    got = {m["identifier"]: m for m in rb.measurements(datadir, ions=[131])}
    assert set(got) == {"FID1A.ch", "MSPeak.bin SIM m/z 131",
                        "MSPeak.bin SIM m/z 202", "MSPeak.bin m/z 131"}
    assert len(got["MSPeak.bin SIM m/z 131"]["times"]) == 1309
    assert len(got["MSPeak.bin m/z 131"]["times"]) == 1307
    # The SIM ion is the same trace dataSim.ms holds, to the count the .ms
    # encoding rounds to.
    sim = rb.read(path).get_file("dataSim.ms")
    column = list(sim.ylabels).index(131.0)
    assert np.allclose(got["MSPeak.bin SIM m/z 131"]["values"],
                       sim.data[:, column], rtol=1e-3, atol=1)


def test_an_overstated_ms_scan_count_stops_at_the_footer_and_warns(tmp_path):
    # A Chemstation .ms file's header can claim more scans than fit before the
    # footer. Both parse_ms and ms_scan_times stop at the footer and warn,
    # keeping the real scans intact rather than reading footer bytes.
    from rainbow.agilent import chemstation

    src = os.path.join("tests", "inputs", "orange.D", "MSD1.MS")
    original = chemstation.parse_ms(src)
    original_times = chemstation.ms_scan_times(src)

    raw = bytearray(open(src, "rb").read())
    claimed = struct.unpack_from(">I", raw, 0x116)[0]
    struct.pack_into(">I", raw, 0x116, claimed + 3)
    overcount = tmp_path / "overcount.MS"
    overcount.write_bytes(raw)

    with pytest.warns(UserWarning, match=rf"{claimed + 3}.*{claimed}"):
        parsed = chemstation.parse_ms(str(overcount))

    assert parsed.data.shape == original.data.shape
    np.testing.assert_array_equal(parsed.data, original.data)
    np.testing.assert_array_equal(parsed.xlabels, original.xlabels)
    np.testing.assert_array_equal(parsed.ylabels, original.ylabels)

    assert {k: v for k, v in parsed.metadata.items() if k != "scans"} == {
            k: v for k, v in original.metadata.items() if k != "scans"
        }
    for key in original.metadata["scans"]:
        np.testing.assert_array_equal(
            parsed.metadata["scans"][key], original.metadata["scans"][key]
        )

    with pytest.warns(UserWarning, match=rf"{claimed + 3}.*{claimed}"):
        times = chemstation.ms_scan_times(str(overcount))

    np.testing.assert_array_equal(times, original_times)


@pytest.mark.parametrize("footer_word", [0, 1, 0xFFFFFFFF])
def test_an_invalid_ms_footer_pointer_falls_back_to_file_end(tmp_path, footer_word):
    # A zeroed footer pointer (0x104), one pointing into the header, or one
    # pointing past EOF falls back to walking until the file ends.
    import warnings
    from rainbow.agilent import chemstation

    src = os.path.join("tests", "inputs", "orange.D", "MSD1.MS")
    original = chemstation.parse_ms(src)
    original_times = chemstation.ms_scan_times(src)

    raw = bytearray(open(src, "rb").read())
    struct.pack_into(">I", raw, 0x104, footer_word)
    modified = tmp_path / f"footer_{footer_word}.MS"
    modified.write_bytes(raw)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parsed = chemstation.parse_ms(str(modified))
        times = chemstation.ms_scan_times(str(modified))

    assert not caught
    np.testing.assert_array_equal(parsed.data, original.data)
    np.testing.assert_array_equal(parsed.xlabels, original.xlabels)
    np.testing.assert_array_equal(times, original_times)


def test_an_empty_or_truncated_ms_file_returns_none(tmp_path):
    from rainbow.agilent import chemstation

    empty = tmp_path / "empty.MS"
    empty.write_bytes(b"")
    tiny = tmp_path / "tiny.MS"
    tiny.write_bytes(b"\x01\x02")
    not_partial = tmp_path / "not_partial.MS"
    not_partial.write_bytes(b"\x00" * 0x10A + b"\x00\x01")

    assert chemstation.ms_scan_times(str(empty)) is None
    assert chemstation.ms_scan_times(str(tiny)) is None
    assert chemstation.ms_scan_times(str(not_partial)) is None
    # The magic number, but too short for the header and its pointers.
    short = tmp_path / "short.MS"
    short.write_bytes(b"\x01\x32\x00\x00" + b"\x00" * 0x80)
    assert chemstation.ms_scan_times(str(short)) is None
