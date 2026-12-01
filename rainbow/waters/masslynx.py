""" 
Methods for parsing Waters Masslynx files. 

Patched to support case-insensitive filenames (e.g. Perkin-Elmer GC-MS).

"""
import operator
import os
import re
import warnings
import numpy as np
from rainbow.datafile import DataFile
from rainbow._binning import RECORDED, bin_datapairs
from rainbow._optics import excitation_emission
# pandas is imported where it is used, not here. It is the single largest cost
# in importing rainbow, and only this module's transition table needs it, so
# paying for it on every import would tax every read that never touches one.
# matplotlib is deferred the same way, in datafile.plot.


# A UV function records one absorbance per whole nanometre, so its ylabels are
# laid out on a 1 nm grid whatever m/z bin_width the caller asked for.
_UV_WAVELENGTH_STEP = 1.0

# Lookup tables for the per-pair exponents in the 6-byte _FUNC.DAT format.
# Both exponents come from small bit-fields, so indexing a table is much
# faster than np.power over the whole pair array - with identical values.
_FUNC6_KEY_POW2 = 2.0 ** (np.arange(32) - 23)  # 2 ** (((raw & 0x1F0) >> 4) - 23)
_FUNC6_VAL_POW4 = (4 ** np.arange(16)).astype(np.int64)  # 4 ** (raw & 0xF)

# _FUNCTNS.INF holds one 416-byte record per function, in funcdat order. Its
# first little-endian 16-bit word states the function: the low 5 bits are the
# MassLynx function-type code (0 = MS scan, 1 = SIR = Waters' name for SIM,
# 9 = MRM, 12 = diode array), bits 5-9 the ion mode the function ran in (see
# _ION_MODE_POLARITY), and the bits above them acquisition flags.
_FUNCTNS_RECORD = 32 * 13
_FUNC_TYPE_MASK = 0x1F
_ION_MODE_SHIFT = 5
_ION_MODE_MASK = 0x1F
_FUNC_TYPE_MS_SCAN = 0
_FUNC_TYPE_SIR = 1
# MRM: each scan reads the transitions it was set, its axis the product m/z of
# each.
_FUNC_TYPE_MRM = 9
# Diode array: the one function type whose axis is wavelength and whose
# detector is UV. Any other recorded type is a mass spectrometer's function.
_FUNC_TYPE_DIODE_ARRAY = 12
# The polarity of each MassLynx ion mode the bundled runs record, as their
# _extern.inf states it where it has one (blue, indigo, violet, turquoise):
# 0 = EI+, 8 = ES+, 9 = ES-. A mode outside these leaves the polarity unstated.
_ION_MODE_POLARITY = {0: '+', 8: '+', 9: '-'}


def _find_file(directory, target_name):
    """
    Case-insensitive file lookup in a directory.

    Args:
        directory (str): Path to the directory.
        target_name (str): Filename to search for (case-insensitive).

    Returns:
        The actual filename as it exists on disk, or None if not found.

    """
    target_lower = target_name.lower()
    for fn in os.listdir(directory):
        if fn.lower() == target_lower:
            return fn
    return None


def _find_file_path(directory, target_name):
    """
    Case-insensitive file lookup that returns the full path.

    Args:
        directory (str): Path to the directory.
        target_name (str): Filename to search for (case-insensitive).

    Returns:
        Full path to the file, or None if not found.

    """
    fn = _find_file(directory, target_name)
    if fn is not None:
        return os.path.join(directory, fn)
    return None


class PerScanDataFile(DataFile):
    """
    A Waters function read unbinned (``bin_width=None``): each scan its own
    list of data pairs, as the _FUNC .DAT stores them.

    A scan holds only the pairs MassLynx wrote for it, at calibrated m/z that
    differ from scan to scan, so there is no single m/z axis and no
    rectangular matrix, as for an Agilent centroid
    (:class:`~rainbow.agilent.masshunter.CentroidDataFile`). Read one scan
    with :meth:`scan` or :meth:`mass_labels`, or every pair at once from the
    flat arrays. Reading ``ylabels`` (or ``data``) raises; read with a
    ``bin_width`` for the (lossy) shared-grid DataFile instead.

    Attributes:
        xlabels (numpy.ndarray): Retention time of each scan.
        pair_counts (numpy.ndarray): Number of pairs in each scan.
        mz (numpy.ndarray): float64 m/z of every pair, scan after scan.
        intensities (numpy.ndarray): float64 intensity of every pair, as
            decoded (nothing summed or truncated).

    """
    # Only the pairs MassLynx kept are stored, so the gaps within a scan are
    # not a grid.
    _per_scan_axis_is_a_grid = False

    def __init__(self, path, detector, xlabels, mz, intensities, pair_counts,
                 metadata):
        if detector not in {'MS', None}:
            raise Exception("Wrong argument parameters for PerScanDataFile.")
        self.name = os.path.basename(path)
        self.detector = detector
        self.xlabels = xlabels
        self.pair_counts = np.asarray(pair_counts, dtype=np.int64)
        self.mz = np.asarray(mz, dtype=np.float64)
        self.intensities = np.asarray(intensities, dtype=np.float64)
        if self.pair_counts.size != xlabels.size or \
                self.mz.size != self.pair_counts.sum() or \
                self.intensities.size != self.mz.size:
            raise Exception("Wrong argument parameters for PerScanDataFile.")
        self._starts = np.concatenate(
            ([0], np.cumsum(self.pair_counts)))
        self.metadata = metadata

    def _no_shared_axis(self, what):
        return AttributeError(
            f"{what} needs one shared m/z axis, but a Waters function read "
            "with bin_width=None keeps each scan's own pairs. Use scan(i) or "
            "mass_labels(i) for one scan, or the flat mz, intensities and "
            "pair_counts; or read with a bin_width for the (lossy) "
            "shared-grid DataFile.")

    @property
    def ylabels(self):
        raise self._no_shared_axis("ylabels")

    @property
    def data(self):
        raise self._no_shared_axis("data")

    def extract_traces(self, labels=None):
        raise self._no_shared_axis("extract_traces")

    def export_csv(self, filename, labels=None, delim=','):
        raise self._no_shared_axis("export_csv")

    def to_csvstr(self, labels=None, delim=','):
        raise self._no_shared_axis("to_csvstr")

    def plot(self, label, **kwargs):
        raise self._no_shared_axis("plot")

    def _bounds(self, i):
        """ Where scan ``i``'s pairs start and end in the flat arrays. A
        negative ``i`` counts from the last scan, as for a list. """
        n = self.pair_counts.size
        index = operator.index(i)
        if index < 0:
            index += n
        if not 0 <= index < n:
            raise IndexError(f"scan {i} is out of range for {n} scans")
        return self._starts[index], self._starts[index + 1]

    def mass_labels(self, i):
        """ The m/z of the pairs in scan ``i``. """
        start, end = self._bounds(i)
        return self.mz[start:end]

    def scan(self, i):
        """ Scan ``i`` as ``(m/z, intensity)``: its pairs, no binning. """
        start, end = self._bounds(i)
        return self.mz[start:end], self.intensities[start:end]

    def get_info(self):
        return f"\n{'-' * len(self.name)}\n" \
               f"{self.name}\n" \
               f"{'-' * len(self.name)}\n" \
               f"Detector: {self.detector}\n" \
               f"Xlabels: {self.xlabels}\n" \
               f"Unbinned: {len(self.xlabels)} scans, {self.mz.size} pairs " \
               f"(use scan(i)/mass_labels(i))\n" \
               f"Metadata: {self.metadata}\n"


