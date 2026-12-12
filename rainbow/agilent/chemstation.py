""" 
Methods for parsing Agilent Chemstation files. 
 
"""

import os
import re
import struct
import warnings
from collections import Counter
import numpy as np
# lxml is a dependency, and reading is measurably faster with it, but nothing
# this module asks of it is missing from the standard library's ElementTree.
# The fallback is there so a stripped environment still reads correctly, not so
# lxml can be left out on purpose. rainbow.debug does require it outright.
try:
    from lxml import etree
except ImportError:
    import xml.etree.ElementTree as etree
from rainbow.datafile import DataFile
from rainbow._binning import bin_datapairs
from rainbow._optics import excitation_emission

# Optional compiled accelerators for the delta decode loops.
# Falls back to the pure-Python implementations below if not built.
try:
    from rainbow.agilent import _uvdelta as _uvdelta_fast
except ImportError:
    _uvdelta_fast = None

try:
    from rainbow.agilent import _chdelta as _chdelta_fast
except ImportError:
    _chdelta_fast = None

# Lookup table for the .ms intensity scale 8 ** (int_enc >> 14); the 2-bit
# head field is 0..3, so indexing this beats np.power over every pair.
_MS_INT_POW8 = np.array([1, 8, 64, 512], dtype=np.uint32)

# Single-wavelength DAD/MWD/VWD channels encode their optics in the signal
# description, e.g. "DAD1B, Sig=280.0,4.0  Ref=off" or
# "DAD1A,Sig=210.0,4.0  Ref=360.0,100.0": the signal wavelength and bandwidth,
# then (optionally) the reference wavelength and bandwidth, all in nm. Spectra
# and other detectors have no Sig= clause. Shared with the OpenLab .dx parser.
_SIG_RE = re.compile(r'Sig=([\d.]+),([\d.]+)')
_REF_RE = re.compile(r'Ref=([\d.]+),([\d.]+)')
_REF_OFF_RE = re.compile(r'Ref=off\b', re.IGNORECASE)

# A fluorescence detector names its channels FLD1A, "FLD1 A", ...
_FLD_SIGNAL_RE = re.compile(r'\s*FLD\d', re.IGNORECASE)

# Not every single-wavelength channel writes a Sig= clause. A variable- or
# multi-wavelength detector often spells the same setting out, e.g.
# "VWD1A, Wavelength=254 nm", with no bandwidth to report.
_WAVELENGTH_RE = re.compile(r'Wavelength\s*=\s*([\d.]+)', re.IGNORECASE)

# Where each file format keeps its header strings, and how many bytes a
# character takes, keyed by the version string at the head of the file. The
# parsers and parse_header read the same tables, so a header read alone states
# exactly what the full parse puts on the DataFile.
_CH_HEADERS = {
    '181': ({
        'notebook': 0x35A,
        'date': 0x957,
        'method': 0xA0E,
        # 0xC11 holds the ChemStation workstation's name ("Mustang
        # ChemStation"), not the acquisition instrument. The key is historical
        # and is what every release has published, so it stays; rainbow.debug
        # reports the same offset as `workstation` and reads the instrument
        # itself out of the method report.
        'instrument': 0xC11,
        'unit': 0x104C,
    }, 2),
    '179': ({
        'notebook': 0x35A,
        'date': 0x957,
        'method': 0xA0E,
        'instrument': 0xC11,
        'unit': 0x104C,
        'signal': 0x1075
    }, 2),
    '130': ({
        'notebook': 0x35A,
        'date': 0x957,
        'method': 0xA0E,
        'instrument': 0xC11,
        'unit': 0x104C,
        'signal': 0x1075
    }, 2),
    '30': ({
        'notebook': 0x18,
        'date': 0xB2,
        'method': 0xE4,
        'instrument': 0xDA,
        'unit': 0x244,
        'signal': 0x254
    }, 1),
}
_UV_HEADERS = {
    '131': ({
        "notebook": 0x35A,
        "date": 0x957,
        "method": 0xA0E,
        "unit": 0xC15,
        "signal": 0xC40,
        "vialpos": 0xFD7
    }, 2),
    '31': ({
        "notebook": 0x18,
        "date": 0xB2,
        "method": 0xE4,
        "unit": 0x146
    }, 1),
}
_MS_HEADER = ({
    'date': 0xB2,
    'method': 0xE4
}, 1)
_MS_MAGIC = 0x01320000
# An .ms file stores each m/z as a big-endian short, in twentieths of a
# dalton: its m/z lattice, MS_MZ_STEP apart.
MS_MZ_PER_DALTON = 20
MS_MZ_STEP = 1 / MS_MZ_PER_DALTON
# The scan type each scan's record in an .ms file states, in the fourth byte of
# the six after its retention time, by the names masshunter.SCAN_TYPES gives
# them. Seen in LC/MSD and GC/MSD files alike: 1 in every full-scan file and 3
# in every SIM file, as each file's acquisition method lists its signals.
_MS_SCAN_TYPES = {1: 'Scan', 3: 'SIM'}


def parse_optics(description):
    """
    Extracts wavelength settings from a signal description, if present.

    Returns a dict with any of ``wavelength``, ``bandwidth``,
    ``reference_wavelength``, and ``reference_bandwidth`` (in nm), parsed from
    the ``Sig=``/``Ref=`` clause of a single-wavelength channel. ``Ref=off``
    gives a ``reference_wavelength`` of None: the channel states that it has
    no reference, which is not the same as stating nothing about one, and two
    channels at one wavelength differ by it. A fluorescence channel's
    ``Ex=``/``Em=`` clause gives ``excitation_wavelength`` and
    ``emission_wavelength`` instead. Descriptions without such a clause
    (spectra, FID, telemetry) yield an empty dict.

    """
    optics = {}
    # A fluorescence channel names its excitation and emission instead, e.g.
    # "FLD1 A, Ex=230, Em=310". Its first number is the excitation, so reading
    # it as a UV wavelength put a fluorescence trace at 230 nm absorbance.
    pair = excitation_emission(description)
    if pair:
        optics['excitation_wavelength'], optics['emission_wavelength'] = pair
        return optics
    sig = _SIG_RE.search(description)
    if sig:
        optics['wavelength'] = float(sig.group(1))
        optics['bandwidth'] = float(sig.group(2))
    ref = _REF_RE.search(description)
    if ref:
        optics['reference_wavelength'] = float(ref.group(1))
        optics['reference_bandwidth'] = float(ref.group(2))
    elif _REF_OFF_RE.search(description):
        optics['reference_wavelength'] = None
    return optics

