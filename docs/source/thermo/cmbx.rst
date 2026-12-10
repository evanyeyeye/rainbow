.. _cmbx:

Chromeleon .cmbx File Structure
===============================

A :code:`.cmbx` is the file Chromeleon 7 writes when it backs up or exports
data from its database: a zip archive. Nothing in it is encrypted; the
larger parts are compressed with LZMA2 or gzip. This description was worked
out from a backup Chromeleon 7.3.1 wrote of a Vanquish sequence with CAD and
ISQ EC detectors, holding one injection (a shutdown blank).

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
     - An item's raw data. An audit trail's is a chain of :code:`CpAu`
       blocks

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
     - 19: type (3), status (4), position (5), injection time (7.1, ISO
       8601); 28: name; 40.2.5: instrument method
   * - InstrumentMethod
     - 11: instrument (1), controller (2), the method (3, a :code:`CpXm`
       block); 28: name

An injection's volume is not read: the one injection in the backup this was
worked out from is a blank, which injects nothing.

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

Chromatogram channels. The backup this was worked out from holds no signal,
so their layout in a backup is not known; a backup whose items list raw data
other than audit trails says so in a warning. Also not read: report
definitions and data presentation layouts.
