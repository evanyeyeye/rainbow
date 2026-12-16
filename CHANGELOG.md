# Changelog

All notable changes to `rainbow-api` are documented here. This project adheres
to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Thermo Chromeleon data.** Chromeleon 7 keeps its runs in a database, so
  rainbow reads what it exports:
  - **Thermo `.raw` (MS).** `rb.read("run.raw")` reads a Thermo Finnigan file
    (format versions 64 to 66, as Chromeleon 7.3 and Xcalibur 3+ write) for an
    MS detector such as the ISQ EC: centroid scans, one DataFile per scan
    event, binned to 1 Da by default or kept per scan with
    `bin_width='recorded'`. The metadata carries the instrument, its model,
    serial number and software, and each event's polarity, ionization, scan
    type and mass range. A `.raw` that is a file is Thermo's, a folder is
    Waters'. Every scan's TIC, base peak and base-peak m/z match the file's
    scan index. Other controllers (UV, PDA, analog) and profile scans are
    skipped with a warning.
  - **AIA `.cdf`.** `rb.read("run.cdf", peaks=True)` reads an ANDI netCDF
    chromatogram, from Chromeleon or any other data system, with numpy alone:
    the signal, named for its channel (`CAD_1`, `UV_VIS_1`), its detector
    (UV, CAD, ELSD, FLD, RID or analog) inferred from that name or the unit,
    the sample and run metadata, and the integrated peak table. A Clarity
    export reads identically to its `.prm`. `rainbow.aia.read_netcdf` reads
    any netCDF-3 file.
  - **Chromeleon backups (`.cmbx`).** `rb.read("run.cmbx")` reads a backup
    of one injection as a run, and `rb.read_sequence("seq.cmbx")` a backup
    of several, without exporting anything: each channel is a DataFile
    (`CAD_1`, with the detector read from its name as for AIA), the mass
    spectra are read as from a Thermo `.raw`, and the pump pressures,
    temperatures and the CAD's background current come with
    `telemetry=True`. The run's metadata carries the sample, injection time
    and volume, vial, instrument and processing methods, sequence,
    instrument and audit trail. Every channel holds the points and spans
    the range its record states, and the CAD channel is Chromeleon's AIA
    export of it value for value, at float64 rather than float32.
    `rb.read_metadata("backup.cmbx")` returns the sequences, their
    injections and channels, each instrument method as the script of timed
    steps Chromeleon's editor shows, and each injection's audit trail. A
    backup stores no integrated peaks.
  Tested on two Vanquish UPLC runs with CAD and ISQ EC detectors: one's
  `.raw` and `.cdf` exports and the other's backup channels and `.cdf`,
  anonymised (`tests/inputs/chromeleon`).

## [1.10.0] - 2026-12-12

### Added
- **A ChemStation .D's pump gradient and solvents.** A .D's metadata now has
  `module_settings`, read from its `acq.macaml` with the same driver tables
  as an OpenLab `.amx`: the pump's `solvents` and `timetable` (time, %A to
  %D, flow), and the DAD's, column compartment's and sampler's settings,
  in the keys an `.amx` gives them. The older ChemStation spelling of the
  solvent type (`SolventType_SolventName`) is read too. Checked on red.D and
  on a ChemStation 1260 LC/MS run with a G1312B binary pump.

### Changed
- **A .D with its own acq.macaml no longer reads an .amx beside it.** OpenLab
  writes an `.amx` only into a `.sirslt`, so one in a .D was copied in and may
  be another method; none of its keys is stated, even one the acq.macaml
  leaves out. A `.sirslt` (no acq.macaml) reads its `.amx` as before.

### Fixed
- **A binary pump's selected bottle.** A binary pump has two bottles per
  channel. A solvent row of an `.amx` (or now a .D) stated bottle 1's
  solvent type and name whatever the method selected; it now states the
  selected bottle's, and which it is (`bottle`: 1 or 2). Where the selection
  cannot be read, the row states no bottle, solvent or name.
- **An integrated LC's modules (1220 Infinity II).** Its `.amx` report states
  every module as the system's type (G4290B) while its driver parts record
  each component's (G4281B pump, G4282B sampler, ...), so no module was
  matched to a driver and none had settings. A module whose type no driver
  part records is now matched by its name (`amx.driver_named`: "Grad. Pump",
  "Sampler", "Column Oven", "VWD"), among the method's own driver parts.
  Checked on OpenLab runs from two 1220 Infinity II LCs.
- **An Agilent ChemStation `.ms` file whose header overstates its scan count
  no longer returns made-up scans.** The scan count at `0x116` (LC-MS) or
  `0x142` (GC-MS) was trusted, so a count higher than the scans written had
  `parse_ms` and `ms_scan_times` read the file's trailing footer as extra
  scans, with no warning. Both now stop where the footer starts, at the
  offset stored at `0x104` (`value * 2 - 2`; the end of the file when that is
  zero or out of range), and warn with the claimed and actual scan counts.
  Checked on the bundled files and on ten LC-MS files from another instrument.
  [#76](https://github.com/evanyeyeye/rainbow/issues/76)

## [1.9.0] - 2026-12-09

### Added
- **DataApex Clarity chromatograms (.prm).** `rb.read("run.prm")` reads a
  Clarity run from its own file, so the AIA (.cdf) export is not needed, and
  the DAD spectra, which the export leaves out, come with it. Each detector's
  signal is a DataFile named as Clarity names it (`DAD: Signal A`,
  `VWD: Signal A`): a diode-array or variable-wavelength signal is UV,
  labelled with the wavelength its method sets, and an A/D input such as a
  Colibrick channel is analog data, in its unit (mV). The spectra are
  `DAD: Spectrum`, time by wavelength, on the signals' time axis. The run's
  metadata carries the sample ID and name, vial, injection volume, method,
  sequence, operator, instrument, Clarity version and, for an Agilent LC
  driven through the Instrument Control Framework, the instrument method:
  modules with serial numbers and firmware, flow, gradient, solvents, column
  temperature and the method's own injection volume.
  `rainbow.dataapex.clarity` also gives the audit trail, the method XML and
  every raw field. The vendor is `'dataapex'`, detected from the `.prm`
  suffix or, for a renamed file, from its magic. Checked against Clarity
  8.5 and 8.6 runs from Agilent 1100, 1120, 1220 and 1260 LCs: every signal
  and sampling interval is the AIA export's exactly. Tested on four of those
  runs, anonymised in place (`tests/inputs/clarity`).
- An ASM module that names its `manufacturer` is written with it, rather than
  with the run's vendor (DataApex wrote the file; Agilent made the pump).

## [1.8.0] - 2026-12-01

### Added
- **Waters functions unbinned.** `masslynx.parse_function(...,
  bin_width=None)` (and `parse_spectrum`) bins nothing. An m/z function in
  the 6- or 8-byte format comes back as a `masslynx.PerScanDataFile`: each
  scan's calibrated m/z and intensities as decoded, with `scan(i)` and
  `mass_labels(i)` as an Agilent centroid has, and the flat `mz`,
  `intensities` and `pair_counts`. Binned, the intensities are whole numbers
  (the matrix is int64) and the m/z axis holds only the bins that occur;
  unbinned, the 8-byte intensities keep their fractions. A diode array keeps
  its matrix, on the wavelengths it records rather than rounded to whole
  nanometres, with float absorbances. The 2- and 4-byte formats (SIR, MRM)
  read as before. `decode_funcdat6` and `decode_funcdat8` return a .DAT's
  decoded pairs. `rb.read` and `waters.read` still bin at 1 Da by default.

### Fixed
- **A Waters run with an empty function reads.** A function with no data (an
  acquisition stopped before it reached it: an empty `.IDX`, scans without a
  data pair, or an empty `.DAT`) raised a ValueError or an IndexError in
  `parse_funcidx`, and made the whole run unreadable however good its other
  functions. It is now skipped with a warning; `parse_funcidx` gives it no
  format (None), and `parse_function` returns it without columns.
- **A Waters run with a `.DAT` cut short reads.** An acquisition stopped
  while it was writing a function leaves its `.DAT` shorter than its `.IDX`
  says, and the format worked out from the file's size came out wrong (0, -3,
  ...), so the whole run raised. The format now comes from the scans'
  offsets, the scans written in full are read and the rest dropped with a
  warning.
- `PerScanDataFile.scan(i)` and `mass_labels(i)` count a negative `i` from
  the last scan and raise IndexError out of range.
- The error for an unsupported Waters `.DAT` format names the format (the
  message lacked its f-string).

## [1.7.0] - 2026-11-28

### Added
- **The single quad's settings in an OpenLab `.amx`.** `module_settings`
  states an LC/MSD iQ's (driver `LCSQ`): ion source, tune file, the diverter
  timetable, and each time segment with its start, scan type and own rows:
  each scan row (m/z range, scan time, fragmentor, polarity, ionization
  mode, data storage), each SIM ion (m/z, compound, dwell, fragmentor,
  polarity), each fragmentor ramp's points and the source parameters.
- **A `.sirslt` run's MS file states its method.** Read with
  `centroid=True`, its MS file gets the method's `scan_parameters` and
  `monitored_ions` (with compound names), and `ionization_mode`,
  `fragmentor` and `polarity` where every row states one, in the keys a
  ChemStation MS signal's settings come in (`method.tag_ms_segments`). The
  file's scans are the check: where the method's rows are not what they
  recorded, nothing goes on the file and the rows are kept in
  `method_disagrees`.
- **A DAD signal's reference in an `.amx`.** `signals` rows state
  `reference_wavelength` and `reference_bandwidth`.
- **Real OpenLab LC/MS test data**, shared by p3bm in #82:
  `tests/inputs/jade.sirslt` (SIM/Scan), `ochre.sirslt` (two time
  segments), `rose.sirslt` (positive and negative, a fragmentor ramp) and
  `coral.sirslt` (a DAD reference wavelength), each with its `.amx`, and the
  method `mango.amx` (Scan).