def _records_no_data(datafile):
    """Whether a parsed function holds not one data pair."""
    if isinstance(datafile, PerScanDataFile):
        return datafile.mz.size == 0
    return datafile.ylabels.size == 0


"""
SPECTRUM PARSING METHODS

"""


def parse_spectrum(path, display_precision=0, bin_width=1.0,
                   requested_files=None, labels_only=False):
    """
    Finds and parses Waters UV and MS spectra from a .raw directory.

    IMPORTANT: The HRMS data format is not supported. \
        It can be differentiated from low resolution MS data using the \
        _extern.inf or _FUNC .IDX files.

    Args:
        path (str): Path to the .raw directory.
        display_precision (int, optional): Decimals for displayed ylabels.
        bin_width (float, 'recorded' or None, optional): m/z bin width for
            MS binning. None bins nothing (see :func:`parse_function`).
        requested_files (list, optional): List of filenames to parse.

    A function that records no data (an acquisition stopped before it
    reached it) is skipped with a warning, so the run's other functions
    still read.
    
    Returns:
        List with a DataFile for each parsed spectrum.  

    """
    datafiles = []

    # There is MS spectrum data if and only if there is an _extern.inf file.
    # The file stores information about each MS spectrum, like polarity.
    # Future work may find useful metadata there. 
    polarities = []
    calib_nums = []
    extern_inf = _find_file(path, '_extern.inf')
    if extern_inf is not None:
        # Parse MS polarities from _extern.inf. 
        with open(os.path.join(path, extern_inf), 'rb') as f:
            lines = f.read().decode('ascii', 'ignore').splitlines()
        for i in range(len(lines)):
            # Waters format: "Instrument Parameters" trigger
            if lines[i].startswith("Instrument Parameters"):
                # The Polarity line follows the trigger, after a
                # "Parameter File -" line where there is one. Its value is
                # the last tab-separated field, however many tabs come
                # before it (one, or three in some exports).
                after = lines[i + 1:i + 3]
                found = [l for l in after if l.startswith("Polarity")]
                value = found[0].split('\t')[-1].strip() if found else ''
                if not value:
                    raise Exception("Waters HRMS data is not supported.")
                polarities.append(value[-1])
            # PE/TurboMass format: "Function N:" trigger
            elif re.match(r'^Function\s+\d+', lines[i]):
                for j in range(i + 1, min(i + 5, len(lines))):
                    if lines[j].strip().startswith("Polarity"):
                        pol_value = lines[j].split('\t')[-1].strip()
                        polarity = pol_value[-1]  # last char: + or -
                        polarities.append(polarity)
                        break

        # Parse mz calibration values from _HEADER.txt. 
        # There are a separate list of values for each MS spectrum. 
        # PE exports may omit _HEADER.TXT; skip calibration instead of failing.
        header_txt = _find_file_path(path, '_HEADER.TXT')
        if header_txt is not None:
            with open(header_txt, 'r') as f:
                lines = f.read().splitlines()
            for line in lines:
                if not line.startswith("$$ Cal Function"):
                    continue
                calib_nums.append(
                    [float(num) for num in line.split(': ')[1].split(',')[:-1]])

    # The raw spectrum data is stored in _FUNC .DAT files. 
    # Each MS spectrum has an assigned polarity, 
    #     but may not have calibration values.
    funcdat_files = sorted(
        fn for fn in os.listdir(path)
        if re.match(r'^_FUNC\d{3}\.DAT$', fn, re.IGNORECASE))
    # Waters validates _FUNCTNS.INF size; PE exports may omit this file entirely.
    functns_inf = _find_file_path(path, '_FUNCTNS.INF')
    words = []
    if functns_inf is not None:
        assert (os.path.getsize(functns_inf) == 32 * 13 * len(funcdat_files))
        words = _function_words(functns_inf, len(funcdat_files))
    func_types = [func_type for func_type, _ in words]
    for funcdat_index, funcdat_file in enumerate(funcdat_files):
        if requested_files and funcdat_file.lower() not in requested_files:
            continue
        polarity = None
        calib = None
        # polarities/calib_nums may be shorter than funcdat_files when metadata
        # is missing or only partially parsed; spectra parse without calib/polarity.
        if funcdat_index < len(polarities):
            polarity = polarities[funcdat_index]
            if funcdat_index < len(calib_nums):
                calib = calib_nums[funcdat_index]
        func_type, ion_mode = (words[funcdat_index]
                               if funcdat_index < len(words) else (None, None))
        # Where _extern.inf states no polarity, the function's own ion mode
        # does (a diode array has none).
        if not polarity and func_type not in (None, _FUNC_TYPE_DIODE_ARRAY):
            polarity = _ION_MODE_POLARITY.get(ion_mode)
        datafile = parse_function(
            os.path.join(path, funcdat_file), display_precision, bin_width,
            polarity, calib, func_type, labels_only)
        if _records_no_data(datafile):
            # An acquisition stopped early can leave a function with no scans
            # (or none with data). Skipped, so the run's other functions read.
            warnings.warn(
                f"{funcdat_file} in {os.path.basename(path)} records no data "
                f"and is skipped.")
            continue
        # Tag the MS acquisition mode (SIM vs scan) from the function type, so a
        # SIR (Waters' SIM) channel is distinguishable from a full scan.
        if datafile.detector == 'MS' and funcdat_index < len(func_types):
            mode = _acquisition_mode(func_types[funcdat_index])
            if mode:
                datafile.metadata['acquisition_mode'] = mode
        datafiles.append(datafile)
    return datafiles


