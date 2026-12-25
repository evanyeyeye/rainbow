"""
Unit tests for parsing Waters .raw directories.

"""
import os
import pytest

import rainbow as rb
from tests.datatester import assert_data_directory


# Each case is (color, ext). The docstrings of the former methods describe the
# contents of each fixture:
#   - blue:      UV spectrum, MS spectrum (8-byte format), CAD channel
#   - indigo:    MS trace (2-byte format), 2 analog channels
#   - violet:    UV spectrum, 3 UV channels (analog), 2 MS spectra (6-byte
#                format), ELSD channel
#   - white:     6 MRM functions (4-byte format; 2 ES+, 4 ES-, no
#                _extern.inf), 2 analog channels
#   - turquoise: Perkin-Elmer / TurboMass .raw export with lowercase filenames
#                and PE _extern.inf polarity format
@pytest.mark.parametrize(
    "color, ext",
    [
        ("blue", "raw"),
        ("indigo", "raw"),
        ("violet", "raw"),
        ("white", "raw"),
        ("turquoise", "raw"),
    ],
    ids=["blue", "indigo", "violet", "white", "turquoise"],
)
def test_waters(color, ext):
    assert_data_directory(color, ext)


def test_acquisition_mode_tagged_from_function_type():
    # The MS acquisition mode is read from the function type in _FUNCTNS.INF,
    # not guessed: indigo is a SIR (Waters' SIM) acquisition, turquoise a full
    # scan. (SIR is the low-5-bit type code 1; an MS scan is 0.)
    def ms_modes(color):
        datadir = rb.read(f"tests/inputs/{color}.raw")
        return {df.name: df.metadata.get("acquisition_mode")
                for df in datadir.datafiles if df.detector == "MS"}

    assert ms_modes("indigo") == {"_FUNC001.DAT": "SIM"}
    assert ms_modes("turquoise") == {"_func001.dat": "Scan"}


def test_function_type_helpers_degrade_and_map():
    # The function-type helpers must not crash on a missing/short sidecar, and
    # the type-code mapping is scan (0), SIR=SIM (1), MRM (9), and untagged otherwise.
    from rainbow.waters import masslynx
    assert masslynx._function_types("/tmp/does-not-exist.inf", 3) == []
    assert masslynx._acquisition_mode(0) == "Scan"
    assert masslynx._acquisition_mode(1) == "SIM"
    assert masslynx._acquisition_mode(9) == "MRM"   # MRM: chosen transitions
    assert masslynx._acquisition_mode(12) is None  # diode array: not an MS mode


def test_a_diode_array_axis_ignores_the_m_z_bin_width():
    """The DAD wavelength axis is in nanometres on a 1 nm step, whatever
    bin_width the caller passed for the MS channels in the same run."""
    import numpy as np
    for bin_width in (1.0, 0.05):
        datadir = rb.read("tests/inputs/violet.raw", bin_width=bin_width)
        labels = np.asarray(
            datadir.get_file("_FUNC003.DAT").ylabels, dtype=float)
        assert np.allclose(np.diff(labels), 1.0), bin_width
        # The MS channels in the same run do follow bin_width.
        ms = np.asarray(datadir.get_file("_FUNC001.DAT").ylabels, dtype=float)
        assert np.min(np.diff(ms)) <= bin_width


def test_the_uv_wavelength_step_is_not_the_ms_bin_width():
    from rainbow.waters.masslynx import (
        _UV_WAVELENGTH_STEP, _FUNC_TYPE_DIODE_ARRAY)

    assert _UV_WAVELENGTH_STEP == 1.0
    assert _FUNC_TYPE_DIODE_ARRAY == 12


def test_the_function_type_names_the_detector_and_the_ion_mode_its_polarity():
    # white.raw has no _extern.inf, which is where the polarity used to come
    # from, and with it the detector: its six MRM functions (type 9) were read
    # as UV. The first word of each _FUNCTNS.INF record states both the type
    # and the ion mode (bits 5-9: 8 = ES+, 9 = ES-).
    datadir = rb.read("tests/inputs/white.raw")
    got = [(f.detector, f.metadata.get("polarity"),
            f.metadata.get("acquisition_mode")) for f in datadir.datafiles]
    assert got == [("MS", "+", "MRM")] * 2 + [("MS", "-", "MRM")] * 4


