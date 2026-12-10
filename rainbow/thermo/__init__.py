import os

from rainbow._arguments import (reject_removed_arguments,
                                validate_bin_width,
                                validate_display_precision)
from rainbow.datadirectory import DataDirectory
from rainbow.thermo import chromeleon, finnigan


def read(path, display_precision='auto', requested_files=None,
         bin_width=None, _labels_only=False, **removed):
    """
    Reads a Thermo .raw file (mass spectra), as Chromeleon and Xcalibur
    write it.

    Each scan event is a DataFile: "MS" for a run of one event, as a single
    quadrupole's full scan is, and "MS 1 +", "MS 2 -" for several. The
    centroids each scan stores are binned onto a shared m/z axis.

    A Chromeleon backup (.cmbx) holds no signal rainbow can decode; read it
    with :func:`read_metadata` or :func:`rainbow.thermo.chromeleon.read`.

    Args:
        path (str): Path of the .raw file.
        display_precision (int or 'auto', optional): Decimals for the
            displayed m/z labels. Cosmetic. ``'auto'`` means whole numbers.
        requested_files (list, optional): DataFile names to read.
        bin_width (float or 'recorded', optional): m/z bin width, the lossy
            binning control. The default is nominal mass (1 Da).

    Returns:
        DataDirectory representing the run.

    """
    if removed:
        reject_removed_arguments("thermo.read", removed)
    validate_display_precision(display_precision)
    validate_bin_width(bin_width)
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if display_precision == 'auto':
        display_precision = 0
    if bin_width is None:
        bin_width = 1.0
    if requested_files:
        requested_files = [str(name).lower() for name in requested_files]
    if chromeleon.is_cmbx(path):
        raise Exception(
            f"{os.path.basename(path)} is a Chromeleon backup, which holds "
            f"no signal rainbow can decode. rb.read_metadata() reads its "
            f"sequence, injections, instrument methods and audit trails; "
            f"export the run's channels as AIA (.cdf) and its MS data as "
            f"Thermo .raw to read the signals.")
    datafiles, metadata = finnigan.read(
        path, display_precision, requested_files, bin_width, _labels_only)
    return DataDirectory(path, datafiles, metadata)


def read_metadata(path):
    """
    Reads the metadata of a Thermo .raw file or a Chromeleon backup (.cmbx).

    Args:
        path (str): Path of the file.

    Returns:
        Dictionary containing a list of datafiles and the metadata.

    """
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if chromeleon.is_cmbx(path):
        return chromeleon.read_metadata(path)
    return finnigan.read_metadata(path)