def _function_words(functns_inf_path, count):
    """(function-type code, ion mode) of each function, in funcdat order, from
    the first 16-bit word of its _FUNCTNS.INF record."""
    try:
        with open(functns_inf_path, 'rb') as f:
            data = f.read()
    except OSError:
        return []
    words = []
    for index in range(count):
        offset = index * _FUNCTNS_RECORD
        if offset + 2 > len(data):
            break
        word = int.from_bytes(data[offset:offset + 2], 'little')
        words.append((word & _FUNC_TYPE_MASK,
                      (word >> _ION_MODE_SHIFT) & _ION_MODE_MASK))
    return words


def _function_types(functns_inf_path, count):
    """The MassLynx function-type code of each function, in funcdat order."""
    return [func_type for func_type, _ in
            _function_words(functns_inf_path, count)]


def _acquisition_mode(func_type):
    """``'SIM'``, ``'MRM'`` or ``'Scan'`` for an MS function type, or None if
    unrecognized.

    SIR (Selected Ion Recording) is Waters' SIM. A plain MS scan is a scan. MRM
    monitors chosen transitions, as SIM does ions. Other MS modes
    (parent/daughter scans) are left untagged so the exporter falls back to
    treating only single-ion data as SIM.
    """
    return {_FUNC_TYPE_SIR: 'SIM', _FUNC_TYPE_MRM: 'MRM',
            _FUNC_TYPE_MS_SCAN: 'Scan'}.get(func_type)


