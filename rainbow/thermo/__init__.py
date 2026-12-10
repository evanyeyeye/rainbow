import os

from rainbow._arguments import (reject_removed_arguments,
                                validate_bin_width,
                                validate_display_precision)
from rainbow.datadirectory import DataDirectory
from rainbow.thermo import chromeleon, finnigan


def _arguments(display_precision, bin_width, requested_files):
    validate_display_precision(display_precision)
    validate_bin_width(bin_width)
    if display_precision == 'auto':
        display_precision = 0
    if bin_width is None:
        bin_width = 1.0
    if requested_files:
        requested_files = [str(name).lower() for name in requested_files]
    return display_precision, bin_width, requested_files


def read(path, display_precision='auto', requested_files=None,
         bin_width=None, telemetry=False, _labels_only=False, **removed):
    """
    Reads a Thermo .raw file (mass spectra), as Chromeleon and Xcalibur
    write it, or the one injection of a Chromeleon backup (.cmbx).

    Each scan event is a DataFile: "MS" for a run of one event, as a single
    quadrupole's full scan is, and "MS 1 +", "MS 2 -" for several. The
    centroids each scan stores are binned onto a shared m/z axis.

    From a backup, the injection's channels are DataFiles too, named as
    Chromeleon names them (``CAD_1``), and its mass spectra are read as
    from a .raw. The instrument's own traces (pump pressures, temperatures)
    are read with ``telemetry``. A backup of several injections is a
    sequence: :func:`read_sequence` reads it.

    Args:
        path (str): Path of the .raw or .cmbx file.
        display_precision (int or 'auto', optional): Decimals for the
            displayed m/z labels. Cosmetic. ``'auto'`` means whole numbers.
        requested_files (list, optional): DataFile names to read.
        bin_width (float or 'recorded', optional): m/z bin width, the lossy
            binning control. The default is nominal mass (1 Da).
        telemetry (bool, optional): Read a backup's instrument traces.

    Returns:
        DataDirectory representing the run.

    """
    if removed:
        reject_removed_arguments("thermo.read", removed)
    display_precision, bin_width, requested_files = _arguments(
        display_precision, bin_width, requested_files)
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if chromeleon.is_cmbx(path):
        runs = chromeleon.read_injections(
            path, display_precision, requested_files, bin_width, telemetry,
            _labels_only)
        if len(runs) != 1:
            name = os.path.basename(path)
            if not runs:
                raise Exception(
                    f"{name} is a Chromeleon backup with no injection data; "
                    f"rb.read_metadata() reads its sequence, injections, "
                    f"instrument methods and audit trails.")
            raise Exception(
                f"{name} is a Chromeleon backup of {len(runs)} injections, "
                f"a sequence rather than one run: rb.read_sequence() reads "
                f"them all.")
        _, datafiles, metadata = runs[0]
        return DataDirectory(path, datafiles, metadata)
    datafiles, metadata = finnigan.read(
        path, display_precision, requested_files, bin_width, _labels_only)
    return DataDirectory(path, datafiles, metadata)


def read_sequence(path, display_precision='auto', requested_files=None,
                  bin_width=None, telemetry=False):
    """
    Reads every injection of a Chromeleon backup (.cmbx).

    Each injection with raw data is a DataDirectory, as :func:`read` reads
    a backup of one, named for the injection. The sequence's metadata is
    the backup's, as :func:`rainbow.thermo.chromeleon.read` returns it,
    without the injections.

    Args:
        path (str): Path of the .cmbx file.
        display_precision, requested_files, bin_width, telemetry: As for
            :func:`read`.

    Returns:
        DataSequence of the injections, in sequence order.

    """
    from rainbow.datasequence import DataSequence
    display_precision, bin_width, requested_files = _arguments(
        display_precision, bin_width, requested_files)
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if not chromeleon.is_cmbx(path):
        raise Exception(f"{path} is not a Chromeleon backup.")
    backup, runs = chromeleon._read_runs(
        path, display_precision, requested_files, bin_width, telemetry)
    injections = [DataDirectory(os.path.join(path, name), datafiles,
                                metadata)
                  for name, datafiles, metadata in runs]
    metadata = {"vendor": "Thermo Fisher Scientific", "format": "cmbx",
                "injection_count": len(injections)}
    if backup.get("chromeleon_version"):
        metadata["software"] = f"Chromeleon {backup['chromeleon_version']}"
    for key, value in backup.items():
        if key == "sequences":
            value = [{k: v for k, v in sequence.items() if k != "injections"}
                     for sequence in value]
        metadata[key] = value
    return DataSequence(path, injections, metadata)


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