@pytest.mark.parametrize("color", ["blue", "indigo", "violet"])
def test_the_ion_mode_agrees_with_extern_inf(color):
    # Where _extern.inf states each function's polarity, the ion mode in
    # _FUNCTNS.INF states the same one, and a diode array (type 12) none.
    from rainbow.waters import masslynx
    path = f"tests/inputs/{color}.raw"
    datadir = rb.read(path)
    words = masslynx._function_words(f"{path}/_FUNCTNS.INF",
                                     len(datadir.datafiles))
    for f, (func_type, ion_mode) in zip(datadir.datafiles, words):
        if func_type == masslynx._FUNC_TYPE_DIODE_ARRAY:
            assert f.detector == "UV" and "polarity" not in f.metadata
        else:
            assert f.detector == "MS"
            assert masslynx._ION_MODE_POLARITY[ion_mode] == \
                f.metadata["polarity"]


def test_mrm_function_with_only_zero_intensities(tmp_path):
    """A function with recorded zeros still has scans and transitions."""
    import numpy as np
    raw = _copy("white", tmp_path)
    path = os.path.join(raw, "_FUNC006.DAT")
    size = os.path.getsize(path)
    with open(path, "wb") as f:
        f.write(bytes(size))

    datafile = rb.read(raw).get_file("_FUNC006.DAT")
    np.testing.assert_allclose(datafile.ylabels, [70.81, 88.8])
    np.testing.assert_array_equal(datafile.data, np.zeros((366, 2)))


def test_an_mrm_function_states_each_transition():
    # Three transitions of one precursor were three columns all labelled
    # 112.97. Each column is labelled by its product and states its
    # transition, precursor and product, in column order.
    import numpy as np
    f = rb.read("tests/inputs/white.raw").get_file("_FUNC001.DAT")
    assert np.allclose(f.ylabels, [40.0, 52.9, 84.9])
    assert f.metadata["transitions"] == [
        {"precursor_mz": 112.97, "product_mz": 40.0},
        {"precursor_mz": 112.97, "product_mz": 52.9},
        {"precursor_mz": 112.97, "product_mz": 84.9}]
    f = rb.read("tests/inputs/white.raw").get_file("_FUNC005.DAT")
    assert [t["precursor_mz"] for t in f.metadata["transitions"]] == [
        98.8, 100.84, 100.84]


# NOT COVERED, and no bundled fixture can cover it: reading the axis from the
# declared function type rather than from the detector only changes an
# answer for a function that is (a) not type 12 and (b) in the 6/8 format,
# which is the only one that bins rather than taking its labels from
# _FUNCTNS.INF, and (c) has no polarity. Covering it needs a fixture that does
# not exist yet.


@pytest.mark.parametrize("func_type,detector,expected", [
    # A function the file calls a diode array is a wavelength axis whatever the
    # polarity metadata says.
    (12, 'UV', True),
    (12, 'MS', True),
    # Any other recorded type is m/z, and must stay subject to bin_width. This
    # is the MRM-without-polarity case: the polarity alone would call it UV and
    # silently exempt an m/z axis from the caller's binning.
    (0, 'UV', False),
    (6, 'UV', False),
    (6, 'MS', False),
    # With no recorded type there is nothing better than the polarity.
    (None, 'UV', True),
    (None, 'MS', False),
])
def test_the_wavelength_axis_rule(func_type, detector, expected):
    from rainbow.waters.masslynx import _is_wavelength_axis

    assert _is_wavelength_axis(func_type, detector) is expected


def test_a_diode_array_function_ignores_bin_width():
    # The rule's whole point: an m/z bin width must not merge DAD channels.
    # blue.raw's UV function is a real diode array, so a coarse bin_width must
    # leave its wavelength axis alone.
    import numpy as np
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        plain = rb.read("tests/inputs/blue.raw")
        coarse = rb.read("tests/inputs/blue.raw", bin_width=5.0)

    for a, b in zip(plain.datafiles, coarse.datafiles):
        if a.detector != 'UV':
            continue
        np.testing.assert_array_equal(np.asarray(a.ylabels, dtype=float),
                                      np.asarray(b.ylabels, dtype=float))


