Thermo Fisher (Chromeleon, .raw)
================================

Thermo Chromeleon 7 keeps its data in a database rather than in files, so
**rainbow** reads what Chromeleon exports. For an LC run with a CAD, UV or
other single-channel detector and a single quadrupole mass spectrometer such
as the ISQ EC, export:

* each chromatogram channel as AIA (:code:`.cdf`), which **rainbow** reads
  as described in :doc:`aia`;
* the MS data as a Thermo :code:`.raw`, the format Chromeleon stores mass
  spectra in. Xcalibur writes the same format.

A Chromeleon backup (:code:`.cmbx`) holds the same data, so it can be read
instead: the sequence, its injections, each injection's channels and mass
spectra, the instrument methods and the audit trails.

.. toctree::
   :maxdepth: 1

   Thermo .raw <thermo/raw>
   Chromeleon .cmbx <thermo/cmbx>
   AIA .cdf <aia>

.. code-block:: python

   import rainbow as rb

   ms = rb.read("Run 1.raw")          # Thermo .raw: one file, not a folder
   ms.get_file("MS").metadata         # polarity, ionization, scan type ...
   cad = rb.read("Run 1.cdf", peaks=True)
   cad.get_file("CAD_1"), cad.peaks  # signal, and Chromeleon's peak table

   run = rb.read("Run 1.cmbx")        # a backup of one injection
   run.get_file("CAD_1"), run.get_file("MS")
   rb.read("Run 1.cmbx", telemetry=True).analog  # pressures, temperatures
   sequence = rb.read_sequence("Sequence.cmbx")  # a backup of several

   backup = rb.read_metadata("Sequence.cmbx")["metadata"]
   for sequence in backup["sequences"]:
       for injection in sequence["injections"]:
           injection["name"], injection["instrument_method"]
       sequence["instrument_methods"][0]["steps"]  # the method's script

.. list-table::
   :widths: 30 70
   :header-rows: 1

   * - Detector
     - Formats
   * - MS
     - :doc:`Thermo .raw <thermo/raw>` (centroid scans, one DataFile per scan
       event), or a :doc:`backup <thermo/cmbx>`, which holds the same file
   * - UV, CAD, FLD, ELSD, RID
     - :doc:`AIA .cdf <aia>`, one channel per file, or a :doc:`backup
       <thermo/cmbx>`, every channel; the detector is read from the
       channel's name (:code:`UV_VIS_1`, :code:`CAD_1`, ...)
   * - Pressures, temperatures
     - A :doc:`backup <thermo/cmbx>`, with :code:`telemetry=True`
   * - Metadata
     - A :doc:`backup <thermo/cmbx>` (sequence, injections, instrument
       methods, audit trails)
