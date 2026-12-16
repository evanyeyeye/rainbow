# Thermo Chromeleon test files

Two real runs from Chromeleon 7.3, kept for the Thermo `.raw`, Chromeleon
backup and AIA readers' tests (`tests/test_thermo.py`, `tests/test_aia.py`).
The instrument is a Vanquish UPLC with a charged aerosol detector (CAD) and
an ISQ EC single quadrupole MS.

| File | Holds |
| --- | --- |
| `chromeleon/ivory.cdf` | The CAD channel (`CAD_1`, pA, 10 Hz, 6 min) as Chromeleon's AIA export, with its four integrated peaks. |
| `chromeleon/ivory.raw` | The MS data as a Thermo Finnigan file, format version 66: 717 positive-ESI full scans, m/z 100-1000, centroided (packet type 24). |
| `chromeleon/jade.cmbx` | A second run's seven channels as its Chromeleon backup holds them: `CAD_1` and `Background_Current` (10 Hz), the two pump pressures (100 Hz, stored as differences) and three temperatures. The MS data is left out for size; the tests add `ivory.raw` in its place. |
| `chromeleon/jade.cdf` | That run's CAD channel as Chromeleon's AIA export. |

## How they were anonymised

### ivory

Every change is a same-length, in-place replacement of text, so no length
field or offset moved, and each file is the same size, byte for byte, as
Chromeleon wrote it. No data bytes were touched.

- The sample and sequence name, the acquisition PC's host name (in upper and
  lower case), the instrument's serial number and the Windows user name were
  replaced by placeholders of the same length (`SST_Sample_Anonymised1`,
  `LABPC00001`, `0000000`, `operator`).
- In the `.raw`, the replacements were made in UTF-16LE (its strings) and in
  ASCII; in the `.cdf`, in the netCDF attribute strings.
- No original token is left in either file, in any encoding. Every signal,
  scan, scan index entry and peak reads the same as in the original files;
  only the replaced metadata fields differ.

### jade

The real backups name clients (in method names, URLs and audit trails), so
neither is bundled. `jade.cmbx` was written for the tests instead, from the
real backup's parts that hold no names:

- each channel's raw data file, byte for byte (it holds the channel's name,
  its injection's id and a timestamp, and the points);
- each channel's record from the sequence's `.cmd` stream, byte for byte
  (units, ranges, point counts, device, driver and the raw data file's id);
- a sequence, injection, instrument method and audit trail written for the
  test, with placeholder names (`Demo sequence`, `SST_Sample_Anon02`,
  `Method A`, `labpc00001`) and the real injection's time, volume and vial.

Every channel reads the same from `jade.cmbx` as from the real backup:
points, times and metadata. `jade.cdf` is the real export with the sample
name and the Windows user name replaced in place by placeholders of the same
length; its signal, peaks and every other field read as before.

`tests/test_thermo.py` also builds synthetic backups for the parts these
files do not cover, and checks real files when the environment variable
`RAINBOW_CHROMELEON_EXAMPLES` names a folder of them.
