.. _thermo-raw:

Thermo .raw File Structure
==========================

A Thermo :code:`.raw` is a single little-endian file (a Waters :code:`.raw`
is a folder; **rainbow** tells them apart by that). This description was
worked out from a file Chromeleon 7.3 exported for an ISQ EC single
quadrupole, format version 66, with the unfinnigan project's
reverse-engineered description of the format as a guide. Every scan
**rainbow** decodes is checked against the file's scan index: the scan's
summed intensity is the index's total ion current, and its largest pair is
the index's base peak and base-peak m/z.

Only versions 64 to 66 (64-bit addresses: Xcalibur 3 and later, Chromeleon
7) are read. Strings are a uint32 character count and UTF-16LE characters.

File header
-----------

.. list-table::
   :widths: 15 15 70
   :header-rows: 1

   * - Offset
     - Size
     - Content
   * - 0x00
     - 2
     - Magic :code:`01 A1`
   * - 0x02
     - 18
     - :code:`Finnigan` in UTF-16LE
   * - 0x24
     - 4
     - Format version (66)
   * - 0x28
     - 1328
     - Not read; the header is 1356 bytes in all

The sample (sequence row) and autosampler records follow. Chromeleon leaves
them nearly empty; the one string it fills is the path of the file in its
data vault, at 0x5B8 in version 66.

RawFileInfo
-----------

**rainbow** finds the RawFileInfo by its shape rather than by parsing the
records before it, whose layout varies with the writer. Offsets are from its
start.

.. list-table::
   :widths: 15 15 70
   :header-rows: 1

   * - Offset
     - Size
     - Content
   * - 0x00
     - 4
     - Whether a method file is embedded (0 or 1)
   * - 0x04
     - 16
     - Acquisition date and time: year, month, weekday, day, hour, minute,
       second, millisecond (uint16 each), local time
   * - 0x1C
     - 4
     - Number of controllers (devices)
   * - 0x328
     - 8
     - Address of the scan data
   * - 0x330
     - 16 x 64
     - Controller entries: device type (int32: 0 MS, 1 MS analog, 2 analog,
       3 PDA, 4 UV, 5 status), index (int32) and the address of the
       controller's run header (uint64)

**rainbow** reads the MS controllers. Another controller is named in a
warning and skipped: its scan packets are laid out differently and none has
been seen.

Run header
----------

One per controller. Offsets are from its start.

.. list-table::
   :widths: 15 15 70
   :header-rows: 1

   * - Offset
     - Size
     - Content
   * - 0x08, 0x0C
     - 4, 4
     - First and last scan number
   * - 0x30
     - 8
     - Largest total ion current (float64)
   * - 0x38, 0x40
     - 8, 8
     - Low and high m/z of the run
   * - 0x48, 0x50
     - 8, 8
     - Start and end time, in minutes
   * - 0x1CF0
     - 8
     - Address of the scan index
   * - 0x1CF8
     - 8
     - Address of the scan data
   * - 0x1D00, 0x1D08
     - 8, 8
     - Addresses of the status log and the error log
   * - 0x1D18, 0x1D20
     - 8, 8
     - Addresses of the scan trailer and the scan parameters

The instrument record follows the run header: a few bytes, then the
instrument's name, model, serial number and software version as strings.

Scan events
-----------

The error log (a uint32 count, then a float32 time and a string per entry)
is followed by the scan event templates: a uint32 count of segments, and for
each a uint32 count of events. In version 66 an event is a 136-byte
preamble, the precursors (a uint32 count, zero for a single quadrupole), the
mass ranges (a uint32 count, then a float64 low and high each), a uint32, a
uint32 count of float64 parameters and the parameters, 20 more bytes and the
event's name (:code:`Positive`).

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Preamble byte
     - Content
   * - 4
     - Polarity: 0 negative, 1 positive
   * - 5
     - Scan mode: 0 centroid, 1 profile
   * - 6
     - MS order: 1 for MS
   * - 7
     - Scan type: 0 full, 1 zoom, 2 SIM, 3 SRM, 4 CRM
   * - 11
     - Ionization: 0 EI, 1 CI, 2 FAB, 3 ESI, 4 APCI, 5 NSI, 6 TSP, 7 FD,
       8 MALDI, 9 GD

Each scan event is one DataFile: :code:`MS` for a run of one event, as here,
and :code:`MS 1 +`, :code:`MS 2 -` (number and polarity) for several. Its
metadata carries the event's polarity, scan mode, MS order, scan type
(:code:`acquisition_mode` :code:`Scan` for a full scan, :code:`SIM` for
SIM), ionization, mass ranges and name.

Scan index
----------

One 88-byte entry per scan (version 66), at the run header's scan index
address.

.. list-table::
   :widths: 15 15 70
   :header-rows: 1

   * - Offset
     - Size
     - Content
   * - 0x08, 0x0A
     - 2, 2
     - Scan event and segment
   * - 0x0C
     - 4
     - Scan number, counting from the run header's first
   * - 0x10
     - 4
     - Packet type (its low 16 bits)
   * - 0x18
     - 8
     - Retention time in minutes
   * - 0x20, 0x28, 0x30
     - 8 each
     - Total ion current, base-peak intensity and base-peak m/z
   * - 0x38, 0x40
     - 8, 8
     - Low and high m/z of the scan
   * - 0x48
     - 8
     - Offset of the scan's packet descriptor from the scan data address

Scan packets
------------

Packet type 24, a centroid list, is the one read. The index points at a
56-byte descriptor, which comes *after* the scan's data:

.. list-table::
   :widths: 15 15 70
   :header-rows: 1

   * - Offset
     - Size
     - Content
   * - 0x14
     - 8
     - Offset of the scan's pairs from the scan data address
   * - 0x30
     - 4
     - Size of the pairs in bytes

The pairs are (m/z, intensity) float32 pairs in increasing m/z, followed by
one flag byte per pair (not read), and then the descriptor. A scan event stored in another packet type (a
profile scan, for one) is named in a warning and skipped.

The m/z are calibrated and on no lattice, so they are binned onto a shared
axis (1 Da by default), summing the intensities that fall in a bin. With
:code:`bin_width='recorded'` each scan's centroids are kept as they are, in a
per-scan DataFile, as for the other continuous-m/z formats.
:func:`rainbow.mz_resolution` reports no grid for such a channel.

Not read
--------

The status log (pressures, temperatures and voltages over the run), the tune
file, the per-scan trailer records and an embedded method file.