def parse_function(path, display_precision=0, bin_width=1.0, polarity=None,
                   calib=None, func_type=None, labels_only=False):
    """
    Parses data for a Waters function. 

    Each function corresponds to a MS or UV spectrum. \
        The data is extracted from numbered _FUNC .IDX and _FUNC .DAT files.

    IMPORTANT: There are multiple data formats for Waters spectra that are \
        differentiated by the number of bytes used to store each data pair. \
        This program only supports the 2, 6, and 8 byte formats. 

    With ``bin_width=None`` nothing is binned. An m/z function in the 6- or
    8-byte format comes back as a :class:`PerScanDataFile`, each scan its own
    list of calibrated m/z and intensities as decoded; a diode array as a
    DataFile on the wavelengths it records, unrounded, with float absorbances.
    The 2- and 4-byte formats (SIR, MRM) take their axis from _FUNCTNS.INF and
    are never binned, so they read the same either way.

    A function that records no data (see :func:`parse_funcidx`) reads as
    one with no columns (or, per scan, no pairs) at the times its .IDX lists.

    Args:
        path (str): Path to the _FUNC .DAT file.
        display_precision (int, optional): Decimals to round the displayed
            ylabels to. Cosmetic; bin_width is the lossy control.
        bin_width (float, 'recorded' or None, optional): m/z bin width (see
            :func:`rainbow.read`). None keeps each scan's pairs as decoded.
        polarity (str, optional): Polarity of the spectrum.
        calib (list, optional): Float calibration values of the spectrum.
    
    Returns:
        DataFile with MS or UV spectrum data. 

    """
    # Extract the retention times, "pair" counts,
    #     and _FUNC .DAT data format from the _FUNC .IDX file.
    # A "pair" refers to a data pair of mz-intensity or wavelength-absorbance.
    dat_dir = os.path.dirname(path)
    dat_base = os.path.basename(path)
    root, _ = os.path.splitext(dat_base)
    idx_path = _find_file_path(dat_dir, root + '.IDX')
    if idx_path is None:
        idx_path = path[:-3] + 'IDX'  # fallback to original behavior
    times, pair_counts, bytes_per_pair = parse_funcidx(idx_path)
    if bytes_per_pair is not None and bytes_per_pair not in {2, 4, 6, 8}:
        raise Exception(
            f"The {bytes_per_pair}-bytes format is not supported.")

    # Extract the ylabels and data values from the _FUNC .DAT file. 
    parse_funcdat = parse_funcdat2
    if bytes_per_pair == 6:
        parse_funcdat = parse_funcdat6
    elif bytes_per_pair == 8:
        parse_funcdat = parse_funcdat8
    elif bytes_per_pair == 4:
        parse_funcdat = parse_funcdat4
    # The function type says which detector recorded the function: only a
    # diode array is UV. Without _FUNCTNS.INF (PE exports), a function
    # _extern.inf gives a polarity is MS (a polarity is an ion source's); one
    # with neither states no detector, and it is left unstated (None) rather
    # than guessed, which DataDirectory files with the analog channels.
    if func_type is not None:
        detector = 'UV' if func_type == _FUNC_TYPE_DIODE_ARRAY else 'MS'
    else:
        detector = 'MS' if polarity else None
    metadata = {'polarity': polarity} if polarity and detector == 'MS' else {}
    if func_type == _FUNC_TYPE_DIODE_ARRAY:
        # the function type states the detector: MassLynx's diode array
        metadata['device_type'] = 'diode array detector'

    # bin_width is an m/z control, so it only applies to the m/z functions. A
    # wavelength axis binned to an m/z width would quietly merge DAD channels
    # (at bin_width=5.0 a 190-wavelength trace came back as 39, five nanometres
    # to a column), and nothing warns about it: the too-fine-bin_width check
    # only looks at MS files. An axis whose detector is unstated is not known
    # to be either, so no width applies: its keys are taken as recorded.
    is_wavelength = _is_wavelength_axis(func_type, detector)

    per_scan = bin_width is None and not is_wavelength

    if bytes_per_pair is None:
        # Nothing recorded: no pairs to read, whatever the .IDX counted.
        pair_counts = np.zeros(times.size, dtype=np.uint32)
        if per_scan:
            return PerScanDataFile(path, detector, times, np.empty(0),
                                   np.empty(0), pair_counts, metadata)
        # The dtype a read of pairs would have given: a binned matrix is
        # int64, an unbinned one float64.
        dtype = np.float64 if bin_width is None else np.int64
        return DataFile(path, detector, times, np.empty(0),
                        np.zeros((times.size, 0), dtype=dtype), metadata)

    if bin_width is None and parse_funcdat in _DECODERS:
        # Unbinned: the pairs as decoded. A diode array records the same
        # wavelengths in every scan, so it keeps its matrix, with a column
        # for each wavelength exactly as stored, and absorbances as floats.
        keys, values = _DECODERS[parse_funcdat](path, pair_counts, calib)
        if per_scan:
            return PerScanDataFile(path, detector, times, keys, values,
                                   pair_counts, metadata)
        ylabels, data = bin_datapairs(keys, values, pair_counts, RECORDED,
                                      data_dtype=np.float64,
                                      labels_only=labels_only)
        return DataFile(path, detector, times, ylabels, data, metadata)

    width = (_UV_WAVELENGTH_STEP if is_wavelength
             else RECORDED if detector is None else bin_width)
    ylabels, data = parse_funcdat(
        path, pair_counts, display_precision, width, calib, labels_only)

    # An MRM function's columns are its transitions. _FUNCTNS.INF states each
    # one's precursor (read above as the labels) and product; the product is
    # the ion each column measured, so it labels the column, and each
    # column's transition is stated in column order.
    if func_type == _FUNC_TYPE_MRM and parse_funcdat in (
            parse_funcdat2, parse_funcdat4):
        transitions = _mrm_transitions(dat_dir, root)
        if transitions is not None and len(transitions) == len(ylabels):
            ylabels = np.array([t['product_mz'] for t in transitions])
            metadata['transitions'] = transitions

    return DataFile(path, detector, times, ylabels, data, metadata)


def _mrm_transitions(dat_dir, root):
    """
    Each transition an MRM function monitored, in column order:
    ``{'precursor_mz', 'product_mz'}``, from its _FUNCTNS.INF record (the
    precursors' block at offset 160, the products' at 288).

    Args:
        dat_dir (str): The .raw directory.
        root (str): The function's file stem (``_FUNC001``).

    Returns:
        List of dictionaries, or None without _FUNCTNS.INF.

    """
    inf_path = _find_file_path(dat_dir, '_FUNCTNS.INF')
    if inf_path is None:
        return None
    func_index = int(re.findall(r"\d+", root)[0]) - 1
    precursors = parse_funcinf(inf_path)[func_index]
    products = parse_funcinf_q3(inf_path)[func_index]
    used = precursors != 0.0
    # float32 as stored, given as the shortest decimal that reads back to it.
    return [{'precursor_mz': float(str(p)), 'product_mz': float(str(q))}
            for p, q in zip(precursors[used], products[used])]


def _is_wavelength_axis(func_type, detector):
    """Whether a function's y-axis is wavelength rather than m/z.

    The recorded function type decides it where there is one: only a function
    the file calls a diode array is treated as wavelength. Without a type
    (no _FUNCTNS.INF), the detector decides, as the polarity named it; an
    unstated detector (None) is not known to be wavelength.
    """
    if func_type is not None:
        return func_type == _FUNC_TYPE_DIODE_ARRAY
    return detector == 'UV'


