# Thermo Chromeleon test files

One real run from Chromeleon 7.3, exported from its database, kept for the
Thermo `.raw` and AIA readers' tests (`tests/test_thermo.py`,
`tests/test_aia.py`). The instrument is a Vanquish UPLC with a charged aerosol
detector (CAD) and an ISQ EC single quadrupole MS.

| File | Holds |
| --- | --- |
| `chromeleon/ivory.cdf` | The CAD channel (`CAD_1`, pA, 10 Hz, 6 min) as Chromeleon's AIA export, with its four integrated peaks. |
| `chromeleon/ivory.raw` | The MS data as a Thermo Finnigan file, format version 66: 717 positive-ESI full scans, m/z 100-1000, centroided (packet type 24). |

## How they were anonymised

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

## No .cmbx

No Chromeleon backup is bundled: the one this reader was worked out from
names a client in its URLs and audit trail. `tests/test_thermo.py` builds
synthetic backups instead, and checks a real one when the environment
variable `RAINBOW_CHROMELEON_EXAMPLES` names a folder of real files.
