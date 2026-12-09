import os

from rainbow.dataapex import clarity
from rainbow.datadirectory import DataDirectory


def read(path, requested_files=None):
    """
    Reads a DataApex Clarity chromatogram (.prm).

    Each detector's signal is a DataFile named as Clarity names the detector
    (``DAD: Signal A``, ``VWD: Signal A``, ``Colibrick - 1``), and the DAD
    spectra, when the method acquired them, are one more (``DAD: Spectrum``).
    A diode-array or variable-wavelength signal is UV, labelled with its
    wavelength; an A/D input such as a Colibrick channel is kept among the
    DataDirectory's analog traces, since the file does not say what detector
    is wired to it.

    Args:
        path (str): Path of the .prm file.
        requested_files (list, optional): DataFile names to read.

    Returns:
        DataDirectory representing the chromatogram.

    """
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    if requested_files:
        requested_files = [str(name).lower() for name in requested_files]
    datafiles, metadata = clarity.read(path, requested_files)
    return DataDirectory(path, datafiles, metadata)


def read_metadata(path):
    """
    Reads the metadata of a Clarity .prm and the names of its DataFiles,
    without decompressing its data.

    Args:
        path (str): Path of the .prm file.

    Returns:
        Dictionary containing a list of datafiles and the metadata.

    """
    if not isinstance(path, str) or not os.path.isfile(path):
        raise Exception(f"{path} is not a file.")
    return clarity.read_metadata(path)
