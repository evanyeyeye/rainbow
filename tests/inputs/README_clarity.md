# DataApex Clarity `.prm` test files

Four real single-injection runs from Clarity, kept for the `.prm` reader's
tests (`tests/test_clarity.py`). Two come with the AIA (`.cdf`) export that
Clarity wrote for them.

| File | Clarity | Instrument | Holds |
| --- | --- | --- | --- |
| `clarity/azure.prm` | 8.6.1.69 | Agilent 1100, DAD (G1315A) | Two DAD signals (220 and 254 nm, 5 Hz) and the DAD spectra (190-400 nm, 106 wavelengths). Normal-phase isocratic method. |
| `clarity/beige.prm` | 8.6.0.46 | Agilent 1120 Compact LC, DAD | One DAD signal (250 nm, 2.5 Hz) and four Colibrick A/D inputs (a CAD): one at 100 Hz, three at 12.5 Hz, in mV. The method's own stop time is off, so the run time comes from Clarity's acquisition stop. |
| `clarity/cerise.prm`, `clarity/cerise.cdf` | 8.6.1.69 | Agilent 1100, VWD (G1314A) | One VWD signal (260 nm) at the VWD's odd rate, 3.434 Hz. Three of the nine method slots hold a stale method from a different instrument (an 1120); the gradient timetable is stored out of time order. |
| `clarity/denim.prm`, `clarity/denim.cdf` | 8.5.0.64 | Agilent 1260, DAD (G4212B) | One DAD signal (210 nm, 0.625 Hz). The PDA method slot holds an older revision of the method, with a different gradient. The method name is stored without a folder. |

Each `.cdf` is Clarity's own export of its `.prm`: its `ordinate_values` are
the `.prm` signal bit for bit.

## How they were anonymised

Every change is a same-length, in-place replacement of text, so no length
field, offset or compressed block moved, and each file is the same size, byte
for byte, as Clarity wrote it. No data bytes were touched.

- Sample IDs and names, method names, project and sequence names (and the
  folders in the method, sequence and data paths that carry them), the
  method descriptions, the Windows user name, the acquisition PC's host name
  and the Clarity licence serial number were replaced by placeholders of the
  same length (`ELN0000-001`, `SMP-001`, `Demo_CAD_18mins`, `PRJ000001`,
  `operator`, `LABPC0001`, `000-000000`, ...). The parts of a name that only
  describe the chromatography, such as `Col2_DEA_5IPA_EtOH_blank_T3` or
  `15-50 HAA`, were kept.
- The instrument names are now `HPLC1` (azure), `LC-2` (beige), `HPLC-3`
  (cerise) and `HPLC4` (denim). Each Agilent module serial number became a
  placeholder (`DE00000001` to `DE00000017`), one per original serial, so
  modules that shared a serial (the 1120's) still share one. The Colibrick's
  serial is `0001`, and the instruments' LAN addresses were moved to other
  private addresses of the same length.
- In a `.prm`, the replacements were made in UTF-16LE wherever the text
  appears (Clarity's strings, the audit trail and the escaped method XML)
  and in latin-1 in the fixed text slots of the 256-byte file header only.
- In a `.cdf`, they were made in the netCDF attribute strings and the
  `peak_name` characters.
- Agilent module models and firmware, column, eluent and solvent
  descriptions, the method settings, dates and the `Administrator` Clarity
  account were kept.

After anonymising, each file was checked:

- none of the replaced strings is left, in latin-1 or UTF-16LE, in the file
  or inside any gzip or zlib block in it;
- rainbow reads every signal, spectrum and time axis identically from the
  original and the anonymised file, and all metadata identically apart from
  the replaced text;
- every numeric variable of each `.cdf` is unchanged, and still equals its
  `.prm` signal.

The files were renamed after a colour; the `source_file_reference` in each
`.cdf` still names its `.prm` by the run's (anonymised) Clarity name.