def _renamed_copy(source, target, rename):
    """A copy of a .raw folder with each file named rename(name)."""
    import os
    import shutil
    os.makedirs(target)
    for name in os.listdir(source):
        shutil.copyfile(os.path.join(source, name),
                        os.path.join(target, rename(name)))
    return str(target)


def test_a_raw_folder_named_in_another_case_reads_the_same(tmp_path):
    """Waters file names are matched regardless of case: a copy of indigo.raw
    whose folder and files are named in another case reads as indigo does."""
    import numpy as np
    original = rb.read("tests/inputs/indigo.raw")
    path = _renamed_copy("tests/inputs/indigo.raw", tmp_path / "INDIGO.RAW",
                         str.lower)
    copy = rb.read(path)
    assert sorted(f.name.lower() for f in copy.datafiles + copy.analog) == \
        sorted(f.name.lower() for f in original.datafiles + original.analog)
    for f in original.datafiles + original.analog:
        g = copy.get_file(f.name.lower())
        assert np.array_equal(g.xlabels, f.xlabels)
        assert np.array_equal(g.data, f.data)
    assert copy.metadata == original.metadata


def test_read_metadata_lists_data_files_whatever_their_case(tmp_path):
    """read_metadata finds the _FUNC and _CHRO files of a folder named in lower
    case, listed as they are on disk, as it does in upper case."""
    from rainbow import waters
    upper = waters.read_metadata("tests/inputs/indigo.raw")
    assert upper["datafiles"] == ["_FUNC001.DAT", "_CHRO001.DAT",
                                  "_CHRO002.DAT"]
    path = _renamed_copy("tests/inputs/indigo.raw", tmp_path / "indigo.raw",
                         str.lower)
    lower = waters.read_metadata(path)
    assert lower["datafiles"] == ["_func001.dat", "_chro001.dat",
                                  "_chro002.dat"]
    assert lower["metadata"] == upper["metadata"]


def test_requested_files_match_regardless_of_case(tmp_path):
    """waters.read and rb.read take requested_files in any case, on files named
    in any case."""
    from rainbow import waters
    path = _renamed_copy("tests/inputs/indigo.raw", tmp_path / "indigo.raw",
                         str.lower)
    for read in (waters.read, rb.read):
        datadir = read(path, requested_files=["_FUNC001.DAT"])
        assert [f.name for f in datadir.datafiles + datadir.analog] == \
            ["_func001.dat"]
    datadir = waters.read("tests/inputs/turquoise.raw",
                          requested_files=["_FUNC001.DAT"])
    assert [f.name for f in datadir.datafiles] == ["_func001.dat"]


def test_white_exports_each_mrm_transition_by_its_transition():
    # Every transition is exported as a mass chromatogram, named by its
    # precursor and product (two transitions of a function can share a
    # product), with the function's own retention times and counts.
    import numpy as np
    datadir = rb.read("tests/inputs/white.raw")
    got = rb.measurements(datadir)
    names = [m["identifier"] for m in got]
    assert len(names) == len(set(names)) == 15
    assert names[:3] == ["_FUNC001.DAT MRM 112.97 > 40",
                         "_FUNC001.DAT MRM 112.97 > 52.9",
                         "_FUNC001.DAT MRM 112.97 > 84.9"]
    assert "_FUNC005.DAT MRM 100.84 > 85.22" in names
    f = datadir.get_file("_FUNC001.DAT")
    one = got[1]
    assert one["mz"] == 52.9 and one["label"] == "_FUNC001.DAT (MRM 112.97 > 52.9)"
    assert np.allclose(one["values"], f.data[:, 1])
    assert np.allclose(one["times"], f.xlabels)


def test_a_function_nothing_names_states_no_detector(tmp_path):
    """Without _FUNCTNS.INF and without a polarity, a function is not called
    UV: its detector is unstated, its keys as recorded, and it stays among
    the run's datafiles (several columns: not an analog trace)."""
    import shutil
    src = "tests/inputs/turquoise.raw"
    dst = tmp_path / "bare.raw"
    shutil.copytree(src, dst)
    for name in ("_functns.inf", "_extern.inf"):
        (dst / name).unlink()
    datadir = rb.read(str(dst))
    func = datadir.get_file("_func001.dat")
    assert func.detector is None
    assert func in datadir.datafiles and func not in datadir.analog
    full = rb.read(src, bin_width="recorded").get_file("_func001.dat")
    assert len(func.ylabels) == len(full.ylabels)