"""
MAIN PARSING METHODS

"""


def parse_allfiles(path, display_precision='auto', bin_width=None,
                   requested_files=None, labels_only=False):
    """
    Finds and parses Agilent Chemstation data files \
        with a .ch, .uv, or .ms extension from a .D directory.

    Args:
        path (str): Path to the .D directory.
        display_precision (int, optional): Decimals for the displayed m/z labels.
        bin_width (float, optional): m/z bin width for .ms binning.
        requested_files (list, optional): List of filenames to parse.

    Returns:
        List with a DataFile for each parsed data file.

    """
    # Chemstation .ms is unit-resolution GC/quadrupole data, so the defaults are
    # whole-number m/z labels on a nominal-mass (1 Da) grid.
    if display_precision == 'auto':
        display_precision = 0
    if bin_width is None:
        bin_width = 1.0
    datafiles = []
    # Sort for a deterministic parse order across platforms: os.listdir returns
    # entries in filesystem order, which differs between macOS and Linux. The
    # directory-level date/vialpos is chosen by Counter.most_common, whose tie
    # break depends on insertion order, so an unsorted listing makes the
    # resulting metadata platform-dependent.
    for name in sorted(os.listdir(path)):
        if requested_files and name.lower() not in requested_files:
            continue
        datafile = parse_file(
            os.path.join(path, name), display_precision, bin_width,
            labels_only)
        if datafile:
            datafiles.append(datafile)
    return datafiles


def parse_file(path, display_precision=0, bin_width=1.0, labels_only=False):
    """
    Parses an Agilent Chemstation data file.

    Supported extensions are .ch, .uv, and .ms.

    Args:
        path (str): Path to the data file.
        display_precision (int, optional): Decimals for displayed m/z labels.
        bin_width (float, optional): m/z bin width for .ms binning.

    Returns:
        DataFile representing the file, if it can be parsed. Otherwise, None.

    """
    ext = os.path.splitext(path)[1].lower()
    if ext == '.ch':
        return parse_ch(path)
    elif ext == '.uv':
        return parse_uv(path)
    elif ext == '.ms':
        return parse_ms(path, display_precision, bin_width, labels_only)
    return None


"""
.ch PARSING METHODS

"""


def parse_ch(path):
    """
    Parses an Agilent .ch file. 

    These files contain data from a FID, CAD, ELSD, or UV channel. The version
    at the head of the file says how the data is encoded, not what measured it:
    Chemstation writes a diode-array channel and a flame ionization channel
    into the same 179/181 container, and the channel's own signal string is
    what tells them apart.

    This method calls the appropriate subroutine by file format.

    Args: 
        path (str): Path to the .ch file.
    
    Returns:
        DataFile with data from a channel, if the file can be parsed. \
            Otherwise, None.

    """
    with open(path, 'rb') as f:
        head = read_string(f, offset=0, gap=1)
        if head in ['179', '181']:
            return parse_ch_fid(path, head)
        elif head in ['130', '30']:
            return parse_ch_other(path, head)
        return None


def _detector_from_signal(metadata, default=None, uv_only=False):
    """
    The detector and ylabel a channel's own ``signal`` string reports.

    The container version at the head of a .ch says how the data is encoded,
    not what measured it: Chemstation writes a diode-array channel and a flame
    ionization channel into the same 179/181 container. Only the signal string
    tells them apart - "DAD1A,Sig=210,4  Ref=off" against "Front Signal" - so
    both parsers ask it, and the version byte decides nothing but the layout.

    Set ``uv_only`` for a container that holds no flame ionization data, where
    a settings clause in any spelling is an optical one.

    Returns ``(detector, ylabel)``, falling back to ``default`` and an empty
    ylabel for a signal that names no detector rainbow knows.
    """
    signal = metadata.get('signal') or ''
    # The Sig= clause, not a bare "=". Where this call decides FID against UV
    # it decides whether the whole run is exported as gas or liquid
    # chromatography, so any "=" at all would read a gain setting ("FID1A,
    # Front Signal (Gain=1)") as a wavelength and publish picoamps as
    # milli-absorbance.
    sig = _SIG_RE.search(signal)
    if sig:
        # Surface the wavelength settings (shared with the .dx parser).
        metadata.update(parse_optics(signal))
        return 'UV', sig.group(1)
    if 'ADC' in signal:
        return ('ELSD' if 'CHANNEL' in signal else 'CAD'), ''
    optics = parse_optics(signal)
    if 'emission_wavelength' in optics:
        # The y-axis label is the emission, the wavelength the detector
        # measures at, as rb.from_asm labels a fluorescence channel.
        metadata.update(optics)
        return 'FLD', str(optics['emission_wavelength'])
    if _FLD_SIGNAL_RE.match(signal):
        # A fluorescence detector's own channel whose wavelengths are not
        # spelled as numbers (a scan, a program): still FLD, as OpenLab types
        # it by its device, rather than falling through to the FID default.
        return 'FLD', ''
    if uv_only:
        # The 130/30 container holds no flame ionization channel, so the
        # ambiguity that forces the Sig= clause on 179/181 does not arise here:
        # a variable-wavelength channel spelling its setting out, "VWD1A,
        # Wavelength=254 nm", is a UV channel and has to stay one. Typing it as
        # nothing drops it out of the read entirely - it lands in analog rather
        # than datafiles, so the detector and the export never see it.
        wavelength = _WAVELENGTH_RE.search(signal)
        if wavelength:
            metadata['wavelength'] = float(wavelength.group(1))
            return 'UV', wavelength.group(1)
        if '=' in signal:
            return 'UV', signal.split('=')[1].split(',')[0]
    return default, ''


def _ylabel_array(ylabel):
    """The channel's single y-axis label, as a number where it is one.

    A wavelength read out of a signal string arrives as text, and returning it
    as text made the label unusable for the lookups the axis exists for:
    `extract_traces(254.0)` raised on a Chemstation channel and worked on the
    MassHunter channel beside it, and the string's spelling followed the
    vendor's own ("210" against "210.0"). A channel with no wavelength (FID,
    CAD, ELSD, a bare analog input) has no number to give and keeps the empty
    label it always had.
    """
    try:
        return np.array([float(ylabel)])
    except (TypeError, ValueError):
        return np.array([ylabel])


