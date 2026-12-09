.. _prm:

DataApex Clarity (.prm) File Structure
======================================

A :code:`.prm` is Clarity's whole chromatogram: the sample and sequence
details, the instrument method, each detector's signal, the DAD spectra when
the method acquired them, the processing settings and the audit trail. It is
an MFC archive. It is not encrypted; only the numeric blocks are compressed,
with gzip.

This description was worked out from Clarity 8.5.0.64, 8.6.0.46 and 8.6.1.69
files written for Agilent 1100, 1120, 1220 and 1260 LCs controlled through the
Agilent Instrument Control Framework (ICF), some with a DataApex Colibrick A/D
converter, and checked against the AIA (:code:`.cdf`) export of the same runs.
Other drivers will keep their method elsewhere, and parts of the archive are
not decoded (see the last section).

Header
------

.. list-table::
   :widths: 15 15 70
   :header-rows: 1

   * - Offset
     - Size
     - Content
   * - 0x00
     - 2
     - Magic :code:`5A A5`, shared with Clarity's sequence (:code:`.seq`) files
   * - 0x02
     - 10
     - Unknown (version and flags)
   * - 0x0C
     - 81
     - Null-padded ASCII: a user name
   * - 0x5D, 0xAE
     - 81 each
     - Null-padded ASCII whose meaning varies between files
   * - 0x100
     -
     - The archive, starting with the string :code:`Root`

Strings and fields
------------------

Strings are MFC Unicode CStrings: :code:`FF FE FF`, the length in characters
(one byte; :code:`FF` means a uint16 follows, and :code:`FFFF` a uint32), then
the UTF-16LE characters. Section names (:code:`Root`, :code:`LCMethod`,
:code:`Data`, ...) are written as bare strings.

Values are typed fields: a one-byte name length, the ASCII name, a one-byte
type code and the value.

.. list-table::
   :widths: 10 40 50
   :header-rows: 1

   * - Type
     - Value
     - Examples
   * - 1
     - int32
     - :code:`VialNumber`, :code:`InjectionNumber`, :code:`EnAStop`
   * - 2
     - float64
     - :code:`InjVolume`, :code:`AStop`, :code:`MinTicks`
   * - 3
     - CString
     - :code:`SampleID`, :code:`DetName`, :code:`m_sMethodXML`
   * - 4
     - uint32 length, then bytes
     - small control tables
   * - 5
     - uint32 length, then a gzip stream
     - :code:`RAWData6`, :code:`PRMData`, :code:`DataFloat`
   * - 6
     - 8-byte date
     - a name ending :code:`@#$Int64$#@`: int64 Unix seconds, UTC; any other
       (:code:`Date`, :code:`Date1`): a float64 OLE automation date (days
       since 1899-12-30), local time

The sections contain counts, child names and fields, but that framing is not
decoded. **rainbow** finds the fields by scanning for their pattern, checking
the length byte against the name and stepping over each string and gzip block
once read, and looks them up by name. Many names occur more than once (once
per method slot, detector or history entry).

Detector signals
----------------

After the processing settings, a :code:`Data` section holds one block per
detector (:code:`CountOfDetectors`), each in this order:

.. list-table::
   :widths: 20 10 70
   :header-rows: 1

   * - Field
     - Type
     - Content
   * - RAWData6
     - 5
     - The signal: little-endian float32, one value per point, in the
       detector's unit
   * - RAWSize, DSize
     - 1
     - The number of points
   * - DStep
     - 1
     - 1 in every file seen
   * - MinTicks
     - 2
     - Points per minute: 150 for a 2.5 Hz DAD signal, 6000 for a 100 Hz
       Colibrick input
   * - PRMData
     - 5
     - A processed copy, identical to :code:`RAWData6` in every file seen
   * - RangeFactor, Zero
     - 2, 1
     - Not needed for the float data
   * - DetName
     - 3
     - The detector's name: :code:`DAD: Signal A`, :code:`VWD: Signal A`,
       :code:`Colibrick - 1`

The time axis is not stored: point *i* is *i* / :code:`MinTicks` minutes from
the start of acquisition. Each signal, and its sampling interval, is the AIA
export's exactly (12 runs, rates from 0.625 to 20 Hz, including a VWD at
3.434 Hz).

A detector's unit is in its configuration, shortly before a :code:`Name` field
holding the detector's name: :code:`BaseUnit` and :code:`CoefToBase` (AU and
0.001 for mAU; V and 0.001 for mV). A channel's :code:`strBaseUnit` is the
acquisition channel's, which the ICF driver gives as volts even for an
absorbance signal.

**rainbow** reads a DAD or VWD signal as UV, labelled with the wavelength the
method sets for it, and any other detector, such as a Colibrick input, as
analog data with no detector, because the file does not say what is wired to
it.

DAD spectra
-----------