def test_a_diode_array_nothing_names_stays_in_the_run(tmp_path):
    """violet.raw without _FUNCTNS.INF: its diode array (_FUNC003) has no
    polarity, so no detector is stated; it is still one of the run's
    datafiles, by no detector, its wavelengths as recorded, and the ASM
    export says why it carries no cube for it."""
    import shutil
    import warnings
    dst = tmp_path / "violet.raw"
    shutil.copytree("tests/inputs/violet.raw", dst)
    (dst / "_FUNCTNS.INF").unlink()
    datadir = rb.read(str(dst))
    func = datadir.get_file("_FUNC003.DAT")
    assert func.detector is None
    assert func in datadir.datafiles
    assert func.data.shape[1] > 1
    assert None not in datadir.by_detector
    assert {f.name for f in datadir.datafiles if f.detector == "MS"} == \
        {"_FUNC001.DAT", "_FUNC002.DAT"}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        datadir.to_asm()
    assert any("_FUNC003.DAT" in str(c.message) and "states no detector"
               in str(c.message) for c in caught)


@pytest.mark.parametrize("tabs", ["\t", "\t\t\t"])
@pytest.mark.parametrize("parameter_file_line", [True, False])
def test_the_polarity_line_reads_however_it_is_laid_out(tmp_path, tabs,
                                                        parameter_file_line):
    """_extern.inf's Polarity line reads with one tab or three before its
    value, and whether or not a "Parameter File -" line comes between it and
    "Instrument Parameters" (#74: a single tab right after the trigger once
    raised an IndexError)."""
    import shutil
    source = os.path.join("tests", "inputs", "violet.raw")
    expected = [f.metadata.get("polarity") for f in rb.read(source).datafiles]
    raw = tmp_path / "violet.raw"
    shutil.copytree(source, raw)
    extern = raw / "_extern.inf"
    lines = extern.read_bytes().decode("ascii", "ignore").splitlines()
    out = []
    for line in lines:
        if line.startswith("Parameter File -") and not parameter_file_line:
            continue
        if line.startswith("Polarity"):
            line = "Polarity" + tabs + line.split("\t")[-1].strip()
        out.append(line)
    extern.write_bytes("\r\n".join(out).encode("ascii"))
    got = [f.metadata.get("polarity") for f in rb.read(str(raw)).datafiles]
    assert got == expected and "-" in got


"""
Functions that record no data, and functions read unbinned (bin_width=None).

"""


def _copy(color, tmp_path):
    return _renamed_copy(f"tests/inputs/{color}.raw",
                         tmp_path / f"{color}.raw", lambda name: name)


def _empty_function(raw, root, how):
    """Empties function `root` of a .raw copy in one of the ways an
    acquisition stopped early leaves one: no .IDX record at all, .IDX records
    whose scans hold no pair (offsets and counts zero, as MassLynx leaves
    them), or .IDX records whose pairs were never written to the .DAT."""
    import os
    import numpy as np
    idx, dat = (os.path.join(raw, root + ext) for ext in ('.IDX', '.DAT'))
    if how == 'no records':
        open(idx, 'wb').close()
    elif how == 'no pairs':
        with open(idx, 'rb') as f:
            records = np.frombuffer(f.read(), np.uint8).reshape(-1, 22).copy()
        records[:, 0:8] = 0         # each scan's offset and pair count
        with open(idx, 'wb') as f:
            f.write(records.tobytes())
    open(dat, 'wb').close()


_EMPTY_WAYS = ['no records', 'no pairs', 'pairs never written']


@pytest.mark.parametrize("how", _EMPTY_WAYS)
def test_a_function_with_no_data_is_skipped_and_the_rest_read(tmp_path, how):
    """One function with no data used to make the whole run unreadable (a
    ValueError from an empty .IDX, an IndexError from scans without pairs).
    It is skipped with a warning, and every other function reads as before."""
    import numpy as np
    original = rb.read("tests/inputs/violet.raw")
    raw = _copy("violet", tmp_path)
    _empty_function(raw, '_FUNC002', how)

    with pytest.warns(UserWarning, match="_FUNC002.DAT .* records no data"):
        copy = rb.read(raw)

    names = [f.name for f in original.datafiles + original.analog]
    assert [f.name for f in copy.datafiles + copy.analog] == \
        [name for name in names if name != '_FUNC002.DAT']
    for f in copy.datafiles + copy.analog:
        g = original.get_file(f.name)
        assert f.detector == g.detector
        assert np.array_equal(f.xlabels, g.xlabels)
        assert np.array_equal(f.ylabels, g.ylabels)
        assert np.array_equal(f.data, g.data)