def parse_ch_fid(path, head):
    """
    Parses an Agilent .ch file in the 179/181 container.

    Flame ionization data is the usual occupant, and the default for a channel
    whose signal string names no detector rainbow knows, but a diode-array
    channel is written into the same container: the detector comes from the
    signal string, not from the version. Note that the 181 layout has no signal
    offset, so a 181 file is always read as FID.

    This method should not be called directly. Use :obj:`parse_ch` instead.

    Learn more about this file format :ref:`here <ch_fid>`.

    Args:
        path (str): Path to the .ch file.

    Returns:
        DataFile for the channel, if the file can be parsed. Otherwise, None.

    """
    if head == '181':
        data_offsets = {
            'num_times': 0x116,
            'scaling_factor': 0x127C,
            'data_start': 0x1800
        }
    elif head == '179':
        data_offsets = {
            'num_times': 0x116,
            'scaling_factor': 0x127C,
            'data_start': 0x1800
        }
    metadata_offsets, gap = _CH_HEADERS[head]

    f = open(path, 'rb')
    raw_bytes = f.read()
    file_size = f.tell()

    # Extract the number of retention times.
    num_times = (file_size - data_offsets['data_start']) // 8

    f.seek(data_offsets['num_times'] + 4)
    # Compute retention times using the first and last times. 
    start_time = struct.unpack(">f", f.read(4))[0]
    end_time = struct.unpack(">f", f.read(4))[0]
    delta_time = (end_time - start_time) / (num_times - 1)
    times = np.arange(start_time, end_time + 1e-3, delta_time)

    # Extract the raw data values.
    if head == '181':
        data = np.array(decode_double_delta(f, data_offsets['data_start']), dtype=np.float64)
    else:
        data = np.ndarray(num_times, '<d', raw_bytes, data_offsets['data_start'], 8)
    data = data.copy().reshape(-1, 1)

    # Convert times into minutes.
    times /= 60000

    # Scale the absorbances.
    f.seek(data_offsets['scaling_factor'])
    scaling_factor = struct.unpack('>d', f.read(8))[0]
    data *= scaling_factor

    # Extract metadata from file header. Both containers store these strings
    # two bytes to the character, which is read_header's default; the other
    # parser computes its gap because its containers differ, and stating it
    # here keeps the two from reading as though they disagreed.
    metadata = read_header(f, metadata_offsets, gap=gap)
    f.close()

    # FID only if the signal does not say otherwise. A real FID channel is
    # "Front Signal" in pA and has no ylabel; a diode-array channel in the same
    # container reports "DAD1A,Sig=210,4  Ref=off" in mAU and is absorbance at
    # 210 nm. Calling the second one FID sent whole LC runs out as gas
    # chromatography documents measuring picoamps.
    detector, ylabel = _detector_from_signal(metadata, default='FID')
    ylabels = _ylabel_array(ylabel)

    return DataFile(path, detector, times, ylabels, data, metadata)


def parse_ch_other(path, head):
    """
    Parses an Agilent .ch file with CAD, ELSD, or UV channel data.
    
    This method should not be called directly. Use :obj:`parse_ch` instead.

    IMPORTANT: ELSD data may be mistakenly labeled as CAD on rare occasions. Users may need to make this distinction on their own when decoding Agilent CAD or ELSD data.

    Learn more about this file format :ref:`here <ch_other>`.

    Args:
        path (str): Path to the .ch file with UV, CAD, or ELSD data. 

    Returns:
        DataFile with CAD, ELSD, or UV data, if parsable. Otherwise, None.

    """
    if head == '130':
        data_offsets = {
            'time_range': 0x11A,
            'scaling_factor': 0x127C,
            'data_start': 0x1800
        }
    elif head == '30':
        data_offsets = {
            'time_range': 0x11A,
            'scaling_factor': 0x284,
            'data_start': 0x400
        }
    else:
        return None
    metadata_offsets, gap = _CH_HEADERS[head]

    f = open(path, 'rb')
    byte_unpack = struct.Struct('>B').unpack
    short_unpack = struct.Struct('>h').unpack
    int_unpack = struct.Struct('>i').unpack

    # Extract the raw data values.
    # Count the total number of retention times.
    # Process the extracted values.
    # If no values are extracted, this file is invalid.
    data = np.array(decode_delta(f, data_offsets['data_start']))
    num_times = data.size
    if num_times == 0:
        return None

    # Calculate retention times using the first and last times.
    f.seek(data_offsets['time_range'])
    start_time, end_time = struct.unpack('>ii', f.read(8))
    delta_time = (end_time - start_time) / (num_times - 1)
    times = np.arange(start_time, end_time + 1e-3, delta_time)

    # Convert time to minutes
    times /= 60000

    # Process the absorbances.
    f.seek(data_offsets['scaling_factor'])
    scaling_factor = struct.unpack('>d', f.read(8))[0]
    data = data.reshape(-1, 1) * scaling_factor

    # Read file metadata.

    metadata = read_header(f, metadata_offsets, gap=gap)
    f.close()

    # Determine the detector and ylabels using metadata.
    detector, ylabel = _detector_from_signal(metadata, uv_only=True)
    ylabels = _ylabel_array(ylabel)

    return DataFile(path, detector, times, ylabels, data, metadata)

def decode_delta(f, offset):
    # Use the compiled accelerator if it was built (mirrors the loop below).
    if _chdelta_fast is not None:
        f.seek(0)
        buf = f.read()
        return _chdelta_fast.decode_delta(buf, offset)

    byte_unpack = struct.Struct('>B').unpack
    short_unpack = struct.Struct('>h').unpack
    int_unpack = struct.Struct('>i').unpack
    # Extract the raw data values.
    # Count the total number of retention times.
    f.seek(offset)
    absorbances = []
    absorb_accum = 0
    while True:
        # If the segment header is invalid, stop reading.
        head = byte_unpack(f.read(1))[0]
        if head != 0x10:
            break
        num_times_seg = byte_unpack(f.read(1))[0]

        # If the next short is equal to -0x8000
        #     then the next absorbance value is the next integer.
        # Otherwise, the short is a delta from the last absorbance value.
        for _ in range(num_times_seg):
            check_int = short_unpack(f.read(2))[0]
            if check_int == -0x8000:
                absorb_accum = int_unpack(f.read(4))[0]
            else:
                absorb_accum += check_int
            absorbances.append(absorb_accum)

    return absorbances

def decode_double_delta(f, offset):
    byte_unpack = struct.Struct('>B').unpack
    short_unpack = struct.Struct('>h').unpack
    int_unpack = struct.Struct('>i').unpack
    f.seek(0, 2)
    file_size = f.tell()
    f.seek(offset)
    signals = []
    count = 1
    buffer = [0, 0, 0]

    while f.tell() < file_size:
        buffer[2] = short_unpack(f.read(2))[0]
        if buffer[2] == 0x7fff:
            buffer[0] = short_unpack(f.read(2))[0] << 32 | int_unpack(f.read(4))[0]
            buffer[1] = 0
        else:
            buffer[1] += buffer[2]
            buffer[0] += buffer[1]
        signals.append(buffer[0])

    return signals

