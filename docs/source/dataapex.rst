DataApex Clarity (.prm)
=======================

DataApex Clarity writes each run as one :code:`.prm` file, named for the run
and kept with the other runs of its project in a :code:`DataFiles` folder.
**rainbow** reads the file directly, so the AIA (:code:`.cdf`) export Clarity
can be told to write beside it is not needed, and the DAD spectra, which the
export leaves out, are read as well.

.. toctree::
   :maxdepth: 1

   Clarity .prm <dataapex/prm>

.. code-block:: python

   import rainbow as rb

   datadir = rb.read("DataFiles/Run 1.prm")
   signal = datadir.get_file("DAD: Signal A")    # UV, at its wavelength
   spectrum = datadir.get_file("DAD: Spectrum")  # UV, time x wavelength
   datadir.analog                                # A/D inputs (Colibrick)
   datadir.metadata["acq_method"], datadir.metadata["gradient"]

.. role:: raw-html(raw)
    :format: html

.. list-table::
   :widths: 30 70
   :header-rows: 1

   * - Detector
     - Formats
   * - UV
     - :doc:`Clarity .prm <dataapex/prm>` (DAD and VWD signals, DAD spectrum)
   * - Analog
     - :doc:`Clarity .prm <dataapex/prm>` (A/D converter inputs)