@pytest.mark.parametrize("how", _EMPTY_WAYS)
def test_a_function_with_no_data_parses_as_empty(tmp_path, how):
    """parse_funcidx states no format for a function with no data, and
    parse_function returns it with no columns (or pairs) at the times its
    .IDX lists, binned or not."""
    import os
    import numpy as np
    from rainbow.waters import masslynx
    raw = _copy("violet", tmp_path)
    idx = os.path.join(raw, '_FUNC002.IDX')
    listed = masslynx.parse_funcidx(idx)[0]
    _empty_function(raw, '_FUNC002', how)
    scans = 0 if how == 'no records' else listed.size

    times, pair_counts, bytes_per_pair = masslynx.parse_funcidx(idx)
    assert bytes_per_pair is None
    assert times.size == pair_counts.size == scans

    path = os.path.join(raw, '_FUNC002.DAT')
    binned = masslynx.parse_function(path, 0, 1.0, '+', None, 0)
    assert binned.detector == 'MS'
    assert binned.xlabels.size == scans
    assert binned.ylabels.size == 0 and binned.data.shape == (scans, 0)
    # The dtype a binned read gives when there are pairs.
    assert binned.data.dtype == np.int64
    unbinned = masslynx.parse_function(path, 0, None, '+', None, 0)
    assert isinstance(unbinned, masslynx.PerScanDataFile)
    assert unbinned.xlabels.size == scans
    assert unbinned.mz.size == 0 and not unbinned.pair_counts.any()


def test_a_run_whose_only_spectrum_has_no_data_reads_without_it(tmp_path):
    """A run stopped before its one function recorded anything reads with no
    spectra and a warning, rather than raising."""
    raw = _copy("indigo", tmp_path)
    _empty_function(raw, '_FUNC001', 'no records')
    with pytest.warns(UserWarning, match="records no data"):
        datadir = rb.read(raw)
    assert datadir.datafiles == []
    assert [f.name for f in datadir.analog] == ['_CHRO001.DAT', '_CHRO002.DAT']


def _cut_short(raw, root, scan, fraction=0.5):
    """Cuts function `root`'s .DAT in a .raw copy partway through scan
    `scan`, as an acquisition stopped while writing it leaves it: the .IDX
    still lists every scan. Returns the bytes per pair."""
    import os
    from rainbow.waters import masslynx
    idx, dat = (os.path.join(raw, root + ext) for ext in ('.IDX', '.DAT'))
    _, pair_counts, bytes_per_pair = masslynx.parse_funcidx(idx)
    start = int(pair_counts[:scan].sum()) * bytes_per_pair
    cut = start + int(pair_counts[scan] * fraction) * bytes_per_pair + 1
    with open(dat, 'rb') as f:
        kept = f.read()[:cut]
    with open(dat, 'wb') as f:
        f.write(kept)
    return bytes_per_pair