def parse_funcidx(path):
    """ 
    Parses a Waters _FUNC .IDX file. 

    Learn more about this file format :ref:`here <funcidx>`.

    Args:
        path (str): Path to the _FUNC .IDX file. 

    A function can record no data at all: an acquisition stopped before it
    reached the function leaves an empty .IDX, or one that lists scans
    without a data pair between them, or one whose .DAT was never written.
    Its format cannot be told from the .DAT then, and is returned as None.

    Returns:
        1D numpy array with retention times. 1D numpy array with the \
            number of data pairs at each time. Integer representing \
            the file format of the corresponding _FUNC .DAT file, or \
            None if the function records no data.

    """
    num_times = os.path.getsize(path) // 22

    # Extract retention times and indexing info from the _FUNC .IDX file.
    # (An empty .IDX holds no record, and numpy refuses a strided view of
    # an empty buffer, so there is nothing to view.)
    if num_times == 0:
        return (np.empty(0, dtype=np.float32), np.empty(0, dtype=np.uint32),
                None)
    with open(path, 'rb') as f:
        raw_bytes = f.read()
    offsets = np.ndarray(num_times, '<I', raw_bytes, 0, 22)
    pair_counts = np.ndarray(num_times, '<I', raw_bytes, 4, 22) & 0x3FFFFF
    times = np.ndarray(num_times, '<f', raw_bytes, 12, 22).copy()

    # Calculate the _FUNC .DAT file format based on the bytes per pair.
    base = os.path.basename(path)
    root, _ = os.path.splitext(base)
    dat_path = _find_file_path(os.path.dirname(path), root + '.DAT')
    if dat_path is None:
        dat_path = path[:-3] + 'DAT'  # fallback
    nonzero = pair_counts != 0
    dat_size = os.path.getsize(dat_path)
    if not nonzero.any() or dat_size == 0:
        # Scans without a single data pair, or pairs never written: no data.
        return times, pair_counts, None
    # Python ints: a .DAT shorter than the last offset would wrap a uint32.
    final_offset = int(offsets[nonzero][-1])
    final_paircount = int(pair_counts[nonzero][-1])
    bytes_per_pair = (dat_size - final_offset) // final_paircount

    # An acquisition stopped while it was writing the .DAT leaves it shorter
    # than the .IDX says, and the size then gives a wrong format. The scans'
    # offsets give it as well: each scan starts where the one before ended.
    spacing = _offset_spacing(offsets[nonzero], pair_counts[nonzero])
    if spacing is not None and \
            dat_size < final_offset + final_paircount * spacing:
        ends = offsets.astype(np.int64) + pair_counts.astype(np.int64) * spacing
        written = int(np.argmin(ends <= dat_size))  # the first scan cut short
        warnings.warn(
            f"{os.path.basename(dat_path)} ends partway through its scans: "
            f"the first {written} of {num_times} were written in full, and "
            f"the rest are dropped.")
        times, pair_counts = times[:written], pair_counts[:written]
        if not pair_counts.any():
            return times, pair_counts, None
        bytes_per_pair = spacing

    return times, pair_counts, bytes_per_pair


