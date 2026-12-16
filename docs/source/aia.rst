.. _aia:

AIA (.cdf) Chromatograms
========================

AIA, the Analytical Data Interchange format for chromatography (ANDI, ASTM
E1947), is the export nearly every chromatography data system writes:
Chromeleon, Clarity, Empower and OpenLab among them. One file holds one
detector signal, its sampling, the sample's details and, optionally, the
peak table the data system integrated.

It is a netCDF-3 file (classic or 64-bit offset), which **rainbow** decodes
with numpy alone. :func:`rainbow.aia.read_netcdf` returns every dimension,
attribute and variable of any netCDF-3 file.

.. code-block:: python

   import rainbow as rb

   datadir = rb.read("Run 1_CAD_1.cdf", peaks=True)
   signal = datadir.datafiles[0]       # named for the detector: CAD_1
   datadir.peaks[0]["peaks"]          # the data system's peak table

The signal
----------

.. list-table::
   :widths: 35 65
   :header-rows: 1

   * - AIA
     - rainbow
   * - :code:`ordinate_values`
     - The DataFile's one column
   * - :code:`actual_sampling_interval`, :code:`actual_delay_time`,
       :code:`raw_data_retention`
     - The time axis, in minutes. Each point's stated time
       (:code:`raw_data_retention`) is used where the sampling is not
       uniform; where it only differs from the uniform axis by float32
       rounding, as Chromeleon writes it, the uniform axis is used. Clarity
       fills it with netCDF's fill value, which means "not stated"
   * - :code:`retention_unit`
     - Seconds unless it says minutes
   * - :code:`detector_name`
     - The DataFile's name and the detector: a name with CAD, ELSD, FLD,
       RID or FID in it is that detector; UV, VIS, DAD, PDA, VWD or an
       absorbance unit (AU, mAU) is UV; anything else is an analog trace. A
       UV signal is labelled with a wavelength written in the name
       (:code:`254nm`, :code:`Sig=254`)
   * - :code:`detector_unit`
     - :code:`metadata['unit']`

The run's metadata
------------------

.. list-table::
   :widths: 35 65
   :header-rows: 1

   * - AIA
     - rainbow
   * - :code:`dataset_origin`
     - :code:`vendor`
   * - :code:`sample_name`, :code:`sample_id`, :code:`sample_type`
     - :code:`sample_name`, :code:`sample`, :code:`sample_type`
   * - :code:`injection_date_time_stamp`
     - :code:`date`, ISO 8601 with the stamp's UTC offset
   * - :code:`sample_injection_volume`
     - :code:`injection_volume` in uL for Chromeleon. Clarity writes
       millilitres and the file does not say which, so for another writer
       the number is kept as :code:`sample_injection_volume`, with no unit
   * - :code:`operator_name`, :code:`detection_method_name`,
       :code:`source_file_reference`, :code:`experiment_title`
     - :code:`operator`, :code:`acq_method`, :code:`source_file`,
       :code:`experiment_title`
   * - :code:`actual_run_time_length`
     - :code:`run_time`, in minutes

Clarity writes :code:`-` for an empty field, which is left out.

The peak table
--------------

With :code:`peaks=True`, :code:`DataDirectory.peaks` holds one signal group
whose peaks have the keys every **rainbow** peak has. Retention, start and
end and baseline times are in minutes; area and height are as written, the
height in the signal's unit. Peak widths are not read.
