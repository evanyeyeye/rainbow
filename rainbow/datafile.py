import os
import warnings
import numpy as np


class DataFile:
    """
    Class representing a chromatogram data file. 

    Args:
        path (str): Path of the file. 
        detector (str): Detector for the file. 
        xlabels (numpy.ndarray): 1D array with retention times (in minutes).
        ylabels (numpy.ndarray): 1D array with y-axis labels 
            (e.g. mz, wavelength). 
        data (numpy.ndarray): 2D array with data values (e.g. intensity).
        metadata (dict): Metadata for the file. 

    Attributes:
        name (str): Name of the file. 
        detector (str): Name of the detector.
            Options: UV, MS, FID, CAD, ELSD, RID, FLD (fluorescence).
            None marks a signal rainbow holds but has no detector name for,
            which a DataDirectory keeps among its analog traces.
        xlabels (numpy.ndarray): 1D array with retention times (in minutes).
        ylabels (numpy.ndarray): 1D array with y-axis labels 
            (e.g. mz, wavelength). 
        data (numpy.ndarray): 2D array with data values (e.g. intensity).
            The rows correspond to the retention times and the columns 
            correspond to the y-axis labels.
        metadata (dict): Depends on the vendor and file format. 

    """
    def __init__(self, path, detector, xlabels, ylabels, data, metadata):
        
        if not isinstance(path, str) or \
           not detector in {'UV', 'MS', 'FID', 'CAD', 'ELSD', 'RID', 'FLD',
                            None} or \
           not isinstance(xlabels, np.ndarray) or xlabels.ndim != 1 or \
           not isinstance(ylabels, np.ndarray) or ylabels.ndim != 1 or \
           not isinstance(data, np.ndarray) or data.ndim != 2 or \
           not isinstance(metadata, dict):
            raise Exception("Wrong argument parameters for DataFile.")
        
        self.name = os.path.basename(path)
        self.detector = detector 
        self.xlabels = xlabels 
        self.ylabels = ylabels
        self.data = data
        self.metadata = metadata
        warnings.filterwarnings("ignore", category=FutureWarning)

    def __repr__(self):
        return f"{self.name}"

    def get_info(self):
        """ 
        Returns a string summary of the DataFile. 

        """ 
        return f"\n{'-' * len(self.name)}\n" \
               f"{self.name}\n" \
               f"{'-' * len(self.name)}\n" \
               f"Detector: {self.detector}\n" \
               f"Xlabels: {self.xlabels}\n" \
               f"Ylabels: {self.ylabels}\n" \
               f"Data: {self.data}\n" \
               f"Metadata: {self.metadata}\n" 

    def extract_traces(self, labels=None):
        """
        Extracts data corresponding to the specified :code:`labels`.

        Raises an exception if any :code:`labels` are invalid. 

        Args:
            labels (int/float/list, optional): Ylabel(s) to extract. 
        
        Returns:
            2D numpy array containing data for the specified ylabel(s). 
            The rows correspond to the ylabels and the columns corrrespond \
                to the retention times. 

        """

        if labels is None:
            return self.data.T

        if isinstance(labels, int) or \
           isinstance(labels, float) or \
           labels == '':
            labels = [labels]

        if not isinstance(labels, list):
            raise Exception("Invalid type for labels.")

        # Columns can be in acquisition order, e.g. Waters MRM products.
        indices = []
        for label in np.array(labels):
            matches = np.flatnonzero(self.ylabels == label)
            if not matches.size:
                raise Exception(f"Label {label} not in {self.name}.")
            indices.append(matches[0])

        traces = self.data[:,indices].T

        return traces

    def export_csv(self, filename, labels=None, delim=','):
        """
        Outputs a CSV containing data for the specified :code:`labels`.

        Args:
            filename (str): Filename for the output CSV.
            labels (int/float/list, optional):   Ylabel(s) to export. 
            delim (str, optional): Delimiter used in the output CSV. 

        """
        lines = self._csv_lines(labels, delim)
        with open(filename, 'w') as stream:
            stream.writelines(lines)
    
    def to_csvstr(self, labels=None, delim=','):
        """
        Returns a string representation of a CSV containing data \
            for the specified :code:`labels`.
        
        Args:
            labels (int/float/list, optional): Ylabel(s) to return.
            delim (str, optional): Delimiter used in the CSV representation.

        """
        return ''.join(self._csv_lines(labels, delim))

    def _csv_lines(self, labels, delim):
        # Validate the selection before opening an existing export for writing.
        traces = self.extract_traces(labels).T

        if isinstance(labels, int) or \
           isinstance(labels, float) or \
           labels == '':
            labels = [labels]

        if labels is None:
            labels = self.ylabels

        header = f"RT (min){delim}{delim.join(map(str, labels))}\n"

        def lines():
            yield header
            # Batch narrow traces without making a text copy of the whole run.
            batch_size = max(1, 4096 // max(1, traces.shape[1]))
            for start in range(0, self.xlabels.size, batch_size):
                stop = min(start + batch_size, self.xlabels.size)
                rows = traces[start:stop].astype(str).tolist()
                for i in range(start, stop):
                    yield f"{self.xlabels[i]}{delim}{delim.join(rows[i - start])}\n"

        return lines()

    def plot(self, label, **kwargs):
        """
        Shows a basic matplotlib plot for the specified :code:`label`.

        Requires matplotlib, which reading a file does not, so it is an extra:
        ``pip install rainbow-api[plot]``.

        Args:
            label (int/float): Ylabel to be plotted.
            **kwargs (optional): Keyword arguments for matplotlib.

        """
        # Imported here rather than at module load: matplotlib is the slowest
        # thing rainbow can pull in, and drawing is not what most callers came
        # for. See the plot extra in pyproject.toml.
        try:
            import matplotlib.pyplot as plt
        except ImportError:
            raise ImportError(
                "Plotting needs matplotlib, which rainbow does not install by "
                "default because reading a file does not require it. Install "
                "it with 'pip install rainbow-api[plot]'.") from None
        plt.plot(self.xlabels, self.extract_traces(label).T, **kwargs)
        plt.show()