@pytest.mark.parametrize("color, root, scan", [
    ("violet", "_FUNC002", 40),   # 6 bytes per pair
    ("blue", "_FUNC001", 25),     # 8 bytes per pair
])
def test_a_function_cut_short_keeps_its_scans_written_in_full(
        tmp_path, color, root, scan):
    """An acquisition stopped while writing a .DAT left a format worked out
    from its size wrong (-3, 0, ...), and the whole run raised. The scans'
    offsets give the format; the scans written in full read, the rest are
    dropped with a warning, and the run's other functions read as before."""
    import os
    import numpy as np
    from rainbow.waters import masslynx
    name = root + '.DAT'
    original = rb.read(f"tests/inputs/{color}.raw")
    path, polarity, calib, func_type = _function_args(color, name)
    whole = masslynx.parse_function(path, 0, None, polarity, calib, func_type)
    raw = _copy(color, tmp_path)
    bytes_per_pair = _cut_short(raw, root, scan)

    with pytest.warns(UserWarning,
                      match=f"{name} ends partway .* first {scan} of"):
        times, pair_counts, found = masslynx.parse_funcidx(
            os.path.join(raw, root + '.IDX'))
    assert found == bytes_per_pair and times.size == pair_counts.size == scan

    with pytest.warns(UserWarning, match="ends partway"):
        cut = masslynx.parse_function(os.path.join(raw, name), 0, None,
                                      polarity, calib, func_type)
    kept = int(whole.pair_counts[:scan].sum())
    assert np.array_equal(cut.xlabels, whole.xlabels[:scan])
    assert np.array_equal(cut.mz, whole.mz[:kept])
    assert np.array_equal(cut.intensities, whole.intensities[:kept])

    with pytest.warns(UserWarning, match="ends partway"):
        copy = rb.read(raw)
    assert [f.name for f in copy.datafiles + copy.analog] == \
        [f.name for f in original.datafiles + original.analog]
    for f in copy.datafiles + copy.analog:
        g = original.get_file(f.name)
        if f.name == name:
            assert f.data.shape[0] == scan
            assert np.array_equal(f.xlabels, g.xlabels[:scan])
            continue
        assert np.array_equal(f.xlabels, g.xlabels)
        assert np.array_equal(f.ylabels, g.ylabels)
        assert np.array_equal(f.data, g.data)


def test_a_function_cut_short_in_its_first_scan_records_no_data(tmp_path):
    """Cut short before its first scan was written in full, a function holds
    no scan to read, and it is skipped as one with no data."""
    raw = _copy("violet", tmp_path)
    _cut_short(raw, '_FUNC002', 0)
    with pytest.warns(UserWarning) as caught:
        copy = rb.read(raw)
    messages = [str(w.message) for w in caught]
    assert any("_FUNC002.DAT ends partway" in m for m in messages)
    assert any("_FUNC002.DAT" in m and "records no data" in m
               for m in messages)
    assert '_FUNC002.DAT' not in [f.name for f in copy.datafiles]


def _function_args(color, name):
    """(path, polarity, calibration, function type) of a fixture's function,
    as parse_spectrum gives them to parse_function."""
    import os
    from rainbow.waters import masslynx
    raw = f"tests/inputs/{color}.raw"
    funcs = sorted(f for f in os.listdir(raw) if
                   f.upper().startswith('_FUNC') and f.upper().endswith('.DAT'))
    index = funcs.index(name)
    words = masslynx._function_words(
        masslynx._find_file_path(raw, '_FUNCTNS.INF'), len(funcs))
    func_type, ion_mode = words[index]
    calibs = []
    header = masslynx._find_file_path(raw, '_HEADER.TXT')
    with open(header) as f:
        for line in f.read().splitlines():
            if line.startswith("$$ Cal Function"):
                calibs.append([float(n) for n in
                               line.split(': ')[1].split(',')[:-1]])
    calib = calibs[index] if index < len(calibs) else None
    polarity = masslynx._ION_MODE_POLARITY.get(ion_mode)
    return os.path.join(raw, name), polarity, calib, func_type


def _both_reads(color, name):
    """A fixture function parsed at the default 1 Da, and unbinned."""
    from rainbow.waters import masslynx
    path, polarity, calib, func_type = _function_args(color, name)
    return (masslynx.parse_function(path, 0, 1.0, polarity, calib, func_type),
            masslynx.parse_function(path, 0, None, polarity, calib, func_type))