### Fixed
- **An `.amx` with a single quad reads.** Its driver part records its model
  as `<msModel>`, not `ModuleType`, so the module had no driver and
  `amx.read` raised a KeyError; `rb.read` and `rb.read_metadata` then stated
  nothing of the run's method. The model is read from either, and a module
  without a driver is listed without settings.

## [1.6.0] - 2026-11-27

### Added
- **Agilent OpenLab CDS acquisition methods (`.amx`).**
  `rainbow.agilent.amx.read(path)` reads one, and `rb.read` and
  `rb.read_metadata` read a `.sirslt` folder's (the `.amx` named after the
  folder, else its only one) through the step a .D's sidecars go through
  (`method.state_run`). The settings are read from the method's
  `Agilent/ReportableInformation` part, the same ACAML a .D keeps as
  `acq.macaml`, in the units it states: the driver parts state none, and keep
  some values as codes (the DAD's slit `2` is reported as `4 nm`). The keys a
  .D's `acq.macaml` gives come the same way (`injection_volume`, `flow_rate`,
  `run_time`, `column_temperature`, `modules`, `acq_method`), and
  `acq_method_info` (version, dates, status) and `module_settings` (per
  module: name, model, driver, and the pump's flow, limits, solvents and
  timetable, the DAD's signals, peak width, slit and spectrum, the column
  compartment's temperatures, the sampler's injection volume, speeds and
  wash) are new. Each driver's settings are one table of report parameter IDs
  (`amx.MODULES`); an LC/MSD's goes there once an OpenLab LC/MS method is at
  hand. A value the method does not state is not stated. A run without an
  `.amx` is read as before.
- **Real `.amx` test data.** `tests/inputs/date.amx`, `pear.amx`,
  `kiwi.amx` and the `tests/inputs/fig.sirslt` folder holding `fig.amx`,
  CC0 from chromConverterExtraTests, anonymised as
  `tests/inputs/README_sirslt.md` describes.
- **Agilent OpenLab CDS `.sirslt` result folders.** `rb.read` and
  `rb.read_metadata` accept a `.sirslt` folder (or one renamed without the
  suffix, recognized by the `.dx` and `.acaml` inside it; a `.D` folder is
  never taken for one, whatever it holds). The detector signals come from the
  folder's `.dx` archive; the single-quad LC/MS or GC/MS centroid spectrum
  (`MSPeak.bin`, written beside the archive or kept under its `MSData/`) is
  read under `centroid=True`, and flagged as `centroid_available` otherwise.
  MS data that is present but cannot be decoded (no `MSScan.bin`, or no
  `MSData/MSScan.xsd`) warns and is not reported as available. A run with no
  detector signal (a flush) returns its metadata rather than raising.
- **LC or GC.** A `.sirslt` run's `metadata['technique']` is `'LC'` or `'GC'`,
  read from the instrument in its `.acaml`, else from the MS `Contents.xml`,
  else from a GC injection source or GC-only detector in the manifest (an ECD
  is not counted as one: HPLC electrochemical detectors share the name).
  `rainbow.agilent.sirslt.technique(path)` answers it without reading the data.
  The instrument and its modules are in `metadata['instrument']`, and an MS
  run's spectrometer in `metadata['ms_devices']`.
- **Real `.sirslt` test data.** `tests/inputs/olive.sirslt` (a UHPLC
  single-quadrupole LC/MS run), `tests/inputs/plum.sirslt` (an HPLC run whose
  DAD spectrum carries the HPLC scale factor) and `tests/inputs/lime.sirslt`
  (an HPLC run with one DAD signal), anonymised as
  `tests/inputs/README_sirslt.md` describes.
- **`bin_width='recorded'` (`rb.RECORDED`) reads m/z as the file stores
  them.** No width is chosen and nothing is merged: an Agilent .ms file, a
  Waters function and an uncalibrated MassHunter centroid get one column per
  distinct stored m/z, labelled by it unrounded, with
  `metadata["mz_spacing"]`, the smallest gap between two of them as measured
  on the file (not for SIM or MRM). The HRMS profile and a calibrated TOF
  centroid, whose m/z are continuous, stay per scan. `display_precision` does
  not apply.
- **ChemStation MS files state their method signal by number.**
  `MSD<n>.MS` takes `[Signal n]`'s settings and `metadata["method_signal"]`;
  the ions or range the file recorded are a check. Scan signals state their
  table (`scan_parameters`) and step (`mz_step`). A method of several MS
  detectors is read per detector (`agilent.method.ms_detectors`), each file
  paired with the detector its header names (`method_detector`).
- **What says an MS file's mode is stated.** `metadata["acquisition_mode_from"]`:
  `scans`, `method report`, `file name` or `one m/z column`.

- **Agilent ChemStation LC/MS files state what the method says of their
  signal.** Each MS DataFile's metadata has, where the method's signal it
  holds (`MSD<n>.MS` holds `[Signal n]`) states it,
  `polarity` (`+`/`-`), `ionization_mode`, `fragmentor` (V; where every row
  of the signal's table states the same one) and
  `monitored_ions` (a SIM signal's ions in the method's order, each
  `{mz, fragmentor, compound}`), read from `acq.macaml`, else from the method
  report as run (`acq.txt`, or older ChemStation's `ACQ.M/ACQ.TXT`, UTF-8 or
  UTF-16); see `agilent.method.ms_signals`.
- **Agilent MassHunter MRM transitions carry their compound names.** A .D
  whose `AcqData/AcqMethod.xml` names the compound for each MRM transition
  now has `metadata["monitored_compounds"]`: one
  `{compound, precursor_mz, product_mz, collision_energy}` per transition, in
  the method's order.
- **`rb.read_metadata` states an Agilent .D's injection time as `read()`
  does.** It read no data file, so a run with any sidecar came back without
  its `date` (and `utc_offset`, `vialpos`); it now reads them from the
  Chemstation files' headers alone (`chemstation.parse_header`, a few hundred
  bytes per file), and states the method's `technique` too, so its metadata
  equals `read().metadata` for every Agilent fixture. A MassHunter run's own
  `.ch`/`.uv`/`.ms` files, which `read()` parses, are now listed beside its
  `AcqData` files.
- **Agilent MassHunter MS files state each scan's record.** An MS DataFile
  read from `MSScan.bin` (`MSPeak.bin`, `MSProfile.bin`, ICP-MS) has
  `metadata["scans"]`: one array per field, one entry per row, giving the
  `scan_type` (`Scan`, `SIM`, `MRM`, ...), `monitoring` (SIM or MRM),
  `ms_level`, `polarity` (`+`/`-`), `collision_energy`, `precursor_mz` and
  the measured `mz_range_min`/`mz_range_max`, each where the run's schema
  records it. A simultaneous SIM/Scan run's interleaved scans are told apart
  by it.

- **`rb.measurements(datadir)` reads a run's measurements without building
  an ASM document** (also `DataDirectory.measurements()`). One dict per
  measurement `to_asm` writes (DAD spectra aside): its identifier, data file,
  label, technique, detector, m/z, channel metadata and unit, the trace as
  numpy arrays (`times` in minutes, `values` as `from_asm` rebuilds them),
  the sample and injection fields, measurement time, acquisition method, its
  peaks as `peaks_from_asm` reads them, and the measurement document itself.
  The measurements are made by `to_asm`'s own builders and read by
  `from_asm`'s readers, so the two agree (tested field by field on every
  bundled run); no array becomes a Python list, nothing goes through JSON,
  and no trace is rebuilt. What is said only of a document (that it will not
  validate, that a channel is published relabeled or left out) is not said.
- **A `.sirslt` run states what a `.D` run states after its data files.**
  Both go through one step, `agilent.method.state_run`; a `.sirslt` is laid
  out as a `.D` for it, the archive's `MSData/` as its `AcqData`. Its MS
  files state the acquisition mode their scans state
  (`acquisition_mode`, `acquisition_modes`, `acquisition_mode_from`), and
  the method and sample sidecars it holds (an `MSData/AcqMethod.xml`'s
  `monitored_compounds`) state what they say, in `read` and
  `read_metadata` alike. What the run does not record is not stated: the
  bundled `olive.sirslt` holds no acquisition method, so its MS signal's
  settings and compounds are not stated.

### Changed
- **MassHunter scan records are read in one pass.** `read_scan_table` reads
  MSScan.bin as a numpy structured array (`record_dtype`, from MSScan.xsd),
  in place of a `struct` call per field; the MS parsers, `scan_times` and
  `scan_metadata` use it, and MSPeak.bin is read once and decoded a block
  width at a time. A 13,811-scan centroid read takes about 7 ms in place of
  about 90 ms, with the same result. `read_scan_records` still gives one
  dictionary per record.
- **A file's scans decide its acquisition mode over the method report.**
  Where the report states another, the scans' mode and records stay, and the
  report's is kept in `metadata["method_disagrees"]`. A MassHunter file whose
  scans all state one of SIM, Scan or MRM is tagged with it.
- **A method's setting that disagrees with the file is kept apart.** Where a
  SIM signal's ions are not the ones the file recorded (compared at the
  coarser of the .ms 0.05 m/z step and the method's written precision), or a
  Scan range does not hold the file's m/z, nothing of the signal goes on the
  file: `method_disagrees` holds its `signal` number and whole `settings`. A
  single setting the file states otherwise (its polarity) stays the file's,
  the method's kept in `method_disagrees`. The ±0.5 m/z label match is gone.
- **A Waters function nothing names is not called UV.** Without
  `_FUNCTNS.INF` and a polarity its detector is unstated (None), its axis
  read as recorded. A multi-column one stays in `DataDirectory.datafiles`
  (in no `by_detector` entry), not among the analog traces; ASM has no cube
  for an axis of unknown kind and says so.
