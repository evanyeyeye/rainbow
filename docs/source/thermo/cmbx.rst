.. _cmbx:

Chromeleon .cmbx File Structure
===============================

A :code:`.cmbx` is the file Chromeleon 7 writes when it backs up or exports
data from its database: a zip archive. Nothing in it is encrypted; the
larger parts are compressed with LZMA2 or gzip. This description was worked
out from two backups Chromeleon 7.3.1 wrote of Vanquish sequences with CAD
and ISQ EC detectors: one of a shutdown blank, and one of a sample injection
with its channels and mass spectra. Every channel of the second reads as its
record states it (point count, minimum and maximum), and its CAD channel is
Chromeleon's AIA export of it, value for value.

:code:`rb.read` reads a backup of one injection as a run, and
:code:`rb.read_sequence` a backup of several as a sequence: each channel is
a DataFile, the detector's (:code:`CAD_1`) by default and the instrument's
pressures and temperatures with :code:`telemetry=True`, and the mass spectra
are read as from a Thermo :code:`.raw`. :code:`rb.read_metadata` reads the
sequence, injections, methods and audit trails.

Archive members
---------------

.. list-table::
   :widths: 30 70
   :header-rows: 1

   * - Member
     - Content
   * - :code:`header.xml`
     - :code:`<ChromeleonHeader>`: the Chromeleon version
       (:code:`GeneratorVersion`) and creation time (:code:`CreationDate`, a
       FILETIME), and a tree of :code:`<ChromeleonElement>` items, each with
       its name, Chromeleon URL and :code:`ItemType`
       (:code:`Dionex.Chromeleon.Data.Sequence`, :code:`.Injection`,
       :code:`.InstrumentMethod`, :code:`.AuditTrail`, ...). A sequence names
       its :code:`.cmd` member (:code:`Filename`); an item with raw data
       names its member (:code:`RawDataFilename`)
   * - :code:`<sequence>.cmd`
     - The sequence's items as protocol-buffer records
   * - :code:`<n>_<id>.raw`
     - An item's raw data: a channel's points (:code:`Data.Signal`), the
       mass spectra (:code:`Data.MSRawItem`, a Thermo :ref:`.raw
       <thermo-raw>` file as it is) or an audit trail
       (:code:`Data.AuditTrail`, a chain of :code:`CpAu` blocks). The
       header names the item's :code:`RawDataFileId`, which its record names
       too

Compressed blocks
-----------------

Each block is a four-letter magic, a short header, the LZMA2
dictionary-size byte and a raw LZMA2 stream:

.. list-table::
   :widths: 15 85
   :header-rows: 1

   * - Magic
     - Header before the dictionary-size byte
   * - :code:`DIAC`
     - Version, compressed size, uncompressed size (uint32 each)
   * - :code:`CpXm`
     - Version and a uint16 (an instrument method's XML)
   * - :code:`CpAu`
     - Two uint16, a uint32, the uncompressed size and a uint32 (one block
       of audit trail messages; blocks follow one another)

Inside each is UTF-8 XML rooted at :code:`<CmData>`. Smaller XML parts of a
record are gzip.

The .cmd records
----------------

The :code:`.cmd` is a protocol-buffer message: one header record (field 18)
per item, then one body record (field 19) per item, in the same order. A
header gives the item's type (field 3, whose field 3 is its name), its own
id (field 5) and its parent's (field 6), each a GUID as two fixed64.

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Item
     - Body fields read
   * - Sequence
     - 21: instrument (2), instrument controller (3), the channel shown (4);
       27.1: Chromeleon version; 28: name
   * - Injection
     - 19: type (3), status (4), position (5), injection volume (6, a
       float64, in µL), injection time (7.1, ISO 8601); 28: name; 40, once
       per method: its kind (40.1: 0 the processing method, 1 the
       instrument method) and name (40.2.5)
   * - Signal (a channel)
     - 5.3: the number of points (4); the time axis (5: its end, 2, a
       float64, and unit, 3); the value axis (6: minimum, 1, and maximum,
       2, float64, unit, 3, and quantity, 4, such as :code:`Pressure`); the
       device (11) and its driver (12); 5.6: the raw data file id; 28:
       name. Its parent is the injection
   * - MSRawItem
     - 5.6: the raw data file id; 28: name (:code:`ISQEC`)
   * - InstrumentMethod
     - 11: instrument (1), controller (2), the method (3, a :code:`CpXm`
       block); 28: name

A Chromatogram record per channel holds nothing more: Chromeleon
integrates a chromatogram when it shows it, so a backup stores no peaks.

Channels
--------

A channel's raw data is a list of sections, each an eight-byte tag, a
uint64 size that counts the tag and itself, and a body. The first is
:code:`SignHdr`, which names the channel and its injection; then come the
points, about a minute of them per section, in one of two forms. Their
integers are sign-magnitude varints: the first byte holds the sign (bit 6)
and six bits of the magnitude, each further byte seven more, and bit 7 of
each says that another byte follows.

.. list-table::
   :widths: 20 80
   :header-rows: 1

   * - Section
     - Body
   * - :code:`PtsDDCmp`
     - A version (1) and a 0; the uncompressed and the compressed size;
       the LZMA2 dictionary-size byte and an LZMA2 stream of (time in
       minutes, value) float64 pairs. A detector's signal (:code:`CAD_1`,
       the CAD's :code:`Background_Current`) and the temperatures, whose
       points are irregularly spaced, are kept so. The first section
       holds the point at time zero alone
   * - :code:`PtsLDiff`
     - The first point's time in minutes (float64), then integers: a
       version (1), the points per minute (6000 for 100 Hz), a scale as
       numerator and denominator (0.01), the first value, and one
       difference to the previous value per further point, ended by a
       negative zero. Each value is the integer times the scale, so the
       pump pressures, kept so, lose nothing

A channel is a detector's when its name says which (:code:`CAD_1`,
:code:`UV_VIS_1`: the same rule as for an AIA export), and analog data
otherwise.

Instrument methods
------------------

The method XML (:code:`<Method>`) holds the instrument's whole symbol table,
every device with every property it has, and the method itself as a tree of
nodes: a stage (:code:`InstrumentSetup`, :code:`Equilibration`,
:code:`Inject`, :code:`Run`, ...) holds timed steps (:code:`Time`, in
minutes, :code:`-Infinity` before the run starts), and each holds property
and command steps, each a device symbol and a value as Chromeleon writes it
(:code:`Lower_Pump.Analytical_Pump.Flow.Nominal` = :code:`1.000 [ml/min]`).
**rainbow** returns those steps in order, which is the script Chromeleon's
method editor shows, and the devices the symbol table lists.

Audit trails
------------

Each message is an :code:`<Item type="AuditTrailMessage">` with its
:code:`Time` (ISO 8601 with the controller's UTC offset), :code:`Level`,
:code:`Category`, :code:`Message` and, for a device's message,
:code:`Device`.

Not read
--------

Processing methods, report definitions and data presentation layouts.
Raw data of another kind than the three above (a diode-array's 3D field,
which these backups do not hold) is named in a warning and left out.