"""
.uv PARSING METHODS

"""


def decode_uv_delta(f, data_offsets, num_times, num_wavelengths):
    """Decode the delta-encoded absorbances of an Agilent .uv file.

    Each retention time holds ``num_wavelengths`` absorbances stored as 16-bit
    deltas against a running accumulator. The sentinel value ``-0x8000`` instead
    signals that the next 32-bit integer is a new absolute value.

    If the compiled accelerator (:mod:`rainbow.agilent._uvdelta`) was built it is
    used for the inner loop; otherwise this falls back to the pure-Python loop
    below, which produces identical output. See :obj:`parse_uv`.

    Args:
        f (_io.BufferedReader): File opened in 'rb' mode.
        data_offsets (dict): Offsets for this file format.
        num_times (int): Number of retention times.
        num_wavelengths (int): Number of wavelengths per time.

    Returns:
        Tuple of ``(times, data)``: a uint32 array of raw times and an
        ``(num_times, num_wavelengths)`` int64 array of absorbances.

    """
    # Use the compiled accelerator if it was built (mirrors the loop below).
    if _uvdelta_fast is not None:
        f.seek(0)
        buf = f.read()
        return _uvdelta_fast.decode_uv_delta(
            buf, data_offsets["data_start"], num_times, num_wavelengths)

    uint_unpack = struct.Struct('<I').unpack
    int_unpack = struct.Struct('<i').unpack
    short_unpack = struct.Struct('<h').unpack

    f.seek(data_offsets["data_start"])
    times = np.empty(num_times, dtype=np.uint32)
    data = np.empty((num_times, num_wavelengths), dtype=np.int64)
    for i in range(num_times):
        f.read(4)
        times[i] = uint_unpack(f.read(4))[0]
        f.read(14)
        # If the next short is equal to -0x8000
        #     then the next absorbance value is the next integer.
        # Otherwise, the short is a delta from the last absorbance value.
        absorb_accum = 0
        for j in range(num_wavelengths):
            check_int = short_unpack(f.read(2))[0]
            if check_int == -0x8000:
                absorb_accum = int_unpack(f.read(4))[0]
            else:
                absorb_accum += check_int
            data[i, j] = absorb_accum

    return times, data


def decode_uv_array(f, data_offsets, num_times, num_wavelengths):
    """Decode the absorbances of an Agilent .uv file stored as raw doubles.

    Used by the ``OL`` format variant, where each absorbance is a little-endian
    float64 rather than a delta. See :obj:`parse_uv`.

    Args:
        f (_io.BufferedReader): File opened in 'rb' mode.
        data_offsets (dict): Offsets for this file format.
        num_times (int): Number of retention times.
        num_wavelengths (int): Number of wavelengths per time.

    Returns:
        Tuple of ``(times, data)``: a uint32 array of raw times and an
        ``(num_times, num_wavelengths)`` float64 array of absorbances.

    """
    # Each segment is a 22-byte header (4 pad, 4 little-endian uint32 time,
    # 14 pad) followed by ``num_wavelengths`` little-endian float64 values.
    # The doubles are not delta-encoded, so the whole block can be read at
    # once with strided views instead of looping value-by-value.
    segment_size = 22 + num_wavelengths * 8

    f.seek(data_offsets["data_start"])
    raw = f.read(segment_size * num_times)

    times = np.ndarray(
        num_times, '<u4', raw, 4, (segment_size,)).astype(np.uint32)
    data = np.ndarray(
        (num_times, num_wavelengths), '<f8', raw, 22,
        (segment_size, 8)).astype(np.float64)

    return times, data