def _offset_spacing(offsets, pair_counts):
    """The bytes per pair that a function's scan offsets state, or None.

    Each scan's pairs follow the last scan's, so the step from one scan's
    offset to the next is its pair count times the bytes per pair. None
    unless at least two scans hold pairs and every step gives the same
    supported size.

    Args:
        offsets (np.ndarray): .DAT offsets of the scans that hold pairs.
        pair_counts (np.ndarray): Their pair counts.

    """
    if offsets.size < 2:
        return None
    steps = np.diff(offsets.astype(np.int64))
    counts = pair_counts[:-1].astype(np.int64)
    spacing = int(steps[0] // counts[0])
    if spacing not in {2, 4, 6, 8} or not np.array_equal(steps,
                                                          counts * spacing):
        return None
    return spacing


def parse_funcdat2(path, pair_counts, display_precision=0, bin_width=1.0,
                   calib=None, labels_only=False):
    """
    Parses a Waters _FUNC .DAT file with the 2-bytes format. 

    This format contains MS data. 

    Learn more about this file format :ref:`here <funcdat2>`.

    Args:
        path (str): Path to the _FUNC .DAT file. 
        pair_counts (np.ndarray): 
            1D array with the number of data pairs at each retention time.
        display_precision (int, optional): Decimals to round the displayed
            ylabels to. Cosmetic; bin_width is the lossy control.
        calib (list, optional): Float calibration values of the spectrum.
        labels_only (bool, optional): Accepted for one call signature across
            the four formats, and ignored here: this format takes its ylabels
            from _FUNCTNS.INF and builds no binned grid to skip.
    
    Returns: 
        1D numpy array with ylabels. 2D numpy array with \
            data values where the rows correspond to retention times \
            and the columns correspond to ylabels.

    """
    # Extract the mz values from the _FUNCTNS.INF file. 
    # This code makes the assumption that in this format the  
    #     number of mz values is constant at each retention time. 
    inf_path = _find_file_path(os.path.dirname(path), '_FUNCTNS.INF')
    if inf_path is None:
        inf_path = os.path.join(os.path.dirname(path), '_FUNCTNS.INF')
    func_index = int(re.findall(r"\d+", os.path.basename(path))[0]) - 1
    mzs = parse_funcinf(inf_path)[func_index]
    ylabels = mzs[mzs != 0.0]

    # Extract the intensities from the _FUNC .DAT file. 
    with open(path, 'rb') as f:
        raw_bytes = f.read()
    num_datapairs = np.sum(pair_counts)
    raw_values = np.ndarray(num_datapairs, '<H', raw_bytes)
    val_base = raw_values >> 3
    val_pow = raw_values & 0x7
    values = np.multiply(val_base, 4 ** val_pow, dtype=np.uint32)

    # Note: We have not come across a sample with more than 1 mz value. 
    # This may need to be reshaped differently in the future. 
    data = values.reshape((pair_counts.size, ylabels.size))

    return ylabels, data


def parse_funcdat4(path, pair_counts, display_precision=0, bin_width=1.0,
                   calib=None, labels_only=False):
    """
    Parses a Waters _FUNC .DAT file with the 4-bytes format.

    This format may contain MS or UV data.

    Learn more about this file format :ref:`here <funcdat6>`.

    Args:
        path (str): Path to the Waters _FUNC .DAT file.
        pair_counts (np.ndarray):
            1D array with the number of data pairs at each retention time.
        display_precision (int, optional): Decimals to round the displayed
            ylabels to. Cosmetic; bin_width is the lossy control.
        calib (list, optional): Float calibration values of the spectrum.
        labels_only (bool, optional): Accepted for one call signature across
            the four formats, and ignored here: this format takes its ylabels
            from _FUNCTNS.INF and builds no binned grid to skip.

    Returns:
        1D numpy array with ylabels. 2D numpy array with data values \
            where the rows correspond to retention times and \
            the columns correspond to ylabels.

    """
    # Extract the mz values from the _FUNCTNS.INF file.
    # This code makes the assumption that in this format the
    #     number of mz values is constant at each retention time.
    inf_path = _find_file_path(os.path.dirname(path), '_FUNCTNS.INF')
    if inf_path is None:
        inf_path = os.path.join(os.path.dirname(path), '_FUNCTNS.INF')
    func_index = int(re.findall(r"\d+", os.path.basename(path))[0]) - 1
    mzs = parse_funcinf(inf_path)[func_index]
    ylabels = mzs[mzs != 0.0]

    # Read most significant 4 bytes from each segment into `raw_values`.
    with open(path, 'rb') as f:
        raw_bytes = f.read()

    # Calculate the `values` from each 4-byte segment.
    num_datapairs = np.sum(pair_counts)
    raw_values = np.ndarray(num_datapairs, '<I', raw_bytes)

    val_powers = raw_values >> 22  # get the first 10 bits (drop 22 on 32)
    val_separator = (raw_values >> 21) & 0x1  # get bits at position 11
    val_bases = raw_values & 0x1FFFFF  # keep the last 21 bits (11-32)
    val_bases_float = val_bases / 0x400  # out of the 21 bits, the 11 first are the integer part and the 10 last are the "decimal" part
    # bit at position 12 being always '1' it means that the float values
    # is always between 1024 &nd 2048 (factor of 2)
    min_val_bases = np.min(val_bases[val_bases > 0])
    max_val_bases = np.max(val_bases)
    val_base_ampl = max_val_bases - 0xFFFFF

    values = val_bases_float * (2. ** np.subtract(val_powers, 10, dtype=np.int32))

    # Note: We have not come across a sample with more than 1 mz value.
    # This may need to be reshaped differently in the future.
    data = values.reshape((pair_counts.size, ylabels.size))

    del val_bases, val_powers, raw_values, raw_bytes

    return ylabels, data


def parse_funcinf(path):
    """
    Parses a Waters _FUNCTNS.INF file. 

    This file contains mz values for the 2-byte format. 

    Learn more about this file format :ref:`here <funcdat2>`.

    Args:
        path (str): Path to the _FUNCTNS.INF file. 

    Returns:
        2D numpy array of mz values where the rows correspond to functions.

    """
    with open(path, 'rb') as f:
        raw_bytes = f.read()
    num_funcs = os.path.getsize(path) // 416
    mzs = np.ndarray((num_funcs, 32), "<f", raw_bytes, 160, (416, 4))
    return mzs


def parse_funcdat6(path, pair_counts, display_precision=0, bin_width=1.0,
                   calib=None, labels_only=False):
    """
    Parses a Waters _FUNC .DAT file with the 6-bytes format. 

    This format may contain MS or UV data. 

    Learn more about this file format :ref:`here <funcdat6>`.

    Args:
        path (str): Path to the Waters _FUNC .DAT file. 
        pair_counts (np.ndarray): 
            1D array with the number of data pairs at each retention time.
        display_precision (int, optional): Decimals to round the displayed
            ylabels to. Cosmetic; bin_width is the lossy control.
        calib (list, optional): Float calibration values of the spectrum.
    
    Returns: 
        1D numpy array with ylabels. 2D numpy array with data values \
            where the rows correspond to retention times and \
            the columns correspond to ylabels.

    """
    keys, values = decode_funcdat6(path, pair_counts, calib)

    # Bin the raw keys (binning is the lossy step; labels are cosmetic).
    return bin_datapairs(keys, values, pair_counts, bin_width,
                         display_precision=display_precision,
                         labels_only=labels_only)


def decode_funcdat6(path, pair_counts, calib=None):
    """
    Decodes the data pairs of a Waters _FUNC .DAT file in the 6-bytes format.

    Args:
        path (str): Path to the Waters _FUNC .DAT file.
        pair_counts (np.ndarray):
            1D array with the number of data pairs at each retention time.
        calib (list, optional): Float calibration values of the spectrum.

    Returns:
        1D numpy array with the keys (m/z, calibrated if :obj:`calib` is
            given, or wavelength). 1D numpy array with the values paired with
            them. Both are flat, scan after scan, ``pair_counts[i]`` to scan i.

    """
    num_datapairs = np.sum(pair_counts)

    # Read most significant 4 bytes from each segment into `raw_values`.
    with open(path, 'rb') as f:
        raw_bytes = f.read()
    raw_values = np.ndarray(num_datapairs, '<I', raw_bytes, 2, 6)

    # The data is stored as key-value pairs.
    # For example, in MS data these are mz-intensity pairs.
    # Calculate the `keys` from each 6-byte segment.
    key_bases = raw_values >> 9
    keys = key_bases * _FUNC6_KEY_POW2[(raw_values & 0x1F0) >> 4]
    del key_bases

    # If it is MS data, calibrate the masses.
    if calib:
        keys = calibrate(keys, calib)

    # Calculate the `values` from each 6-byte segment.
    val_bases = np.ndarray(num_datapairs, '<h', raw_bytes, 0, 6)
    values = val_bases * _FUNC6_VAL_POW4[raw_values & 0xF]
    del val_bases, raw_values, raw_bytes

    return keys, values


def parse_funcdat8(path, pair_counts, display_precision=0, bin_width=1.0,
                   calib=None, labels_only=False):
    """
    Parses a Waters _FUNC .DAT file with the 8-bytes format. 

    This format contains MS data. 

    Learn more about this file format :ref:`here <funcdat8>`.

    Args:
        path (str): Path to the _FUNC .DAT file. 
        pair_counts (np.ndarray): 
            1D array with the number of data pairs at each retention time.
        display_precision (int, optional): Decimals to round the displayed
            ylabels to. Cosmetic; bin_width is the lossy control.
        calib (list, optional): Float calibration values of the spectrum.
    
    Returns: 
        1D numpy array with ylabels. 2D numpy array with \
            data values where the rows correspond to retention times \
            and the columns correspond to ylabels.
    """
    keys, values = decode_funcdat8(path, pair_counts, calib)

    # Bin the raw keys (binning is the lossy step; labels are cosmetic).
    return bin_datapairs(keys, values, pair_counts, bin_width,
                         display_precision=display_precision,
                         labels_only=labels_only)


def decode_funcdat8(path, pair_counts, calib=None):
    """
    Decodes the data pairs of a Waters _FUNC .DAT file in the 8-bytes format.

    Args:
        path (str): Path to the _FUNC .DAT file.
        pair_counts (np.ndarray):
            1D array with the number of data pairs at each retention time.
        calib (list, optional): Float calibration values of the spectrum.

    Returns:
        1D numpy array with the keys (m/z, calibrated if :obj:`calib` is
            given). 1D numpy array with the values paired with them. Both
            are flat, scan after scan, ``pair_counts[i]`` to scan i.

    """
    num_datapairs = np.sum(pair_counts)

    # Optimized reading of 8-byte segments into `raw_values`.
    with open(path, 'rb') as f:
        raw_bytes = f.read()
    raw_values = np.ndarray(num_datapairs, '<Q', raw_bytes, 0, 8)

    # The data is stored as key-value pairs. 
    # For example, in MS data these are mz-intensity pairs. 
    # Split each segment into `key_bits` and `val_bits`.
    key_bits = raw_values >> 28
    val_bits = raw_values & 0xFFFFFFF
    del raw_values, raw_bytes

    # Split `key_bits` into integer and fractional components.
    num_keyint_bits = key_bits >> 31
    keyint_masks = pow(2, num_keyint_bits) - 1
    num_keyfrac_bits = 31 - num_keyint_bits
    keyfrac_masks = pow(2, num_keyfrac_bits) - 1
    keyints = (key_bits >> num_keyfrac_bits) & keyint_masks
    keyfracs = calc_frac(key_bits & keyfrac_masks, num_keyfrac_bits)
    del num_keyint_bits, num_keyfrac_bits, key_bits
    del keyint_masks, keyfrac_masks

    # Get the `keys` by adding the components. 
    # If it is MS data, calibrate the masses. 
    keys = keyints + keyfracs
    if calib:
        keys = calibrate(keys, calib)
    del keyints, keyfracs

    # Find the integers that need to be scaled via left shift.
    # This is based on the number of bits allocated for each integer.
    num_valint_bits = val_bits >> 22
    num_shifted = np.zeros(num_datapairs, np.uint8)
    shift_cond = num_valint_bits > 21
    num_shifted[shift_cond] = num_valint_bits[shift_cond] - 21
    num_valint_bits[shift_cond] = 21
    del shift_cond

    # Split `val_bits` into integer and fractional components.
    valint_masks = pow(2, num_valint_bits) - 1
    num_valfrac_bits = 21 - num_valint_bits
    valfrac_masks = pow(2, num_valfrac_bits) - 1
    valints = ((val_bits >> num_valfrac_bits) & valint_masks) << num_shifted
    valfracs = calc_frac(val_bits & valfrac_masks, num_valfrac_bits)
    del num_shifted, num_valint_bits, num_valfrac_bits
    del valint_masks, valfrac_masks

    # Get the `values` by adding the components.
    values = valints + valfracs
    del valints, valfracs

    return keys, values


# The formats whose pairs are binned, each with its decoder: what
# parse_function reads instead when nothing is to be binned (bin_width=None).
_DECODERS = {parse_funcdat6: decode_funcdat6, parse_funcdat8: decode_funcdat8}


def calibrate(mzs, calib_nums):
    """
    Calibrates :obj:`mzs` using :obj:`calib_nums`. 

    Computes the formula c1 * mz^0 + c2 * mz^1 + c3 * mz^2 \
        for each mz where c1, c2, and c3 are the calibration values.

    Args:
        mzs (np.ndarray): 1D array with uncalibrated mz values.
        calib_nums (list): Float calibration values.

    Returns:
        1D numpy array with calibrated mz values.

    """
    calib_mzs = np.zeros(mzs.size, dtype=np.float32)
    var = np.ones(mzs.size, dtype=np.float32)
    for coeff in calib_nums:
        calib_mzs += coeff * var
        var *= mzs
    del var
    return calib_mzs


def calc_frac(keyfrac_bits, num_bits):
    """ 
    Decodes fractional values from :obj:`keyfrac_bits`. 

    This method skips the costly computation of decoding a Waters \
        fraction by manipulating the bits into the standard \
        double-precision floating point format.

    Args:
        keyfrac_bits (np.ndarray): Bits representing a fractional value. 
        num_bits (np.ndarray): 
            Bitlength of each fractional value. This number is greater than
            the actual bitlength of the corresponding value in `keyfrac_bits` 
            when there are unseen zero bits padding the head.

    Returns: 
        1D numpy array with fractional values. 

    """
    exponent = np.uint64(0x3FF << 52)
    num_shifted = 52 - num_bits
    base = keyfrac_bits << num_shifted
    fracs = (exponent | base).view(np.float64)
    fracs -= 1.0
    del num_shifted, base
    return fracs


"""
ANALOG PARSING METHODS

"""


def parse_analog(path, requested_files=None):
    """
    Finds and parses analog data from a Waters .raw directory.

    Args:
        path (str): Path to the .raw directory.
        requested_files (list, optional): List of filenames to parse.
    
    Returns:
        List of DataFiles that contain analog data. 

    """
    datafiles = []

    chroms_inf = _find_file_path(path, '_CHROMS.INF')
    if chroms_inf is None:
        return datafiles

    analog_info = parse_chroinf(chroms_inf)
    for i in range(len(analog_info)):
        fn = f"_CHRO{i + 1:0>3}.DAT"
        actual_fn = _find_file(path, fn)
        if actual_fn is None:
            continue
        if requested_files and fn.lower() not in requested_files:
            continue
        datafile = parse_chrodat(os.path.join(path, actual_fn), *analog_info[i])
        if datafile:
            datafiles.append(datafile)
    return datafiles


def parse_chroinf(path):
    """
    Parses a Waters _CHROMS.INF file.

    Retrieves the name and unit for each analog data file. 

    Args:
        path (str): Path to the _CHROMS.INF file. 
    
    Returns:
        List of string lists that contain the name and unit (if it exists) \
            of the data in each analog file. 

    """
    f = open(path, 'r')
    f.seek(0x84)  # start offset
    analog_info = []
    while f.tell() < os.path.getsize(path):
        line = re.sub(r'[\0-\x04]|\$CC\$|\([0-9]*\)', '', f.read(0x55)).strip()
        split = line.split(',')
        info = []
        info.append(split[0])  # name
        if len(split) == 6:
            info.append(split[5])  # unit
        analog_info.append(info)
    f.close()
    return analog_info


def parse_chrodat(path, name, units=None):
    """
    Parses a Waters _CHRO .DAT file.

    These files may contain data for CAD, ELSD, or UV channels. \
        They may also contain other miscellaneous data like system pressure.
    
    IMPORTANT: MassLynx classifies these files as "analog" data, but \
        a DataDirectory will not treat CAD, ELSD, or UV channels as analog. \
        Instead, those channels will be mapped to their detector.

    Learn more about this file format :ref:`here <chrodat>`.

    Args:
        path (str): Path to the _CHRO .DAT file. 
        name (str): Name of the analog data.
        units (str, optional): Units of the analog data.
    
    Returns:
        DataFile with analog data, if the file can be parsed. Otherwise, None.

    """
    data_start = 0x80

    num_times = (os.path.getsize(path) - data_start) // 8
    if num_times == 0:
        return None

    with open(path, 'rb') as f:
        raw_bytes = f.read()
    times_immut = np.ndarray(num_times, '<f', raw_bytes, data_start, 8)
    vals_immut = np.ndarray(num_times, '<f', raw_bytes, data_start + 4, 8)

    # The arrays are copied so that they are mutable. 
    # This is just for user convenience. 
    times = times_immut.copy()
    vals = vals_immut.copy().reshape(-1, 1)
    del times_immut, vals_immut, raw_bytes

    # A `detector` value of None corresponds to miscellaneous analog data.
    detector = None
    ylabels = np.array([''])
    metadata = {'signal': name}
    pair = excitation_emission(name)
    if "CAD" in name:
        detector = 'CAD'
    elif "ELSD" in name:
        detector = 'ELSD'
    elif pair:
        # A fluorescence channel ("ACQUITY FLR ChA Ex280,Em340 nm") is FLD,
        # labelled by its emission like every other reader's.
        detector = 'FLD'
        metadata['excitation_wavelength'], metadata['emission_wavelength'] = \
            pair
        ylabels = np.array([pair[1]])
    elif "nm@" in name:
        detector = 'UV'
    if units:
        metadata['unit'] = units

    return DataFile(path, detector, times, ylabels, vals, metadata)


""" 
METADATA PARSING METHOD

"""


def parse_metadata(path):
    """
    Parses metadata from a Waters .raw directory.

    Specifically, the date and vial position are extracted from _HEADER.txt.

    Args:
        path (str): Path to the .raw directory. 
    
    Returns:
        Dictionary with directory metadata. 

    """
    metadata = {}
    metadata['vendor'] = "Waters"

    header_txt = _find_file_path(path, '_HEADER.TXT')
    if header_txt is None:
        return metadata

    with open(header_txt, 'r') as f:
        lines = f.read().splitlines()
    for line in lines:
        if line.startswith("$$ Acquired Date"):
            value = line.split(': ')[1]
            if not value.isspace():
                metadata['date'] = value + " "
        elif line.startswith("$$ Acquired Time"):
            # assert('date' in metadata)
            value = line.split(': ')[1]
            if not value.isspace():
                metadata['date'] += value
        elif line.startswith("$$ Bottle Number"):
            value = line.split(': ')[1]
            if not value.isspace():
                metadata['vialpos'] = value
    return metadata



def parse_compound_names(path):
    cmp_file = _find_file_path(path, '_FUNC001.CMP')
    if cmp_file is None:
        cmp_file = os.path.join(path, "_FUNC001.CMP")
    with open(cmp_file, "rb") as f:
        data = f.read().decode("ascii", "ignore")
        data = data[7:]
        data = data.split("\x00")
        data = list(filter(lambda x: x != "", data))
        # loop through the da{}ta and remove the byte sequences x18 
        data = [re.sub(r'\x18', '', x) for x in data]
    data

    compounds = []
    transition = []
    for i in range(0, len(data), 3):
        compounds.append(data[i])
        transition.append(data[i+1])
    try:
        import pandas as pd
    except ImportError:
        raise ImportError(
            "The compound transition table is returned as a pandas DataFrame, "
            "and rainbow does not install pandas by default because nothing "
            "else needs it. Install it with "
            "'pip install rainbow-api[waters]'.") from None
    df = pd.DataFrame({"compounds": compounds, "transition": transition})

    df["index"] =  [i for i in range(1, len(transition)+1)]
    df["measurments"] = df["compounds"] + df["index"].astype(str)

    return  df


def parse_funcinf_q3(path):
    """
    Parses a Waters _FUNCTNS.INF file for Q3 transitions

    This file contains mz values for the 2-byte format. 

    Learn more about this file format :ref:`here <funcdat2>`.

    Args:
        path (str): Path to the _FUNCTNS.INF file. 

    Returns:
        2D numpy array of mz values where the rows correspond to functions.

    """
    with open(path, 'rb') as f:
        raw_bytes = f.read()
    num_funcs = os.path.getsize(path) // 416
    mzs = np.ndarray((num_funcs, 32), "<f", raw_bytes, 288, (416, 4))
    return mzs