When the DAD method acquires spectra, the file starts with a :code:`PDA`
section:

.. list-table::
   :widths: 25 10 65
   :header-rows: 1

   * - Field
     - Type
     - Content
   * - WaveFrom, WaveTo
     - 2
     - The wavelength range, nm
   * - SPoints
     - 1
     - Wavelengths per spectrum
   * - TPoints
     - 1
     - Number of spectra
   * - SampleRate
     - 2
     - Spectra per second
   * - AbsorbanceMultiplier
     - 2
     - 1.0 in every file seen
   * - SpectrumName
     - 3
     - :code:`DAD: Spectrum`
   * - DataFloat
     - 5
     - float32, :code:`TPoints` x :code:`SPoints`, rows in time

Spectrum *j* is *j* / :code:`SampleRate` seconds from the start of acquisition,
the time axis of the DAD's own signals: the spectra averaged over a signal's
bandwidth follow that signal with no lag (r > 0.9999) and at its scale. There
can be a few more or fewer spectra than signal points.

Instrument method
-----------------

An instrument driven through the Agilent ICF stores its whole method as XML in
:code:`m_sMethodXML`, once for each slot of the Clarity method (sampler, PDA,
LC, thermostat) and again for each detector. Some elements hold escaped XML,
up to three levels deep. The copies normally agree, but the PDA slot can hold
the method of the instrument the method was first written on, so **rainbow**
uses the copy most slots hold.

.. list-table::
   :widths: 40 60
   :header-rows: 1

   * - Setting
     - Path (under :code:`DeviceMethod/RapidControlMethod`)
   * - Flow (mL/min), stop time
     - :code:`PumpMethod/Flow`, :code:`PumpMethod/StopTime`
   * - Initial composition, solvent names
     - :code:`PumpMethod/SolventComposition/SolventElement`
   * - Gradient
     - :code:`PumpMethod/Timetable/TimetableEntry` (:code:`Time`,
       :code:`PercentA`...), in the order the rows were entered, not by
       time; rainbow sorts them
   * - Method injection volume (µL)
     - :code:`SamplerMethod/Injection/InjectionVolume`
   * - Column temperature (°C)
     - :code:`ColumnCompMethod/LeftTemperatureControl/Temperature`
   * - DAD and VWD signals
     - :code:`DadMethod/Signals/Signal`, :code:`VwdMethod/Signals/Signal`
       (:code:`ID` :code:`SigA` is :code:`DAD: Signal A`)
   * - Modules, serial numbers, firmware
     - :code:`InstrumentConfiguration/InstrumentConfig/Module`

The sequence's injection volume (:code:`InjVolume`, in mL) is the volume
Clarity asks for, and is what the AIA export records. It can differ from the
method's own autosampler setting; **rainbow** gives both.

Sample and run fields
---------------------

.. list-table::
   :widths: 25 25 50
   :header-rows: 1

   * - Field
     - rainbow metadata
     - Meaning
   * - SampleID
     - :code:`sample`
     - Sample ID (the AIA :code:`sample_id`)
   * - Sample
     - :code:`sample_name`
     - Sample name (the AIA :code:`sample_name`)
   * - VialNumber, InjectionNumber
     - :code:`vialpos`, :code:`injection_number`
     -
   * - InjVolume
     - :code:`injection_volume`
     - In mL; given in µL
   * - MethodFileName
     - :code:`acq_method`
     - :code:`path - #version; date`; the name alone is kept
   * - Column, Description
     - :code:`column`, :code:`method_description`
     - Free text
   * - AStop, EnAStop
     - :code:`run_time`
     - Auto-stop time (min), when enabled
   * - Date1
     - :code:`date`, when the audit trail has no start
     - When the acquisition ended, local time; the AIA export's injection
       time, to within a second, though the sample was injected a whole run
       earlier

The audit trail is a run of records, each starting at :code:`m_sMsg` and
followed by its :code:`Date`, the PC (:code:`Comp`), Windows user
(:code:`Usr`), instrument (:code:`Chann`), Clarity user (:code:`Analyst`) and
version (:code:`Info`). **rainbow** takes the instrument and operator from the
record of the acquisition (:code:`Acquired Vial: ...`), which also names the
sequence; the first :code:`Analyst` in the file is the method's author.
The run's :code:`date` is the :code:`Date` of the record of type 19716
(*Acquisition was started by start of a detector*), the detector's start
signal at injection.
:func:`rainbow.dataapex.clarity.audit_trail` returns the whole trail.

Not decoded
-----------

- The archive's tree framing, and header bytes 0x02 to 0x0B.
- Integration and calibration settings (:code:`OpCode` rows): read by
  :func:`rainbow.dataapex.clarity.fields` but not interpreted.
- Integrated peaks: none of the files examined held results.
- Methods of hardware not driven through the Agilent ICF.