- **A DAD spectrum in a unit rainbow cannot place says so in ASM**, as a
  chromatogram does: published under mAU, unscaled, with the note naming the
  file's unit, which `from_asm` reads back.

- **Python 3.11 or later.** rainbow now requires Python 3.11 (was 3.8), the
  oldest release still supported upstream; wheels are built for 3.11 to 3.13.
  On older Python, pip keeps installing rainbow 1.5.5.

### Fixed
- **Reading a sequence's injections one at a time parses its `sequence.acaml`
  once.** `rb.read(path, peaks=True)` and `agilent.injection_peaks` parsed the
  whole document, which holds every injection's results, for each injection:
  384 injections of one sequence with a 27 MB document took 127 s, and now take
  0.5 s. The peaks of the last four documents read are kept by path,
  modification time and size, so a rewritten document is read again, and each
  call gets its own copy. `agilent.sequence.injection_groups(path, name)` reads
  one injection's groups without copying the rest.
- **A Waters `_extern.inf` Polarity line reads with one tab or three.** The
  line straight after `Instrument Parameters` was split on three tabs, so a
  single-tab export (`Polarity\tES+`) raised an IndexError; one rule now takes
  the last tab-separated field, after a `Parameter File -` line or without
  one (reported in #74).
- **A `.dx` DAD spectrum is scaled by its manifest's factor.** The spectrum
  was multiplied by a constant `2**-17`, but the manifest records the factor as
  `<ScaleFactor>` and it depends on the detector: `1000 * 2**-27` on a UHPLC
  DAD, `1000 * 2**-21` on an HPLC DAD. The constant read UHPLC spectra 2.4%
  high and HPLC spectra 62x low. With the manifest's factor a spectrum matches
  its run's single-wavelength channels to within about 2%. The `teal` expected
  output is regenerated accordingly (every value x 0.9765625). A manifest that
  records no factor is scaled by `1000 * 2**-27` and now warns, since that is
  64 times too small for an HPLC DAD; it was scaled by `2**-17` without a
  word, so such a spectrum also reads 2.4% lower than before.
- **MassHunter centroid abundances are float64 and no longer truncated.**
  `MSPeak.bin` intensities were cast to unsigned integers, dropping the
  fractional part the file stores. That affected `.D` GC/MS runs as well as
  `.sirslt` ones: every scan of the `yellow.D` fixture holds fractional
  abundances. Centroid intensities are now always float64, per scan and on a
  `bin_width` grid alike, whatever values a run holds, so code that relied on
  an integer dtype for a `.D` centroid sees float64 instead.
- **`MSScan.xsd` version 2.1 is read.** Its scan record ends in an optional
  `Padding` element whose type is declared inline, which made the schema
  unreadable; it has no stored bytes and is now skipped. Any other element with
  an inline type, which rainbow cannot size, is refused rather than skipped.
- **Waters file names are matched regardless of case everywhere.**
  `waters.read_metadata` found a .raw folder's `_FUNC`/`_CHRO` files only by
  their names' exact upper case, so a folder named in lower case (a
  PerkinElmer export) seemed to hold none; it now lists them as they are on
  disk. `waters.read(requested_files=)` matched only lower-case names when
  called directly; it now takes them in any case, as `rb.read` does.

## [1.5.5] - 2026-10-17

### Added
- **`rb.from_asm` and `rb.sequence_from_asm` read every measurement's peaks.**
  They read a measurement's peaks only beside a rebuilt trace, and rebuilt
  only absorbance cubes with inline data, so the peaks of every fluorescence
  channel, of an FID run, and of every measurement in an index document
  (whose cubes carry no values) were dropped. Over 531 local Empower and
  OpenLab exports, 1.5.4 read 15,503 of 20,026 peaks; 1.5.5 reads all of them.
  Each peak group also carries the channel's `detector` and `metadata`, so a
  group with no trace beside it still says which channel it was integrated on.
- **Peaks carry their units, identifier and index.** `area_unit` and
  `height_unit` say what each value is in; `identifier` and `index` are the
  peak's own; each integration's `processing` gains its `description`.
- **More of the envelope.** `injection_time`, `sample_role`, `well_plate_id`
  and `acq_method`, and the `data_system`, `analysis_sequence` and `project`
  records, field by field as written; all are written back on export (see the
  round-trip guide for where). A `scalar integer datum` reads as an `int`.
- **`rb.read(path, peaks=True)`** attaches one injection's integrated peaks,
  found as `read_sequence(peaks=True)` finds them: the `sequence.acaml` beside
  the .D, else its own `sequence.acam_`.
- **`rb.peaks_from_asm(measurement)`** reads one ASM measurement document's
  peaks. **`rb.sniff_vendor(path)`** is the content check `rb.read` falls back
  to for an unsuffixed folder, and **`rb.asm_technique(run)`** is the `"LC"` or
  `"GC"` the export will use.
- **`rainbow.__version__`**, the version an export names as its converter.

### Changed
- **Every chromatogram cube is rebuilt, not only absorbance.** Fluorescence,
  electric current, intensity, refractive index and conductivity channels come
  back as DataFiles with `metadata["unit"]` as written and
  `metadata["measure"]`. The detector is named from the device type, then the
  device identifier, then the cube label, then the measure: `UV`, `RID`, `FLD`
  (new), `ELSD`, `FID`, or `CAD`; a channel rainbow has no name for, such as a
  conductivity detector, is detector `None` and joins the directory's
  `analog` traces. The channel metadata also holds `device_type` and
  `acq_method`, and the optics from the device control settings, the cube
  label, or the processed data description: `wavelength`, `bandwidth`,
  `reference_wavelength`, `reference_bandwidth`, and a fluorescence channel's
  `excitation_wavelength`, `excitation_bandwidth` and `emission_wavelength`.
- **A peak's `height` and `area` on a non-absorbance channel are kept as
  written.** 1.5.4 read any unit it could not convert to mAU as `None`, which
  lost every fluorescence peak, and converted µV to mAU whatever the channel
  measured. An RFU, pA or ELSD µV value now comes back with its unit. Only on
  an absorbance channel is AU or Empower's µV converted to mAU; the edge
  heights are in the height's unit.
- **`Ref=off` reads as `reference_wavelength` None**, present, in the vendor
  readers and in `from_asm`, so a channel without a reference is told apart
  from one whose reference was not recorded. Code that reads
  `metadata["reference_wavelength"]` may now find the key with the value
  `None`, where it used to be absent.

### Fixed
- **`to_asm` wrote every peak area as `mAU.s`**, an FID's or CAD's pA.s
  included. A peak's area and height are now written in the unit of the cube
  it was integrated on. REC/2026/06 gives electric current (pA), intensity
  (RLU), voltage (mV) and fluorescence (RFU) their own peak lists, so such
  a channel keeps its faithful cube when it carries peaks; only
  a measure with no peak list in the schema (nA, V) is still relabeled to
  absorbance. The relabel note now also records the real concept and unit as
  structured custom information, and `from_asm` reads it (or the sentence
  1.5.4 wrote alone) to put the channel and its peaks back in their real
  unit, so a relabeled channel re-exports to a valid document.
- **A fluorescence signal is FLD in every Agilent reader.** "FLD1 A, Ex=230,
  Em=310" was typed UV at 230 nm in a ChemStation .ch; it is now an `FLD`
  channel with `excitation_wavelength` and `emission_wavelength`, labelled by
  its emission, in the .ch, OpenLab .dx and MassHunter .cg readers alike, and
  `parse_optics` reads the `Ex=`/`Em=` clause. In the 179/181 .ch container
  1.5.4 typed it FID instead, which also exported the whole run as gas
  chromatography.
- **`from_asm` scales an absorbance trace to mAU.** A cube in AU (or Empower's
  µV) was rebuilt in its own unit while its peaks' heights and areas were
  converted to mAU, so the trace minus an edge height was a thousand times
  off. The trace is now scaled to mAU too, the unit rainbow holds UV data in
  and to_asm writes, and `metadata["unit"]` says so.
- **The processing time and description are where REC/2026/06 puts them.**
  `data processing time` is written in the data processing document, stamped
  with `utc_offset=` (as custom information when it has no offset), and the
  description under `description`, the name REC/2026/06 gave the 2025/03
  `processed data description`; both are read from any of those places. A
  sample role outside the schema's list is written as custom information.
- **Every peak and peak group has the same keys, whatever it was read from.**
  A peak read from a vendor result document carries `identifier`, `index`,
  `area_unit`, `height_unit`, `start_height`, `end_height` and the four
  baseline keys too, as None, and its group `detector`, `metadata` and
  `processing` as None and `alternates` as an empty list.
- **A unit published under another's name reads back as itself.** A
  channel whose unit the schema has no term for (red.D's CAD in mAu) is
  published under its detector's default unit, as before, and now with the
  structured note a peak relabel writes, so `from_asm` restores its unit and
  its peaks'. A peak area in a unit per minute is converted to per second,
  and an absorbance area per an unknown time reads as None.
- **A re-exported data system record names rainbow as its converter.**
  `ASM converter name` and `version` are rainbow-api's, `ASM conversion time`
  is the time of the export (so two exports differ there), and `ASM file
  identifier` is the file written, else one named for the run; the source
  converter's are kept as the record's custom information, prefixed
  `source`, and a second round trip keeps them as they were (the source
  conversion time exactly as written). A record naming both a file and a
  database row keeps the row and carries the file as custom information. The
  record's times take `utc_offset=`. Every chromatogram channel's device
  control keeps the source's device identifier (read into
  `metadata["device_identifier"]`), names the detector there only when the
  source had none, and names rainbow's detector in its custom information
  (`rainbow detector`), which is what reads it back.
- **Bandwidth, reference and acquisition method survive a round trip.** A UV
  channel's bandwidth and reference are written as their device control
  settings (Ref=off as custom information), an FLD's excitation bandwidth
  too, and the acquisition method as the measurement's custom information.
  A CAD's device control names it in its device identifier, so rainbow's
  own export reads back as CAD.