@pytest.mark.parametrize("color, name", [
    ("blue", "_FUNC001.DAT"),       # 8-byte format
    ("violet", "_FUNC001.DAT"),     # 6-byte format
    ("violet", "_FUNC002.DAT"),
])
def test_an_ms_function_read_unbinned_keeps_each_scans_pairs(color, name):
    """bin_width=None returns each scan's pairs as decoded: binning them is
    exactly the default read, and their m/z are calibrated, not rounded."""
    import numpy as np
    from rainbow._binning import bin_datapairs
    from rainbow.waters import masslynx
    binned, unbinned = _both_reads(color, name)

    assert isinstance(unbinned, masslynx.PerScanDataFile)
    assert unbinned.detector == binned.detector == 'MS'
    assert unbinned.metadata == binned.metadata
    assert np.array_equal(unbinned.xlabels, binned.xlabels)
    assert unbinned.pair_counts.size == unbinned.xlabels.size
    assert unbinned.mz.size == unbinned.intensities.size == \
        unbinned.pair_counts.sum() > 0
    assert unbinned.mz.dtype == unbinned.intensities.dtype == np.float64

    ylabels, data = bin_datapairs(unbinned.mz, unbinned.intensities,
                                  unbinned.pair_counts, 1.0,
                                  display_precision=0)
    assert np.array_equal(ylabels, binned.ylabels)
    assert np.array_equal(data, binned.data)

    # One scan at a time, the same pairs.
    start = unbinned.pair_counts[:3].sum()
    mz, intensities = unbinned.scan(3)
    assert mz.size == intensities.size == unbinned.pair_counts[3]
    assert np.array_equal(mz, unbinned.mz[start:start + mz.size])
    assert np.array_equal(intensities,
                          unbinned.intensities[start:start + mz.size])
    assert np.array_equal(unbinned.mass_labels(3), mz)
    # A negative index counts from the last scan, as for a list.
    last = unbinned.pair_counts.size - 1
    for got, want in [(unbinned.scan(-1), unbinned.scan(last)),
                      (unbinned.scan(-2), unbinned.scan(last - 1))]:
        assert got[0].size > 0
        assert np.array_equal(got[0], want[0])
        assert np.array_equal(got[1], want[1])
    assert np.array_equal(unbinned.mass_labels(-1),
                          unbinned.mass_labels(last))
    for i in (last + 1, -(last + 2)):
        with pytest.raises(IndexError):
            unbinned.scan(i)
        with pytest.raises(IndexError):
            unbinned.mass_labels(i)
    assert not np.array_equal(unbinned.mz, np.round(unbinned.mz))
    # There is no shared axis to give.
    with pytest.raises(AttributeError, match="shared m/z axis"):
        unbinned.ylabels
    with pytest.raises(AttributeError, match="shared m/z axis"):
        unbinned.data


def test_unbinned_intensities_keep_their_fractions():
    """The binned matrix is integer, so it drops the fraction of each 8-byte
    intensity; read unbinned, the fractions are kept."""
    import numpy as np
    _, unbinned = _both_reads("blue", "_FUNC001.DAT")
    assert np.any(unbinned.intensities != np.round(unbinned.intensities))


@pytest.mark.parametrize("color, name", [
    ("blue", "_FUNC002.DAT"),
    ("violet", "_FUNC003.DAT"),
])
def test_a_diode_array_read_unbinned_keeps_its_wavelengths(color, name):
    """A diode array read with bin_width=None keeps its matrix, on the
    wavelengths it records, unrounded; the absorbances are those of the
    default read, which rounds the wavelengths to whole nanometres."""
    import numpy as np
    binned, unbinned = _both_reads(color, name)

    assert type(unbinned) is rb.DataFile and unbinned.detector == 'UV'
    assert unbinned.data.dtype == np.float64
    assert unbinned.ylabels.size == binned.ylabels.size
    assert np.array_equal(np.rint(unbinned.ylabels), binned.ylabels)
    assert not np.array_equal(unbinned.ylabels, binned.ylabels)
    assert np.array_equal(unbinned.data, binned.data)

    # Labels only: the same wavelengths, and no matrix built.
    from rainbow.waters import masslynx
    path, polarity, calib, func_type = _function_args(color, name)
    labels = masslynx.parse_function(path, 0, None, polarity, calib,
                                     func_type, labels_only=True)
    assert np.array_equal(labels.ylabels, unbinned.ylabels)
    assert labels.data.shape == (unbinned.xlabels.size, 0)


@pytest.mark.parametrize("color, name", [
    ("indigo", "_FUNC001.DAT"),     # 2-byte format (SIR)
    ("white", "_FUNC001.DAT"),      # 4-byte format (MRM)
])
def test_formats_with_a_stated_axis_read_the_same_unbinned(color, name):
    """The 2- and 4-byte formats take their m/z from _FUNCTNS.INF and are
    never binned, so bin_width=None changes nothing."""
    import numpy as np
    binned, unbinned = _both_reads(color, name)
    assert type(unbinned) is rb.DataFile
    assert np.array_equal(unbinned.ylabels, binned.ylabels)
    assert np.array_equal(unbinned.data, binned.data)