def parse_uv(path):
    """
    Parses an Agilent .uv file.

    These files contain UV spectra. 

    Learn more about this file format :ref:`here <uv>`.

    Args:
        path (str): Path to the Agilent .uv file. 
    
    Returns:
        DataFile with UV data, if the file can be parsed. Otherwise, None.

    """

    f = open(path, 'rb')
    uint_unpack = struct.Struct('<I').unpack
    int_unpack = struct.Struct('<i').unpack
    short_unpack = struct.Struct('<h').unpack

    # Validate file header.
    head = read_string(f, 0, gap=1)

    if head == '131':
        data_offsets = {
            'num_times': 0x116,
            'scaling_factor': 0xC0D,
            'data_start': 0x1000
        }
        file_type = read_string(f, 347, gap=2)
        if file_type.startswith('LC'):
            decode = decode_uv_delta
        elif file_type.startswith('OL'):
            decode = decode_uv_array
        else:
            return None
    elif head == '31':
        data_offsets = {
            'num_times': 0x116,
            'scaling_factor': 0x13E,
            'data_start': 0x200
        }
        decode = decode_uv_delta
    else:
        f.close()
        return None
    metadata_offsets, gap = _UV_HEADERS[head]

    # Extract the number of retention times.
    f.seek(data_offsets["num_times"])
    num_times = struct.unpack(">I", f.read(4))[0]
    # If there are none, the file may be a partial. 
    if num_times == 0:
        f.close()
        return parse_uv_partial(path)

    # Compute the wavelengths by taking the range from 
    #     the header of the first data segment
    f.seek(data_offsets["data_start"] + 0x8)
    start_wlen, end_wlen, delta_wlen = \
        tuple(num // 20 for num in struct.unpack("<HHH", f.read(6)))
    wavelengths = np.arange(start_wlen, end_wlen + 1, delta_wlen)
    num_wavelengths = wavelengths.size

    # Extract the retention times and absorbances from each data segment.
    times, data = decode(f, data_offsets, num_times, num_wavelengths)

    # Covert times to minutes. 
    times = times / 60000

    # Scale the absorbances.
    f.seek(data_offsets['scaling_factor'])
    scaling_factor = struct.unpack('>d', f.read(8))[0]
    data = data * scaling_factor

    # Read file metadata.

    metadata = read_header(f, metadata_offsets, gap=gap)
    f.close()

    return DataFile(path, 'UV', times, wavelengths, data, metadata)


def parse_uv_partial(path):
    """
    Parses a partial Agilent .uv file. 

    Learn more about this file format :ref:`here <uv>`.

    Args:
        path (str): Path to the partial .uv file. 
    
    Returns:
        DataFile with UV data, if the file can be parsed. Otherwise, None.

    """
    data_offsets = {
        'num_times': 0x116,
        'scaling_factor': 0xC0D,
        'data_start': 0x1000
    }

    f = open(path, 'rb')
    uint_unpack = struct.Struct('<I').unpack
    int_unpack = struct.Struct('<i').unpack
    short_unpack = struct.Struct('<h').unpack

    # Compute the wavelengths by taking the range from 
    #     the header of the first data segment.
    # If this process fails, then the file is not a partial. 
    f.seek(data_offsets["data_start"] + 0x8)
    try:
        start_wlen, end_wlen, delta_wlen = \
            tuple(num // 20 for num in struct.unpack("<HHH", f.read(6)))
        wavelengths = np.arange(start_wlen, end_wlen + 1, delta_wlen)
    except Exception:
        return None

    # Extract the retention times and absorbances from each data segment.
    if _uvdelta_fast is not None:
        # Compiled path: scan the variable-length stream to EOF.
        f.seek(0)
        buf = f.read()
        times, data = _uvdelta_fast.decode_uv_delta_stream(
            buf, data_offsets['data_start'], wavelengths.size)
        times = times / 60000
    else:
        f.seek(data_offsets['data_start'])
        times = []
        absorbances = []
        while True:
            try:
                f.read(4)
                time = uint_unpack(f.read(4))[0]
                times.append(time)
                f.read(14)
                # If the next short is equal to -0x8000
                #     then the next absorbance value is the next integer.
                # Otherwise, the short is a delta from the last absorbance value.
                absorb_accum = 0
                for _ in range(wavelengths.size):
                    check_int = short_unpack(f.read(2))[0]
                    if check_int == -0x8000:
                        absorb_accum = int_unpack(f.read(4))[0]
                    else:
                        absorb_accum += check_int
                    absorbances.append(absorb_accum)
            except Exception:
                break

        # Process the extracted values.
        times = np.array(times) / 60000
        data = np.array(absorbances).reshape((times.size, wavelengths.size))

    # Scale the absorbances. 
    f.seek(data_offsets['scaling_factor'])
    scaling_factor = struct.unpack('>d', f.read(8))[0]
    data = data * scaling_factor

    # Read file metadata.
    metadata = read_header(f, *_UV_HEADERS['131'])
    f.close()

    return DataFile(path, 'UV', times, wavelengths, data, metadata)


"""
.ms PARSING METHODS

"""


def parse_ms(path, display_precision=0, bin_width=1.0, labels_only=False):
    """
    Parses an Agilent .ms file.

    These files contain MS spectra and SIM.

    Learn more about this file format :ref:`here <ms>`.

    Args:
        path (str): Path to Agilent .ms file.
        display_precision (int, optional): Decimals for the displayed m/z labels.
        bin_width (float, optional): Width in daltons of each m/z bin. The lossy
            control: pairs within one bin are summed. Defaults to 1 (nominal
            mass). Agilent quadrupole .ms records m/z on a 0.05 Da grid.
        labels_only (bool, optional): Return the m/z labels against an empty
            grid, for a caller that reads nothing but the axis; see
            :obj:`rainbow._binning.bin_datapairs`. Passed on to
            :obj:`parse_ms_partial` when the file turns out to be a partial.

    Returns:
        DataFile with MS data, if the file can be parsed. Otherwise, None.

    """
    data_offsets = {
        'type': 0x4,
        'data_start': 0x10A,
        'footer_start': 0x104,
        'lc_num_times': 0x116,
        'gc_num_times': 0x142
    }

    f = open(path, 'rb')
    short_unpack = struct.Struct('>H').unpack
    int_unpack = struct.Struct('>I').unpack

    # Get file size in bytes.
    f.seek(0, 2)
    file_size = f.tell()
    f.seek(0)

    # Validate file header.
    # If invalid, the file may be a partial.
    head_bytes = f.read(4)
    if len(head_bytes) < 4 or int_unpack(head_bytes)[0] != _MS_MAGIC:
        f.close()
        return parse_ms_partial(path, display_precision, bin_width, labels_only)

    # Determine the type of .ms file based on header.
    # Read the number of retention times from different offsets by type.
    type_ms = read_string(f, data_offsets['type'], 1)
    if type_ms == "MSD Spectral File":
        f.seek(data_offsets['lc_num_times'])
        num_times = int_unpack(f.read(4))[0]
    else:
        f.seek(data_offsets['gc_num_times'])
        num_times = struct.unpack('<H', f.read(2))[0]

    # Get actual footer start.
    f.seek(data_offsets['footer_start'])
    footer_word = int_unpack(f.read(4))[0]
    footer_start = footer_word * 2 - 2 if footer_word else 0

    # Go to the data start offset.
    f.seek(data_offsets['data_start'])
    f.seek(short_unpack(f.read(2))[0] * 2 - 2)

    # Define stop offset to avoid reading the footer.
    if f.tell() < footer_start <= file_size:
        stop_offset = footer_start
    else:
        stop_offset = file_size

    # Extract retention times and data pair counts for each time. 
    # Store the bytes holding mz-intensity pairs.
    times = np.empty(num_times, dtype=np.uint32)
    pair_counts = np.zeros(num_times, dtype=np.uint16)
    scan_types = np.zeros(num_times, dtype=np.uint8)
    pair_bytearr = bytearray()
    actual_scans = 0
    for i in range(num_times):
        if f.tell() >= stop_offset:
            warnings.warn(
                f"{path}: header claimed {num_times} scans, but only {actual_scans} were read.",
                UserWarning,
            )
            break

        f.read(2)
        times[i] = int_unpack(f.read(4))[0]
        scan_types[i] = f.read(6)[3]
        # The multiply below has to happen on a Python int. Read back out of
        # pair_counts it would be a numpy uint16, which wraps at 65536 under
        # NEP 50, so a scan of more than 16383 pairs would ask for its byte
        # count modulo 65536 and the reader would resume inside that scan.
        # numpy 1 widened the multiply to int64, which hid this.
        pair_count = short_unpack(f.read(2))[0]
        pair_counts[i] = pair_count
        f.read(4)
        pair_bytes = f.read(pair_count * 4)
        pair_bytearr.extend(pair_bytes)
        f.read(10)
        actual_scans += 1

    if actual_scans < num_times:
        times = times[:actual_scans]
        pair_counts = pair_counts[:actual_scans]
        scan_types = scan_types[:actual_scans]

    # Minor processing on the extracted data.
    raw_bytes = bytes(pair_bytearr)
    times = times / 60000
    total_paircount = np.sum(pair_counts)

    # Calculate the mz values (raw; binning happens in bin_datapairs).
    mzs = np.ndarray(total_paircount, '>H', raw_bytes, 0, 4) / MS_MZ_PER_DALTON

    # Calculate the intensity values. 
    int_encs = np.ndarray(total_paircount, '>H', raw_bytes, 2, 4)
    int_heads = int_encs >> 14
    int_tails = int_encs & 0x3fff
    int_values = np.multiply(_MS_INT_POW8[int_heads], int_tails, dtype=np.uint32)
    del int_encs, int_heads, int_tails, raw_bytes

    # Bin the mz-intensity pairs into a (retention time x mz) matrix.
    ylabels, data = bin_datapairs(
        mzs, int_values, pair_counts, bin_width,
        display_precision=display_precision, data_dtype=np.uint32,
        labels_only=labels_only)
    del mzs, int_values, pair_counts

    # Read file metadata.
    metadata = read_header(f, *_MS_HEADER)
    f.close()
    metadata.update(_ms_scans(scan_types))

    return DataFile(path, 'MS', times, ylabels, data, metadata)


def ms_scan_times(path):
    """
    The retention time of each scan an .ms file holds, in integer
    milliseconds as the file stores them, read from the scan records' headers
    alone (their m/z-intensity pairs are skipped, not decoded).

    A whole file is walked from its stated data start for its stated scan
    count; a partial one (no magic, as :obj:`parse_ms_partial` reads it) from
    the common start offset to its end.

    Args:
        path (str): Path to the .ms file.

    Returns:
        numpy.ndarray of int64, or None for a file that is neither.

    """
    short_unpack = struct.Struct('>H').unpack
    int_unpack = struct.Struct('>I').unpack
    times = []
    with open(path, 'rb') as f:
        head = f.read(4)
        if len(head) < 4:
            return None

        # Get file size in bytes. A file shorter than the header, whose
        # scans start at 0x2F2 at the earliest, holds no scans to time.
        f.seek(0, 2)
        file_size = f.tell()
        if file_size < 0x2F2:
            return None

        # Get actual footer start.
        f.seek(0x104)
        footer_word = int_unpack(f.read(4))[0]
        footer_start = footer_word * 2 - 2 if footer_word else 0

        if int_unpack(head)[0] == _MS_MAGIC:
            if read_string(f, 0x4, 1) == "MSD Spectral File":
                f.seek(0x116)
                num_times = int_unpack(f.read(4))[0]
            else:
                f.seek(0x142)
                num_times = struct.unpack('<H', f.read(2))[0]
            f.seek(0x10A)
            f.seek(short_unpack(f.read(2))[0] * 2 - 2)
        else:
            f.seek(0x10A)
            if short_unpack(f.read(2))[0] != 0:
                return None
            f.seek(0x2F2)
            num_times = None

        if f.tell() < footer_start <= file_size:
            stop_offset = footer_start
        else:
            stop_offset = file_size

        while num_times is None or len(times) < num_times:
            if f.tell() >= stop_offset and num_times is not None:
                warnings.warn(
                    f"{path}: header claimed {num_times} scans, but only {len(times)} were read.",
                    UserWarning,
                )
                break
            record = f.read(18)
            if len(record) < 18:
                break
            pair_count = short_unpack(record[12:14])[0]
            f.seek(pair_count * 4 + 10, os.SEEK_CUR)
            times.append(int_unpack(record[2:6])[0])
    return np.array(times, dtype=np.int64)


def _ms_scans(codes):
    """
    What an .ms file's scan records state of each scan: ``scans`` (as
    masshunter.scan_metadata names them: ``scan_type``, the name in
    :obj:`_MS_SCAN_TYPES` or the code itself as a string; ``monitoring``,
    whether the scan monitors chosen ions), and ``acquisition_mode``, ``'SIM'``
    or ``'Scan'``, when every scan states the same one of them.

    Args:
        codes (list): Each scan record's scan type code, in record order.

    Returns:
        Dictionary of the metadata entries, empty for a file with no scans.

    """
    codes = np.asarray(codes, dtype=np.uint8)
    if not codes.size:
        return {}
    names = np.array([_MS_SCAN_TYPES.get(int(c), str(int(c))) for c in codes])
    out = {'scans': {'scan_type': names,
                     'monitoring': np.isin(names, ('SIM',))}}
    if (names == names[0]).all() and names[0] in ('SIM', 'Scan'):
        out['acquisition_mode'] = str(names[0])
    return out


def parse_ms_partial(path, display_precision=0, bin_width=1.0,
                     labels_only=False):
    """
    Parses a partial Agilent .ms file.

    IMPORTANT: This method only supports LC .ms partials.

    Learn more about this file format :ref:`here <ms>`.

    Args:
        path (str): Path to the partial .ms file.
        display_precision (int, optional): Decimals for the displayed m/z labels.
        bin_width (float, optional): Width in daltons of each m/z bin.
        labels_only (bool, optional): Return the m/z labels against an empty
            grid, for a caller that reads nothing but the axis; see
            :obj:`rainbow._binning.bin_datapairs`.

    Returns:
        DataFile with MS data, if the file can be parsed. Otherwise, None.

    """
    f = open(path, 'rb')
    short_unpack = struct.Struct('>H').unpack
    int_unpack = struct.Struct('>I').unpack

    # Partial .ms files do not store the start offset.
    # Shallow validation of filetype by checking that offset is null.
    f.seek(0x10A)
    if short_unpack(f.read(2))[0] != 0:
        f.close()
        return None

    # The start offset for data in .ms files is technically variable, 
    #     but it has been constant for every .ms file we have tested. 
    # Since the start offset is not stored in partials, this code uses that
    #     "constant" common starting offset. It may not work in all cases. 
    f.seek(0x2F2)

    # Extract retention times and data pair counts for each time. 
    # Store the bytes holding mz-intensity pairs.
    times = []
    pair_counts = []
    scan_types = []
    pair_bytearr = bytearray()
    while True:
        try:
            f.read(2)
            time = int_unpack(f.read(4))[0]
            scan_type = f.read(6)[3]
            pair_count = short_unpack(f.read(2))[0]
            f.read(4)
            pair_bytes = f.read(pair_count * 4)
            f.read(10)
            times.append(time)
            pair_counts.append(pair_count)
            scan_types.append(scan_type)
            pair_bytearr.extend(pair_bytes)
        except Exception:
            break

    # Minor processing on the extracted data.
    raw_bytes = bytes(pair_bytearr)
    times = np.array(times) / 60000
    pair_counts = np.array(pair_counts)
    num_times = times.size
    total_paircount = np.sum(pair_counts)

    # Calculate the mz values (raw; binning happens in bin_datapairs).
    mzs = np.ndarray(total_paircount, '>H', raw_bytes, 0, 4) / MS_MZ_PER_DALTON

    # Calculate the intensity values.
    int_encs = np.ndarray(total_paircount, '>H', raw_bytes, 2, 4)
    int_heads = int_encs >> 14
    int_tails = int_encs & 0x3fff
    int_values = np.multiply(_MS_INT_POW8[int_heads], int_tails, dtype=np.uint32)
    del int_encs, int_heads, int_tails, raw_bytes

    # Bin the mz-intensity pairs into a (retention time x mz) matrix.
    ylabels, data = bin_datapairs(
        mzs, int_values, pair_counts, bin_width,
        display_precision=display_precision, data_dtype=np.uint32,
        labels_only=labels_only)
    del mzs, int_values, pair_counts

    # Read file metadata.
    metadata = read_header(f, *_MS_HEADER)
    f.close()
    metadata.update(_ms_scans(scan_types))

    return DataFile(path, 'MS', times, ylabels, data, metadata)


""" 
FILE METADATA PARSING METHODS

"""


def parse_header(path):
    """
    Reads the header of an Agilent Chemstation data file, without its data.

    The header holds the strings :obj:`parse_file` puts on the DataFile's
    metadata (the injection's date, the method, the signal, and so on), at
    offsets fixed by the file's version. Reading them alone costs a few
    hundred bytes, where a full parse decodes every scan.

    Args:
        path (str): Path to a .ch, .uv, or .ms file.

    Returns:
        Dictionary of the header's strings, the same keys and values as
        ``parse_file(path).metadata`` before any detector-specific additions,
        or None if the file is not one rainbow parses.

    """
    ext = os.path.splitext(path)[1].lower()
    try:
        with open(path, 'rb') as f:
            if ext == '.ch':
                entry = _CH_HEADERS.get(read_string(f, 0, gap=1))
            elif ext == '.uv':
                head = read_string(f, 0, gap=1)
                entry = _UV_HEADERS.get(head)
                # parse_uv decodes only these two kinds of version 131 file.
                if head == '131' and not read_string(
                        f, 347, gap=2).startswith(('LC', 'OL')):
                    entry = None
            elif ext == '.ms':
                entry = _MS_HEADER
                if struct.unpack('>I', f.read(4))[0] != _MS_MAGIC:
                    # A partial, which parse_ms_partial recognizes by a null
                    # data offset; anything else is not an .ms file.
                    f.seek(0x10A)
                    if struct.unpack('>H', f.read(2))[0] != 0:
                        entry = None
            else:
                entry = None
            if entry is None:
                return None
            return read_header(f, *entry)
    except (OSError, struct.error):
        # Too short for its own header: it states nothing.
        return None


def read_header(f, offsets, gap=2):
    """
    Extracts metadata from the header of an Agilent data file. 

    Args:
        f (_io.BufferedReader): File opened in 'rb' mode.
        offsets (dict): Dictionary mapping properties to file offsets. 
        gap (int): Distance between two adjacent characters.

    Returns:
        Dictionary containing metadata as string key-value pairs. 

    """
    metadata = {}
    for key, offset in offsets.items():
        string = read_string(f, offset, gap)
        if string:
            metadata[key] = string
    return metadata


def read_string(f, offset, gap=2):
    """
    Extracts a string from the specified offset.

    This method is primarily useful for retrieving metadata. 

    Args:
        f (_io.BufferedReader): File opened in 'rb' mode. 
        offset (int): Offset to begin reading from. 
        gap (int): Distance between two adjacent characters.
    
    Returns:
        String at the specified offset in the file header. 

    """
    f.seek(offset)
    str_len = struct.unpack("<B", f.read(1))[0] * gap
    raw = f.read(str_len)
    try:
        # A gap of two is UTF-16LE, not "every other byte". Taking the stride
        # keeps the low byte of each unit, which reads the same for ASCII and
        # garbles anything outside it, so a header in any other script decoded
        # to invalid UTF-8 and was swallowed as an empty string. The stride is
        # kept as the fallback for a slot that is not valid UTF-16 at all.
        if gap == 2:
            return raw.decode("utf-16-le").strip()
        return raw[::gap].decode().strip()
    except Exception:
        try:
            return raw[::gap].decode().strip()
        except Exception:
            return ""


""" 
DIRECTORY METADATA PARSING METHODS 

"""


def parse_metadata(path, datafiles):
    """
    Parses Agilent metadata at the directory level.

    First, the DataFiles are checked for date and vial position metadata.

    Then, several files are scanned for the vial position. \
        This method can look inside the AcqData directory, which may be \
        misleading because this method resides in the Chemstation module.

    Args:
        path (str): Path to the directory.
        datafiles (list): List of DataFile objects.  
    
    Returns:
        Dictionary containing directory metadata. 

    """
    return _directory_metadata(
        path, [datafile.metadata for datafile in datafiles])


def datafile_names(path):
    """
    The names of the Chemstation data files (.ch, .uv, .ms) in a directory,
    sorted, as :obj:`parse_allfiles` visits them.

    Args:
        path (str): Path to the .D directory.

    Returns:
        List of file names.

    """
    return [name for name in sorted(os.listdir(path))
            if name[-3:].lower() in ('.uv', '.ch', '.ms')
            and os.path.isfile(os.path.join(path, name))]


def parse_header_metadata(path):
    """
    Parses Agilent metadata at the directory level from the data files'
    headers alone.

    The same as :obj:`parse_metadata` given the parsed DataFiles of the
    directory's Chemstation files, without decoding their data: the date and
    vial position come from each file's header (:obj:`parse_header`).

    Args:
        path (str): Path to the directory.

    Returns:
        Dictionary containing directory metadata.

    """
    headers = [parse_header(os.path.join(path, name))
               for name in datafile_names(path)]
    return _directory_metadata(
        path, [header for header in headers if header is not None])


def _directory_metadata(path, headers):
    """parse_metadata from the file metadata dictionaries ``headers``."""
    metadata = {}
    metadata['vendor'] = "Agilent"

    dircontents = set(os.listdir(path))

    # Read the sample name and operator from the directory's structured
    # metadata files (reliable, unlike guessing header byte offsets).
    metadata.update(read_sample_metadata(path, dircontents))

    # Scan each DataFile for the date and vial position.
    # These may be stored in multiple files but the values are constant.
    # In MS files, the time may be saved in a different format.
    # Get the most common values if they differ across files
    dates = Counter(header['date'] for header in headers if 'date' in header)
    vialposs = Counter(header['vialpos'] for header in headers if 'vialpos' in header)
    if dates:
        metadata['date'] = dates.most_common(1)[0][0]
        # The MS spelling of an instant carries a UTC offset where the .ch and
        # .uv spellings of the same instant do not, and which one wins the vote
        # comes down to how many channels the run happened to have. Keep the
        # winner (it is usually the more precise one), but hold on to the
        # offset if any file recorded it, so a consumer is not left inventing
        # one the run actually knows.
        offsets = [match.group(0) for match in
                   (re.search(r"[+-]\d{2}:?\d{2}$", date) for date in dates)
                   if match]
        if offsets and not re.search(r"[+-]\d{2}:?\d{2}$", metadata['date']):
            offset = offsets[0]
            metadata['utc_offset'] = \
                offset if ':' in offset else offset[:3] + ':' + offset[3:]
    if vialposs:
        metadata['vialpos'] = vialposs.most_common(1)[0][0]

    if 'date' in metadata and 'vialpos' in metadata:
        return metadata

    # Scan certain files for the vial position.

    # sequence.acam_
    if "sequence.acam_" in dircontents:
        vialnum = get_xml_vialnum(os.path.join(path, "sequence.acam_"))
        if vialnum:
            metadata['vialpos'] = vialnum
            return metadata

    # sample.acaml
    if "sample.acaml" in dircontents:
        vialnum = get_xml_vialnum(os.path.join(path, "sample.acaml"))
        if vialnum:
            metadata['vialpos'] = vialnum
            return metadata

    # AcqData/sample_info.xml
    if "AcqData" in dircontents:
        acqdata_path = os.path.join(path, "AcqData")
        if "sample_info.xml" in os.listdir(acqdata_path):
            tree = etree.parse(os.path.join(acqdata_path, "sample_info.xml"))
            root = tree.getroot()
            for samplefield in root.iter("Field"):
                # Any Name child whose full text (markup flattened, as XPath's
                # string-value would) names the position, not merely the first
                # child's direct text.
                if not any("".join(field.itertext()).strip()
                           == "Sample Position"
                           for field in samplefield.findall("Name")):
                    continue
                vialnum = samplefield.find("Value")
                if vialnum is not None and len(vialnum.text.split()) == 1:
                    metadata['vialpos'] = vialnum.text
                    return metadata

    # runstart.txt 
    if "runstart.txt" in dircontents:
        f = open(os.path.join(path, "runstart.txt"))
        lines = f.read().splitlines()
        f.close()
        for line in lines:
            stripped = line.strip()
            if "Alsbottle" not in stripped:
                continue
            vialnum = stripped.split()[-1]
            if int(vialnum):
                metadata['vialpos'] = vialnum
                return metadata

    # RUN.LOG
    if "RUN.LOG" in dircontents:
        f = open(os.path.join(path, "RUN.LOG"), 'rb')
        plaintext = f.read().decode('ascii', 'ignore').replace("\x00", "")
        f.close()
        for line in plaintext.splitlines():
            vialpos = None
            if "Method started" in line:
                split = line.split()
                vialpos = get_nextstr(split, "vial#")
                if not vialpos:
                    vialpos = get_nextstr(split, "location")
            elif "Instrument running sample" in line:
                split = line.split()
                vialpos = get_nextstr(split, "Vial")
                if not vialpos:
                    vialpos = get_nextstr(split, "location")
                if not vialpos:
                    vialpos = get_nextstr(split, "sample")
            if vialpos:
                metadata['vialpos'] = vialpos.replace("'", "")
                break

    return metadata


def read_sample_metadata(path, dircontents):
    """
    Reads the sample name and operator from a .D directory's metadata files.

    Classic Chemstation runs store these in ``SAMPLE.XML`` (UTF-16);
    MassHunter runs store them as ``Field`` entries in
    ``AcqData/sample_info.xml``. Both are optional and best-effort: a missing
    file, an empty value, or a parse error simply yields nothing.

    Args:
        path (str): Path to the .D directory.
        dircontents (set): Names in the directory (from ``os.listdir``).

    Returns:
        Dictionary with any of ``sample`` and ``operator``.

    """
    # Case-insensitive lookup, since filename case varies across platforms.
    actual = {name.lower(): name for name in dircontents}
    found = {}

    # Classic Chemstation: SAMPLE.XML -> <Sample><Name>...</Name>.
    if 'sample.xml' in actual:
        try:
            root = etree.parse(
                os.path.join(path, actual['sample.xml'])).getroot()
            name = root.findtext('Name')
            if name and name.strip():
                found['sample'] = name.strip()
        except Exception:
            pass

    # MassHunter: AcqData/sample_info.xml -> <Field><Name>../<Value>../>.
    if 'acqdata' in actual:
        info_path = os.path.join(path, actual['acqdata'], 'sample_info.xml')
        if os.path.exists(info_path):
            try:
                root = etree.parse(info_path).getroot()
                fields = {}
                for field in root.findall('.//Field'):
                    name = field.findtext('Name')
                    value = field.findtext('Value')
                    if name and value and value.strip():
                        fields[name.strip()] = value.strip()
                if 'sample' not in found and fields.get('Sample Name'):
                    found['sample'] = fields['Sample Name']
                if fields.get('OperatorName'):
                    found['operator'] = fields['OperatorName']
            except Exception:
                pass

    return found


def get_xml_vialnum(path):
    """
    Returns the VialNumber from an XML document, if it exists.

    Args:
        path (str): Path to the XML document. 

    """
    tree = etree.parse(path)
    root = tree.getroot()
    for element in root.iter():
        if _local_name(element.tag) == "VialNumber" and element.text:
            return element.text
    return None


def _local_name(tag):
    """
    The name of a tag without its namespace.

    An element's tag is ``{namespace}name`` when the document declares one, so
    matching on the local name finds it either way.

    """
    return tag.rpartition('}')[2] if isinstance(tag, str) else ''


def get_nextstr(str_list, target_str):
    """ 
    Returns the string at the next index in :obj:`str_list`, if it exists.

    Args:
        str_list (str): List of strings. 
        target_str (str): Initial string to find. 

    """
    try:
        next_str = str_list[str_list.index(target_str) + 1]
        return next_str
    except Exception:
        return None