- **A vendor peak group names its detector and its peaks' units.**
  `rb.read(peaks=True)` and `read_sequence(peaks=True)` fill each group's
  `detector` and `metadata` from the channel's DataFile, and each peak's
  `height_unit` and `area_unit` from its unit (the peak table is in the
  channel's unit, per second for an area, and does not say so).
- **The detector is not read from a measurement identifier.** It is a key
  (often a GUID), and a segment such as `adc4` typed a channel CAD.
- **A gas chromatography document re-exports as one.** `from_asm` records
  the document's technique in `metadata["technique"]`, which the export
  follows; one with no FID channel used to come back as liquid
  chromatography.
- **A peak in AU or µV beside an absorbance cube is converted to mAU on
  export**, as the cube is, rather than relabeled 1000 times off; a peak
  group's `metadata["unit"]` is mAU when its trace is.
- **A ChemStation FLD channel is FLD by its name too**, as OpenLab's is by
  its device, when its wavelengths are not numbers.
- **A Waters fluorescence channel is FLD.** One fluorescence parser serves
  the Agilent readers, the Waters reader and `from_asm`.
- **`to_asm` dropped peak groups no exported channel carries** (peaks read from
  an index document, or on an analog channel) without a word. It warns once
  per group.

## [1.5.4] - 2026-10-17

### Added
- **`rb.from_asm` peaks carry the baseline they were integrated from.** A
  peak's area depends on the line it was measured above, and rainbow read the
  area and dropped the line. An Empower export records it for every peak, and
  each peak `from_asm` returns now has six more keys:
  `baseline_start_code` and `baseline_end_code`, the integration type at each
  edge (`B`, `V`, `S`, `T`, ..., lowercase for an edge moved by hand, a
  group's `Gp` split into `G` and `p`); `start_height` and `end_height`, how
  far the trace sits above the baseline at each edge, in mAU; and
  `baseline_start_time` and `baseline_end_time`, where the baseline under the
  peak's cluster begins and ends, in minutes. The line from
  `(start_time, trace - start_height)` to `(end_time, trace - end_height)`
  reproduces the reported area: within 1% for 99.6% of 11,040 peaks across
  four Empower studies, the misses being edges moved by hand.

  A height in AU or in Empower's µV is converted to mAU (one with no unit is
  taken to be in mAU), and a baseline time in `s` or `min` to minutes; any
  other unit reads as `None`, as do an absent field and a unitless time. The
  heights are written back on export as `peak value at start` and `peak value
  at end`. The schema defines neither the codes nor
  the baseline times, so they are written as the peak's custom information,
  under the labels Empower uses, and read from either place: an export keeps
  them and still validates.

### Changed
- **`rb.from_asm` reads a peak's `height` and `area` in mAU and mAU·s, by
  their unit.** They were taken as numbers whatever unit the document named,
  and exported as mAU and mAU·s, so a peak list in AU or in Empower's µV was
  written a thousand times off under a unit it was not in. They are now
  converted from AU or µV (and AU·s or µV·s), as the edge heights are. A unit
  rainbow does not know now reads as `None` where it used to pass through
  unconverted; a value with no unit is still taken to be in mAU.

## [1.5.3] - 2026-10-01

### Fixed
- **`rb.from_asm` dropped a foreign sample's name and all of its custom
  fields.** rainbow's own writer puts everything it knows about a sample in the
  `sample identifier`, so reading only that was enough to round trip its own
  output. A foreign writer distinguishes the two: an Empower or OpenLab export
  names the injection in `written name` (`"NB5-P1A11"`) and keys it in `sample
  identifier` (`"133872"`), and hangs the fields the schema has no place for —
  `Notebook`, `MaterialIdentifier`, `SampleWeight` — off a custom information
  aggregate document. rainbow read neither, leaving a run with no
  human-readable handle on its sample and no way to reach those fields short of
  re-walking the raw JSON. This is not cosmetic: Empower records the registered
  sample's id in `MaterialIdentifier`, and that is the key that matches an
  injection to its sample downstream. Both are now read into
  `metadata["sample_name"]` and `metadata["sample_custom"]`, and written again
  on export, so the lap is lossless.

  All four datum types the schema admits are carried, each as the Python type
  that distinguishes it — `str`, `bool`, a `datetime` for a timestamp (the datum
  type is the only thing that tells one from the string it is spelled as), and a
  number kept as an `int` where it came in as one. A double's optional `unit`
  rides along as the `{"value", "unit"}` shape `injection_volume` already uses.
  Either spelling of a value is read, the bare scalar or the `{"@type",
  "value"}` object form. Nothing is coerced: an unreadable or ambiguous datum
  type, a value not of the type its datum claims, a number JSON cannot carry, an
  integer too large for a float, a duplicate or unusable `datum label`, and a
  `unit` beside anything but a double are each warned about and dropped, once per
  document. See the round-trip page for the full table.

- **A sample's fields could be composed from different samples.** The
  identifier, name, custom fields and vial position were each read field by
  field as the measurements went past, so a document holding several injections
  — which `rb.from_asm` merges into one directory — could report an identifier
  from the first beside a `MaterialIdentifier` from the second. A
  `MaterialIdentifier` is a join key, and one silently attached to the wrong
  sample is worse than the absent one it replaces; so is a vial position, which
  is what a plate map is looked up by. All four now come from one measurement's
  sample document or from none. The document chosen is the first carrying a
  `sample identifier`, since that is what everything downstream falls back to,
  else the first carrying anything at all. `rb.sequence_from_asm` is unaffected:
  it already built one directory per injection.

  `description`, `sample role type` and `blank` are still dropped, so a sample
  document does not round trip whole — only the identifier, the name, the vial
  position and the custom fields do.

## [1.5.2] - 2026-09-09

### Fixed
- **A ChemStation `.ms` file with busy scans failed to read at all.** Reading
  an Agilent `.D` whose MS scans hold more than 16383 mz-intensity pairs raised
  `ValueError: strides is incompatible with shape of requested array and size
  of buffer`, and nothing in the run could be read. `parse_ms` held each scan's
  pair count in a numpy `uint16` array, so the multiply that turns a pair count
  into a byte count was `uint16` arithmetic and wrapped at 65536: a busy scan
  asked for a fraction of its own bytes, and the reader carried on from inside
  it. numpy 1 widened that multiply and hid the wrap, so this reaches anyone
  who has moved to numpy 2. How busy a scan is tracks how many ions it
  detected, which is why it presented as large or intense files failing while
  smaller ones from the same batch read: in the reported case a run whose
  busiest scan held 12705 pairs read, and one holding 25201 did not. Reported
  with both files in [#75](https://github.com/evanyeyeye/rainbow/issues/75).

## [1.5.1] - 2026-08-27

### Fixed
- **`rb.from_asm` dropped a peak's compound name.** A processing method that
  identified a peak writes the compound under `written name`; rainbow read
  every quantity on the peak and discarded the name, leaving a peak list of
  anonymous retention times with no way to follow a component across the
  injections of a study. It is now read as the peak's `name`, and written back
  on export.
- **`rb.from_asm` kept only the first of several integrations.** An Agilent
  OpenLab or Empower export writes one processed data document per result
  version, so a channel can arrive with the same run integrated up to six
  times, under different processing methods and at different dates. rainbow
  read the first and dropped the rest without a word, and the peak lists
  genuinely differ: a reintegration finds or loses whole peaks. Every peak list
  is now read. The first is still the group's `peaks`, so existing code is
  unaffected; the rest are in the group's new `alternates`, each labelled with
  the integration that produced it, and the group's new `processing` records
  which integration the default peaks came from. Document order is not
  processing order, so a group that carries alternates now warns. Re-export
  writes them all back.
- **A channel of an OpenLab export had no wavelength.** rainbow read the
  wavelength only from the device control document's `detector wavelength
  setting`, which that exporter does not write, so every channel came back with
  an empty y-axis label and a three-signal injection was three
  indistinguishable traces. The wavelength is now also read from the cube
  label, which is where that exporter names it, and the label itself is kept as
  the channel's and the peak group's `description`.

## [1.5.0] - 2026-08-27

### Added
- **`rainbow.debug` metadata-inspection subsystem.** A new opt-in module with
  two entry points, `rb.debug.inspect(path)` and `rb.debug.fields(path)`, that
  decode the many vendor sidecar files a run directory ships (ChemStation
  registers and INIs, .NET and XML blobs, mzXML and Waters headers, method and
  macro dumps, audit trails) into structured fields on demand. It is never run
  by the normal `rb.read` path, and is imported only on first use, so it adds
  no overhead unless called. A catalogue of the formats it decodes is part of
  the documentation.
- **Allotrope Simple Model (ASM) export and import.** Any `DataDirectory`
  exports to one open, JSON-based ASM document with `datadir.to_asm()` (a dict)
  or `datadir.export_asm(path)` (a file); `rb.from_asm(document)` reconstructs a
  `DataDirectory`. Export is detector-driven and covers UV (a chromatogram cube
  per single-wavelength trace and a 3D spectrum cube per diode-array
  acquisition), charged-aerosol, evaporative-light-scattering, and
  refractive-index channels, mass spectrometry (every monitored ion of a SIM
  acquisition automatically, and chosen ions of a full scan via
  `to_asm(ions=[...])`), and flame-ionization channels, which route to a
  gas-chromatography document. Integrated peaks become processed data. New
  documentation page, "Open data: the Allotrope Simple Model"
  (`docs/source/asm.rst`). Documents target Allotrope revision `REC/2026/06`,
  the current one, and an opt-in test suite validates rainbow's own output
  against the published liquid- and gas-chromatography schemas.
- **`rb.from_asm` also reads ASM documents rainbow did not write** (for example
  a third-party converter's richer envelope): it reconstructs the UV traces it
  recognizes, ignores unfamiliar fields, and skips cubes it cannot represent
  rather than failing.
- **`rb.read_sequence(path)` and the `DataSequence` container** for Agilent
  multi-injection sequences: a container of per-injection `DataDirectory`
  objects, with the shared instrument, operator, and injection count as
  metadata. `rb.read_sequence(path, peaks=True)` attaches each injection's
  integrated peaks. A whole sequence exports to one ASM document with
  `sequence.to_asm()` / `sequence.export_asm(path)`, or to one document per
  injection with `export_asm(directory, per_injection=True)`, and
  `rb.sequence_from_asm` reconstructs it. `DataSequence` is exported at the
  package level. The sequence workflow is Agilent-only. New "Sequences"
  documentation guide (`docs/source/sequences.rst`).
- **Per-injection method and sample metadata** read from the Agilent `acq.macaml`
  and `SAMPLE.XML` sidecars (injection volume, column temperature, flow rate,
  modules, dilution, operator), merged onto each injection. This also enriches
  the metadata returned by a single `rb.read`.
- **MS acquisition-mode tagging.** Each MS `DataFile` carries a
  `metadata['acquisition_mode']` of `'SIM'` or `'Scan'`, read from authoritative
  vendor metadata (Agilent `acqmeth.txt`, Waters `_FUNCTNS.INF` function types)
  rather than guessed from the data.
- **The ASM export options are keyword-only.** `to_asm`, `export_asm`, their
  sequence equivalents and the `DataDirectory` / `DataSequence` methods take
  their run or file positionally and everything else by name, so no caller has
  to remember an order and the list stays free to grow. Nothing here shipped
  before 1.5.0, so no existing call changes meaning.
- **Controls for ASM document size.** `to_asm` / `export_asm` accept
  `export_dad_cube=False` to omit the large diode-array spectrum cube,
  `wavelengths=[...]` to keep only chosen wavelengths, and `decimal_places=N` to
  round emitted numbers. `export_asm` streams one injection document at a time,
  so even a long sequence of large spectra never has to fit in memory at once.
- **`rb.mz_resolution(path)`** reports the finest m/z spacing a run actually
  records, the practical ceiling on `bin_width`. It is opt-in and never runs
  during an ordinary `rb.read`.
- **`lxml`-accelerated sequence parsing.** The large `sequence.acaml` is read
  with a tag-filtered iterparse, with the same output as the standard-library
  fallback.
- **Refractive index detector (RID) support** for Agilent data.
- **More `.dx` archive manifest metadata** surfaced from the OpenLab `.dx`
  manifest.
- **Opt-in ASM conformance tests** against a pinned Allotrope schema and the
  Allotrope Foundation Ontology (AFO), enabled with `RAINBOW_TEST_ASM_SCHEMA=1`.
- **ASM export covers the Agilent MassHunter DAD support added in 1.4.0.**
  Export routes on the detector rather than the file format, so a MassHunter
  run's signals and spectra map as a Chemstation `.ch`/`.uv` pair does: one
  chromatogram cube per single-wavelength signal and one 3D spectrum cube for
  the wavelength grid, both honouring `export_dad_cube` and `wavelengths`. A
  DAD's telemetry stays analog data and is never exported as a detector
  channel.
- **`rb.iso_timestamp(value)`** converts a vendor timestamp to ISO 8601, or
  returns `None` for a spelling rainbow cannot read. The vendors write
  day-first wall clock and name the month, so `metadata['date']` does not sort
  chronologically as text; this is the conversion the ASM export uses, and what
  it returns does sort. The "Sequences" guide uses it to recover acquisition
  order.
- **`DataDirectory.path`**, the path the run was read from, alongside the
  `name` it already carried. `DataSequence` has had both all along.

### Changed
- **A diode-array channel in a 179 `.ch` container is now read as UV, not
  FID. Breaking:** the container version says how the data is encoded, not what
  measured it, and Chemstation writes both kinds into the same one. (The 181
  layout of the same container records no signal string, so there is nothing to
  read a detector from and a 181 file is still always read as FID.) The
  detector now comes from the channel's own signal string, so a channel
  reporting `DAD1A,Sig=210,4 Ref=off` in mAU is ultraviolet absorbance at
  210 nm rather than a flame ionization trace in pA. `DataDirectory.detectors`
  and `by_detector` change accordingly for such a run, and
  `get_detector('FID')` on one now raises where it previously returned the
  diode-array channels. Those channels also gain a `wavelength` ylabel and
  their optics in metadata. Reading the detector from the version byte was also
  what sent whole liquid chromatography runs out as gas chromatography
  documents measuring picoamps.
- **A binned Waters function's ylabels are `float64` rather than `float32`.**
  The values are unchanged; the array they are handed back in is wider. This
  is the binning change above reaching the axis, so it applies to the formats
  that bin: a function whose labels come from `_FUNCTNS.INF` rather than from
  the data (the 2- and 4-byte formats, which include every single-wavelength
  UV function) is still `float32`. Code that concatenates axes across vendors
  should keep widening rather than assume one dtype.
- **Chemstation header strings are decoded as UTF-16 rather than by taking
  every other byte.** The two agree while the text is ASCII; for anything else
  the mangled bytes were not valid UTF-8, so the field was dropped and came
  back empty. Headers written in any other script now read correctly, which
  can add `notebook`, `method`, and similar fields to `DataFile.metadata` for
  runs where they were previously missing.
- **`import rainbow` is about five times faster** (roughly 165 ms to 35 ms on
  the machine this was measured on). `pandas`, needed only for the Waters
  transition table, was imported at module load and was by a wide margin the
  largest cost of importing the package. It is now imported where it is used,
  as `matplotlib` already was, and `rainbow.debug`, the next largest cost, is
  imported on first use.
- **Declared `requires-python = ">=3.8"`.** rainbow already needed 3.8, but
  said so nowhere pip could see, so an older interpreter would install this and
  fail at import instead of resolving an older rainbow. No upper bound.
- **`matplotlib` and `pandas` are no longer installed by default. Breaking:**
  neither is needed to read a file. `DataFile.plot` is the only thing that
  draws, and one Waters helper is the only thing that returns a DataFrame, so
  a default install no longer carries either. Both now say which extra to
  install if called without it: `pip install rainbow-api[plot]` and
  `pip install rainbow-api[waters]`. `lxml` stays a default dependency, since
  without it `rb.read_metadata` is about 2.5 times slower.
- **rainbow reads without `lxml` if it has to.** The vendor XML paths that used
  lxml-only XPath were rewritten against the standard library, and the parsers
  fall back to it when lxml is absent; every bundled fixture parses to an
  identical result either way. This is a robustness fallback, not the intended
  configuration, and `rainbow.debug` still needs lxml outright: recovering
  structure from malformed and mis-encoded sidecars is exactly what its
  recovering parser is for.
- **m/z binning split into `display_precision` and `bin_width`. Breaking:** the
  `precision` argument to `rb.read` (and the vendor parsers) is replaced by two
  independent controls. `display_precision` (default `'auto'`) is cosmetic and
  rounds only the displayed m/z labels; `bin_width` is the lossy step that sums
  intensities into a shared m/z grid, and applies to MS channels only.
  `bin_width` defaults to nominal mass (1 Da) for unit-resolution data, and for
  HRMS profile data defaults to the per-scan axis (no shared grid at all), so
  binned output is unchanged by default. A `display_precision` too coarse to
  label a `bin_width`'s bins distinctly is raised to fit, so labels always name
  the columns one to one, and a per-scan centroid is left unrounded because its
  labels are its data. Use `rb.mz_resolution(path)` to see how fine a
  `bin_width` a run can actually support. Code passing `precision=` must now
  pass `display_precision=`, or `bin_width=` to control the binning step.
  **A positional call changes meaning silently.** `precision` sat where
  `display_precision` now sits, so `rb.read(path, 3)` still runs and no longer
  bins: it used to mean a 0.001 Da grid and now means nominal mass with three
  label decimals. A keyword call gets a `TypeError` naming the replacement; a
  positional one cannot be told apart from a deliberate `display_precision`.
  Search for positional calls before upgrading.

  `display_precision` no longer applies to a per-scan channel at all: on an
  HRMS profile or a centroid, `mass_labels(i)` is the m/z axis itself rather
  than a display of it, so rounding it discarded measured precision. A
  calibrated TOF centroid kept only 4 decimals on read, and an HRMS profile at
  the vendor default of 0 decimals returned 105,152 points under 2,398 distinct
  labels. `ProfileDataFile.mz_decimals` now defaults to `None` and can still be
  set on the returned file.
- **`rb.read(path, centroid=True)` returns a `CentroidDataFile`. Breaking:** a
  MassHunter `MSPeak.bin` holds a separate peak list per scan, so there is no
  one m/z axis to put them on. The returned object exposes `scan(i)` and
  `mass_labels(i)` and deliberately refuses the shared-axis operations
  (`ylabels`, `data`, `extract_traces`, `to_csvstr`, `plot`), each with an
  explanation, rather than inventing a grid. Pass a `bin_width` to opt into one.
- **`ProfileDataFile.tof` is renamed `flight_times`. Breaking:** the attribute
  holds the shared flight-time axis, and the old name read as though it were the
  instrument rather than the quantity.
- **`display_precision` is bounded above as well as below.** Past about 306
  decimals numpy's rounding overflows and every m/z label becomes NaN, which
  breaks the rule that the labels name their columns one to one. The read entry
  points now refuse a `display_precision` above 17, the point at which a float64
  label stops carrying more information.
- **A `bin_width` of infinity or NaN is refused.** Infinity is greater than
  zero, and then divides every m/z into one bin, so a run came back as a single
  column labelled NaN that matched any ion asked for. NaN lost every comparison
  and reached the parser's overflow guard, which reported a width that was too
  small.
- **`rb.agilent.read` and `rb.waters.read` validate their arguments.** They are
  documented entry points, but only `rb.read` checked `display_precision` and
  `bin_width`, so a negative width silently produced duplicate m/z labels there
  and a non-integer precision raised a `TypeError` from inside the parser.
- **`MZ_FLOORS['agilent']` is 0.05, not 0.1.** A Chemstation `.ms` stores each
  m/z as a big-endian short over 20, a 0.05 Da lattice. Chemstation usually
  writes one decimal place, so a run resolves 0.1 and every bundled fixture
  does, but warning that 0.05 is too fine would be false of a file that
  resolves it. `rb.mz_resolution` still answers per file.
- **Injections are looked up without regard to case**, the way
  `DataDirectory.get_file` already matched a channel: `sequence["RUN.D"]`,
  `"run.d" in sequence` and `get_injection` all agree. `by_name` still spells
  each name the way its directory does.

### Fixed
- **A UV channel's wavelength ylabel is a number.** It arrived as text out of
  the signal string, so `extract_traces(254.0)` raised on a ChemStation or
  OpenLab channel and worked on the MassHunter channel beside it, and the
  spelling followed the vendor's own (`'210'` against `'210.0'`). A channel
  with no wavelength (FID, CAD, ELSD, a bare analog input) has no number to
  give and keeps the empty label it always had.
- **ASM export no longer writes absorbance a thousand times too small.** The
  AU-to-mAU normalization was keyed on an exact `"AU"`, while every other unit
  table in the exporter case-folds and strips. The unit is whatever text the
  vendor file carried, so a Waters run spelling it `au` exported unscaled into
  a document that then passed strict validation.
- **A relabeled RID channel says so.** The detector documentation promised that
  CAD, ELSD and RID all warn when the values go out under a measure they are
  not in; the absorbance path returned early and RID's `nRIU` was the one
  relabeled detector that stayed quiet.
- **A malformed member no longer aborts a `.dx` inspection.** `zipfile` raises
  `NotImplementedError` for an unsupported compression method and
  `RuntimeError` for an encrypted member, neither of which is an `OSError`, and
  the archive walk is advanced outside `inspect`'s per-file guard, so one bad
  member took down the whole run.
- **`rainbow.debug` recovers Windows-codepage characters** instead of replacing
  them. The documented latin-1 fallback was unreachable, because decoding with
  `errors="replace"` never raises, so a cp1252 copyright sign or an accented
  operator name became U+FFFD.
- **`rainbow.debug.xml` reports a UTF-16 placeholder as empty,** not as a
  malformed document: only the UTF-8 BOM was stripped before the emptiness
  test, and these sidecars are commonly UTF-16.
- **The first line of a ChemStation report is classified by its own
  neighbours.** `is_banner[i - 1]` wrapped to the last line of the file when
  `i` was 0.
- **The mzXML reader closes the file it abandons.** It stops at the first scan,
  which left the handle open until the iterator was collected.
- **The instrument module inventory is read from the `acq.macaml` Agilent
  actually writes.** It looked for section headers spelled `DAD (G7117B)`;
  ChemStation names the section for the module and puts the model in the
  section ID, so the inventory was empty for every real acquisition method and
  `metadata['modules']` was absent. The ASM device system fell back to the bare
  chromatograph entry as a result.
- **`rainbow.debug.fields` returns the same answer on every filesystem.** The
  walk sorted names within a directory but took sibling directories in
  `readdir` order, which is creation order on APFS and a hash order on ext4.
  Since a scalar field keeps the first value seen, the reported instrument and
  method depended on the machine. The whole stream is now sorted by relpath,
  which is what the walk already claimed.
- **UTF-16 method and macro files are parsed rather than called binary.** The
  text-or-binary test counted non-printable bytes in the raw file, and UTF-16
  is about half NUL, so every UTF-16 member of that family was classified
  binary and skipped. Seven of the nine committed `.MTH`/`.MAC` fixtures are
  UTF-16.
- **`rainbow.debug` decodes BOM-less UTF-16BE.** The byte order is now inferred
  from where the NULs fall rather than assumed little endian, which turned
  every big-endian sidecar into mojibake.
- **`rainbow.debug.xml.canonical` no longer raises on an empty root.** A
  document like `<Sample/>` converts to a bare string rather than a mapping,
  and the handlers read fields off a mapping. `fields` hid the `AttributeError`
  behind a blanket except; the documented `canonical(parse(path))` call did not.
- **The lxml sequence parser no longer drops peaks from a nested document.** It
  pruned earlier siblings unconditionally after each matched element, so a
  `Signal` inside a `SignalResult` destroyed the `Signal_ID` and `Peak`
  siblings that `SignalResult` had not been read for yet. Agilent's own exports
  do not nest that way, but the reader is pointed at documents rainbow did not
  write, and the two backends are documented to agree.
- **The m/z probe reaches partial `.ms` files.** `_labels_only` was not passed
  to the partial reader, so `rb.mz_resolution` built the full intensity grid for
  those channels to read nothing but the axis off it.
- **ASM export refuses a non-finite value instead of writing `NaN`.** Bare
  `NaN` and `Infinity` are not JSON, and a document holding one is rejected by
  any strict reader outside Python.
- **`export_asm` no longer truncates a file on a handle that cannot hold
  Unicode.** It forced characters through as themselves, so a handle the caller
  opened as cp1252 or latin-1 raised `UnicodeEncodeError` partway through and
  left a file that looked complete. Such a handle now gets escaped JSON, which
  says the same thing; a UTF handle is unchanged.
- **ASM export says when it emits a timestamp with no UTC offset.** That is the
  single reason a default export of most ChemStation and Waters runs does not
  validate, and only the changelog and the concepts page said so. Warned once
  per document, and not at all when the source recorded an offset or
  `utc_offset=` supplied one.
- **A Waters sequence directory is told why it cannot be read.** It was told it
  holds no injection subdirectories, which was untrue of a directory full of
  `.raw` injections; the reason is that sequence reading is implemented for
  Agilent.
- **`pip install rainbow-api[test]` installs `python-lzf`,** so CI runs the two
  LZF `MSProfile.bin` decode tests instead of skipping them.
- **ASM timestamps are ISO 8601.** `measurement time` and `injection time`
  passed the vendor's own spelling straight through, so an exported document
  carried values like `27-Feb-18, 10:11:50` where the Allotrope core schema
  types an ISO 8601 timestamp ("All timestamps MUST be in ISO8601 date/time
  format"). Every vendor path was affected except OpenLab `.dx`, which already
  stores ISO. The ChemStation, Waters, and Agilent sequence spellings are now
  converted; one rainbow cannot parse is omitted rather than passed through,
  since a vendor-format string there is a value no ASM reader can read.

  Most of those formats record local wall clock with no UTC offset, and rainbow
  will not invent one: a fabricated offset would move the recorded instant by
  up to a day. So the default output is ISO 8601 without an offset, which is
  not strict RFC 3339 (what `format: date-time` means). Pass the new
  `utc_offset=` argument to `to_asm`, `export_asm`, and their sequence
  equivalents to supply the offset and get a fully conforming document; an
  offset the source did record is never overridden. See the ASM documentation.
- **The ASM conformance test now checks string formats.** It built its
  validator without a format checker, and jsonschema treats `format` as an
  annotation unless you supply one, so the suite validated structure and never
  checked a single timestamp. That is why the non-ISO timestamps above passed
  it. The `validate` extra now also installs `rfc3339-validator`, without which
  jsonschema silently skips `date-time` even when a checker is supplied, and
  the test skips loudly rather than passing vacuously if it is missing.
- **A non-ultraviolet detector module is no longer reported as an ultraviolet
  one** in a document's instrument inventory. Any module whose type was
  `detector`, or whose name merely contained the word, was filed under the
  ultraviolet class, so an FID, RID, ELSD, mass-spectrometer, or
  charged-aerosol module contradicted the very cube it described. Each now maps
  to the AFO class its cube already uses, matched as whole words with an
  optional module index (`FID1`, `RID1A`, `FID_2`) so `hybrid` and `cascade`
  are not mistaken for detectors. Thermal-conductivity, electron-capture, and
  fluorescence modules get their own AFO classes, and the spelled-out
  ultraviolet names (`Variable Wavelength Detector`, `TUV`, `PDA`) are
  recognized alongside the acronyms.
- **A detector in a gas chromatography document is no longer typed as a liquid
  chromatography one.** AFO makes `liquid chromatography detector` and `gas
  chromatography detector` disjoint siblings, so the generic class used for a
  detector AFO cannot name (a charged-aerosol detector, an analog input) has to
  follow the document it rides in; it was fixed at the liquid one. This applies
  to both the instrument inventory and the per-channel device control document.
  A run with no module inventory at all likewise now declares itself a
  `gas chromatograph` rather than a `liquid chromatograph` when exported as GC.
- **`rb.from_asm` no longer raises on documents rainbow did not write.** It
  tolerated one shape and crashed on the rest: a missing measurement aggregate,
  a lone object where a list is declared, an empty device-control list, and a
  cube described without its `data` member, which the published cube structure
  does not require. It also no longer raises when a field holds something other
  than its declared type: a cube, injection document, or device system that is
  not an object, a device document that is not a list, a name or analyst that is
  not a string, a timestamp written in the `{"value": ...}` form the core schema
  also permits, or cube values that are not the numbers the cube declares.
  Anything it cannot represent is skipped, as an unrepresentable cube always
  was, and an unreadable field costs only itself: the channel still comes back.
  Verified by mutating every field of five documents, rainbow's own and two
  third-party, to each of eleven wrong shapes (10,362 reads, no exception).
- **`rb.read(path, centroid=True, bin_width=...)` no longer warns falsely.** The
  m/z floors describe unit-resolution data, but were applied to calibrated
  MassHunter TOF centroids, which resolve far below them, so a perfectly
  sensible bin was reported as too fine.
- **`rb.mz_resolution(path, centroid=True)`** can inspect a centroid run. MS
  data in an `MSPeak.bin` is parsed only under that flag, so such a run
  previously came back as though it had no MS at all. A quantized centroid
  (an uncalibrated quadrupole, whose peak m/z sit near nominal mass) reports
  its quantization. A calibrated TOF centroid is parsed but reports nothing:
  its peaks carry continuous m/z, so there is no lattice to state, and the
  channel is absent from the result rather than given an invented number.
- **`DataDirectory.list_analog()` no longer raises on a MassHunter DAD's
  telemetry.** It read a trace's description from a key MassHunter does not
  use, so listing the analog traces of a run acquired with a DAD raised
  `KeyError` instead of printing them.
- **`rainbow.debug` reports a missing `lxml` instead of hiding it.**
  `inspect()` recorded the failure per file and `fields()` returned an empty
  record, so an environment without `lxml` looked like a run with no metadata.
- **The `sequence.acaml` reader closes its file deterministically.** The parse
  stops as soon as it has the instrument, which abandons the iterator
  mid-document and left the handle to be closed whenever the interpreter got
  round to it. It is now closed as the reader unwinds.
- **An Agilent MassHunter DAD signal now reports its optics.** The `.cd`
  descriptor gives each signal the same `Sig=`/`Ref=` description Chemstation
  writes, but it was left unparsed, so a `.cg` channel carried no `wavelength`,
  `bandwidth`, or reference band in its metadata while the equivalent `.ch`
  channel did. They are now read with the parser the `.ch` and `.dx` readers
  already share. An ASM export of a MassHunter DAD consequently records each
  channel's detector wavelength setting, and a document that had lost the
  wavelength on the way back through `rb.from_asm` now round-trips intact.

## [1.4.0] - 2026-08-13

### Added
- **Agilent MassHunter DAD support.** A MassHunter `.d` stores its DAD data in
  four files that the Chemstation decoders do not read, so until now a `.d`
  acquired with a diode-array detector returned no UV data at all - silently,
  since MassHunter parsing is opt-in and an unread detector looks the same as
  an absent one. `rb.read` now parses them: `DAD1.cd` describes the signals in
  `DAD1.cg` (one chromatogram each), and `DAD1.sd` describes the spectra in
  `DAD1.sp` - the same two views the Chemstation format splits into `.ch` and
  `.uv` files.

  The spectra become a single (retention time x wavelength) `DataFile` named
  after the `.sp`, and each signal its own, carrying the Chemstation signal
  letter (`DAD1A.cg`, `DAD1B.cg`, ...) since here they share one file. Both
  descriptors give the byte offset of every record they describe, so the data
  files are indexed rather than walked at an assumed stride - signals sampled at
  different rates, and spectra that are not evenly spaced, are read correctly.
  Unlike the Chemstation `.uv`/`.ch` formats there is no delta encoding and no
  scaling factor: the values are plain little-endian float64.

  Spectra whose wavelength axis changes during a run cannot form one grid, and
  are declined with a warning rather than reshaped.
- `rb.read(..., telemetry=True)` also parses the traces a DAD records beside
  its signals (lamp voltage, board and optical-unit temperature). Off by
  default and returned as analog data, matching `.dx` telemetry — including
  that naming one in `requested_files` parses it regardless of the flag.
- `tests/test_masshunter.py::test_dad_*` and the `bronze.D` fixture: a
  four-retention-time slice of a real QQQ+DAD acquisition keeping all five
  absorbance signals, all three telemetry traces, and the full 190-550 nm axis,
  with the telemetry deliberately at a different point count from the signals.

### Changed
- **The MassHunter parser is now always consulted for a `.d`, not only under
  `hrms`/`centroid`.** DAD data is parsed unconditionally, as the Chemstation
  UV formats are; the MS parsing inside remains gated on those flags. A `.d`
  that holds DAD data therefore yields UV `DataFile`s where it previously
  yielded none.

### Fixed
- **`rb.read_metadata()` now reports a MassHunter run's DAD files** alongside
  its MS ones. The MassHunter branch returned as soon as it had found
  `MSProfile.bin`/`MSPeak.bin`, so a run carrying both came back as MS-only
  while `rb.read()` returned its chromatograms and spectra.

## [1.3.1] - 2026-07-22

### Added
- **`hrms` optional-dependency extra** (`pip install rainbow-api[hrms]`), which
  installs `python-lzf` for LZF-compressed Agilent MassHunter `MSProfile.bin`
  segments. The extra was referenced in the docs but never declared, so the
  install warned the extra did not exist and silently installed nothing.
- **`hrms_available` metadata hint** on `rb.read(path)` and
  `rb.read_metadata(path)`, mirroring `centroid_available`: a MassHunter `.D`
  whose `MSProfile.bin` was not parsed now advertises that profile data is
  present and needs `hrms=True`.

### Fixed
- **`rb.read_metadata()` on Agilent MassHunter `.D` folders** now reports the
  `MSProfile.bin`/`MSPeak.bin` datafiles (plus the `hrms_available` /
  `centroid_available` hints) instead of returning an empty datafile list.

## [1.3.0] - 2026-06-24

### Changed
- **Agilent HRMS profile data is now per-scan by default. Breaking:**
  `rb.read(path, hrms=True)` returns the faithful per-scan representation (a
  `rainbow.agilent.masshunter.ProfileDataFile` per flight-time grid) instead of
  the shared-grid `DataFile`. A Q-TOF/TOF `MSProfile.bin` has a per-scan m/z
  axis (the flight-time-to-m/z calibration drifts between scans), so projecting
  every scan onto one shared grid inserts zeros and merges peaks. Pass a
  `bin_width` to opt into the shared grid.
- **`prec` renamed to `precision`** on `rb.read` (and the vendor parsers).
  **Breaking:** code passing `prec=` must now pass `precision=`.
- **`precision` now defaults to `'auto'` and is resolved per file from the
  actual data type:** 4 decimals for high-resolution data (the HRMS profile and
  TOF centroids) and 0 (whole numbers) for unit-resolution data (UV,
  GC/quadrupole MS, ICP-MS, Waters). Previously the default was a flat `0`,
  which silently reduced high-resolution m/z to nominal mass. Pass an explicit
  integer to override (including `0`).

### Added
- **Per-scan (unbinned) HRMS profile representation** (now the default; see
  Changed). `ProfileDataFile` exposes `scan(i)`, `mass_labels(i)`, the shared
  `tof` axis, and the raw `data` matrix. It has no single `ylabels`, and the
  `DataFile` operations that need one shared m/z axis (`ylabels`,
  `extract_traces`, `to_csvstr`, `export_csv`, `plot`) raise a clear error
  pointing at `scan(i)`/`mass_labels(i)` and the documentation. New
  documentation page, "HRMS Profile Data"
  (`docs/source/agilent/hrms_data_model.rst`).
- **`bin_width` argument on `rb.read`** is the single switch for HRMS
  shared-grid binning: omit it for the per-scan representation, pass a width (in
  daltons) to project onto one shared grid. It is fully independent of
  `precision` (which only rounds the reported m/z labels and has no effect on the
  grid). A `bin_width` finer than `10**-precision` is allowed but warns, since
  two bins may then round to the same m/z label.

### Fixed
- **`MSProfile.bin` RLE segments whose first scan opens with a literal run
  (#27).** The run-length-encoded intensity stream is `[point-count word]
  [negated leading-zero count][token stream]`, with the token stream opening at
  4-byte width. The reader instead read a second int32 as a "width flag", which
  happened to decode correctly only when the first token was a width switch
  (the common case) but raised `Malformed MSProfile.bin RLE segment` on
  high-signal scans that open with a literal 4-byte intensity. Fixed in both the
  pure-Python `decompress_inten_list` and the Cython accelerator
  (`_msprofile.pyx`); validated on two real Agilent Q-TOF datasets (every scan's
  decoded maximum matches the independently stored `MaxY`, 0 mismatches across
  all 1256 scans of each).
- **Shared-grid binning no longer emits all-zero columns.** A column of the
  shared grid is meant to be a bin some scan actually filled (empty bins are
  dropped), but the sparse-path branch of `bin_to_grid` keyed its columns off
  point presence rather than nonzero intensity, so points whose recorded
  intensity is `0` produced phantom all-zero columns (about 90 of ~315,000 on
  the default fine grid). The sparse path now drops zero-sum columns, matching
  the dense path.

## [1.2.0] - 2026-06-22

### Added
- **Agilent MassHunter ICP-MS support (issue #25).** ICP-MS `.D` directories
  (e.g. Agilent 7700 / 8900) now parse via a new `parse_icpmsdata`, detected by
  the presence of `MSScan_XSpecific.bin`. Single tune mode and one measurement
  per isotope. Contributed by Jeremy Hourigan (UC Santa Cruz).
- **`format` argument on `rb.read` and `rb.read_metadata`** to force the vendor
  parser (`'agilent'` or `'waters'`), bypassing detection.
- **Content-based vendor detection.** A directory whose name lacks a
  `.D`/`.raw`/`.dx` suffix is identified from its contents; suffixed paths are
  unaffected.
- **Optional Cython accelerator for the Agilent `.ch` decode**
  (`rainbow/agilent/_chdelta.pyx`) - ~11x faster, bit-identical, with a
  transparent pure-Python fallback.

### Changed
- **Faster MS spectrum parsing.** Vectorized binning (shared
  `rainbow/_binning.py`) and lookup-table exponentials replace the per-scan
  loops in the Waters `_FUNC.DAT` and Agilent `.ms` decoders. Output unchanged;
  ~2-3x faster.
- **Test suite migrated to pytest** (added a `test` extra; run with `pytest`).

## [1.1.0] - 2026-06-17

### Fixed
- **MassHunter HRMS profile data is parsed when scans also store centroids.**
  When an acquisition writes `MSPeak.bin` alongside `MSProfile.bin`, each
  `MSScan.bin` record carries two `SpectrumParamValues` blocks (a profile and a
  centroid block; the schema element is `maxOccurs="unbounded"`) instead of one.
  The reader assumed exactly one block, so after the first scan it mis-parsed
  the centroid block as the next scan's fields and crashed (`struct.error`).
  `rainbow` now reads each record at its true stride - taken from the MSTS.xml
  scan count when consistent, otherwise inferred from the record geometry - and
  reads the profile block. Validated on real Agilent Q-TOF (issue #27) and
  TOF-MS datasets.
- **HRMS calibration without `MSMassCal.bin`.** Some Q-TOF/TOF acquisitions omit
  the per-scan `MSMassCal.bin` and keep only the default calibration in
  `DefaultMassCal.xml`; the parser raised `FileNotFoundError` opening the former.
  `rainbow` now falls back to reconstructing each scan's calibration row from
  `DefaultMassCal.xml` (by `CalibrationID`). The per-scan refinement is sub-ppm,
  so the m/z reproduce the per-scan values to <0.0001 Da (checked against the
  `magenta`/`cyan` fixtures, which carry both files).
- **Interrupted acquisitions no longer fail.** When `MSScan.bin` describes more
  scans than `MSProfile.bin` actually contains (an aborted run, sometimes with a
  stale `MSTS.xml` scan count), `rainbow` keeps the complete leading scans
  instead of raising on the truncated segment.

### Added
- **Agilent MassHunter centroid (`MSPeak.bin`) support (issue #37).** `MSPeak.bin`
  stores the peak-picked (centroid) spectrum of each scan - the counterpart to
  the dense profile trace in `MSProfile.bin`. `rb.read(..., centroid=True)` now
  parses it (off by default, like `hrms`). GC-quadrupole centroids are stored as
  m/z directly (validated to 7e-5 relative agreement against the same
  acquisition's `data.ms`); Q-TOF/TOF centroids are stored as time-of-flight and
  are calibrated with the same `DefaultMassCal.xml`/`MSMassCal.bin` path as the
  profile. When a `.D` contains `MSPeak.bin` but is read without the flag,
  `centroid_available` is set in the directory metadata so the option is
  discoverable. The centroid decoding was contributed by denisshragin.
- `tests/test_masshunter.py::TestMasshunterMultiBlock` and
  `TestMasshunterCentroid`: trimmed real TOF-MS fixtures (`gold.D`, a 3-scan
  profile+centroid slice; `copper.D`, the same with a truncated `MSProfile.bin`)
  covering the two-block record stride, the `DefaultMassCal.xml` calibration
  fallback, geometry-based stride inference, incomplete-acquisition recovery, and
  the centroid path (block selection, GC-quad and calibrated-TOF axes, the
  `centroid=True` flag, and the metadata note).

## [1.0.16] - 2026-06-17

### Added
- **Agilent MassHunter HRMS Q-TOF profile support (issue #27).** Q-TOF
  acquisitions store `MSProfile.bin` intensities with a run-length encoding
  rather than LZF compression, which made the parser raise `ValueError: error
  in compressed data`. `rainbow` now detects the encoding from each scan
  segment's own header and decodes it (`decompress_inten_list`). The decode is
  validated against two real datasets (474 and 1256 scans): every scan's
  decoded maximum intensity matches the `MaxY` value stored independently in
  `MSScan.bin`.
- Support for the newer MassHunter `MSScan.xsd` variant, whose complex-type
  references are qualified with the schema's target-namespace prefix (e.g.
  `mstns:ScanRecordType`). These previously raised `KeyError` while reading
  `MSScan.bin`.
- **Polynomial m/z calibration for HRMS.** When `DefaultMassCal.xml` provides a
  polynomial `ValueUseFlags`, `rainbow` now applies the polynomial correction
  (`MSMassCal.bin` stores `[coeff, base, left, right, c0..c5]` per scan) on top
  of the traditional calibration. Validated to <0.0001 Da against m/z that
  Agilent MassHunter BioConfirm exports for the reporter's spectra; the
  traditional calibration alone is ~1-2 ppm off. Files without
  `DefaultMassCal.xml` keep the traditional calibration.
- **Optional compiled accelerator for the MSProfile.bin run-length decode**
  (`rainbow/agilent/_msprofile.pyx`). The decode is an inherently sequential,
  variable-width byte loop; the Cython version is ~100x faster than the
  pure-Python loop and bit-identical. Like the `.uv` accelerator it is optional
  — without a compiler or Cython, `rainbow` falls back to pure Python.
- `tests/test_masshunter.py`: parses trimmed real Q-TOF profile fixtures
  (`magenta.D`, `cyan.D`) end to end without `python-lzf`, cross-checking the
  decoded intensities and validating the calibrated m/z against BioConfirm.
  `tests/test_accelerator.py` adds parity tests for the `_msprofile` extension.

### Changed
- **MassHunter HRMS no longer requires `MSTS.xml`.** The number of retention
  times is now recovered by reading `MSScan.bin` to EOF instead of from
  `MSTS.xml`, which is absent from Agilent OpenLab `.rslt`/`.sirslt` result
  folders. Validated against the `yellow` fixture (centroided) and two real
  HRMS profile datasets, where the recovered count matches `MSTS.xml` exactly.
- The `python-lzf` import is now lazy and only happens when an LZF-compressed
  `MSProfile.bin` segment is actually encountered, so the rest of the
  MassHunter module - including the run-length-encoded Q-TOF profile path -
  imports and runs without `python-lzf` installed.
- **Faster HRMS profile parsing (~8x end to end** on large files; e.g. a 185 MB
  `MSProfile.bin` went from ~35 s to ~4.5 s). The compiled decoder removes the
  decode bottleneck, the per-scan m/z arrays are concatenated instead of routed
  through a ~100M-element Python list, and the (retention time x m/z) grid is
  binned with integer keys in a single pass instead of a global sort (with a
  memory-bounded fallback to the sort-based path). Output is unchanged.

## [1.0.15] - 2026-06-17

### Added
- **Agilent OpenLab CDS (`.dx`) support.** OpenLab 2.x exports a single OPC
  (zip) archive rather than a `.D` directory. `rb.read` now accepts a `.dx`
  path and parses its payloads with the existing Chemstation decoders: the DAD
  spectrum (`.UV`), single-wavelength signals (`.CH`), and—opt-in—instrument
  telemetry (`.IT`). Trace names, units, and detector roles are recovered from
  the `injection.acmd` manifest, since the payload files are named by GUID. The
  DAD spectrum's absorbance is corrected by a `2**-17` fixed-point shift unique
  to this format, validated against the file's own single-wavelength channels.
  Decoding and test data were contributed by an anonymous collaborator.
- `rb.read(..., telemetry=True)` parses `.dx` instrument-telemetry traces
  (pressure, temperature, flow, etc.) as analog data. Off by default, since
  most users only want the detector signals; a telemetry trace named in
  `requested_files` is parsed regardless of the flag.
- `tests/test_agilent.py::test_teal` and `test_teal_telemetry_off`: a `.dx`
  fixture (DAD spectrum, two wavelength channels, two telemetry traces)
  verified end-to-end, plus coverage of the telemetry opt-in behavior.

### Changed
- The `OL` `.uv` decoder (`decode_uv_array`) now reads its raw-double data
  with a single strided NumPy view instead of a per-value Python loop, decoding
  roughly **30× faster** with bit-identical output. This speeds up both `.dx`
  spectra and the existing `131 OL` `.uv` files.

## [1.0.14] - 2026-06-16

### Fixed
- **Cross-platform determinism in directory parsing.** `parse_allfiles` now
  iterates the `.D` directory in sorted order instead of raw `os.listdir`
  order. Directory-level metadata (date, vial position) is chosen by
  `Counter.most_common`, whose tie-break follows insertion order; with an
  unsorted listing this made the chosen value depend on the filesystem's
  ordering, so a `.D` containing files with differently-formatted date strings
  could yield different metadata on macOS vs. Linux. Parsing is now identical
  on every platform.

### Added
- Pre-merge CI (`.github/workflows/ci.yml`): runs the test suite on Python 3.8
  and 3.13 and builds a wheel + sdist on every pull request, so packaging and
  test regressions are caught before merge rather than at release time.

## [1.0.13] - 2026-06-16

### Added
- **Optional compiled accelerator for Agilent `.uv` (DAD) decoding.** The
  retention-time × wavelength absorbance "cube" is delta-encoded and inherently
  sequential, so it cannot be vectorized with NumPy. A new Cython extension
  (`rainbow/agilent/_uvdelta.pyx`) runs this inner loop in C, decoding large
  diode-array files roughly **100× faster** while producing **bit-identical**
  results. See the Performance section of the README.
- `tests/test_accelerator.py`: parity tests asserting the compiled path matches
  the pure-Python fallback across all `.uv` decode paths (delta, partial,
  array), plus a truncated-input safety test.

### Changed
- Releases now build **cross-platform binary wheels** with `cibuildwheel`
  (Linux/macOS/Windows, CPython 3.8–3.13) alongside a source distribution, so
  `pip install rainbow-api` ships the accelerator with no compiler required.
- Unit tests compare decoded absorbance arrays with a floating-point tolerance
  instead of exact text equality, fixing pre-existing 1-ULP failures from
  retention-time accumulation (`test_yellow`, `test_orange`).

### Fixed
- The accelerator is fully optional and transparent: if the extension is not
  built (no compiler or no Cython), `rainbow` falls back to a pure-Python
  decoder with identical output.
- Truncated or corrupt `.uv` streams now raise `ValueError` from the compiled
  path instead of risking an out-of-bounds read (the extension disables Cython
  bounds checks for speed, so the bounds are guarded explicitly).
- The source distribution now includes `_uvdelta.pyx`, so installs on platforms
  without a prebuilt wheel compile the accelerator from source instead of
  failing the build.
