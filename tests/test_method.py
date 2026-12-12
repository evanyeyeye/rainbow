"""
Tests for per-injection method/sample sidecar reading (rainbow.agilent.method).

Fixtures are synthetic .D directories holding a small acq.macaml and SAMPLE.XML
written per-test, with invented operators and method paths, so no real
instrument data is needed and the directory-stripping (PII) behavior is
exercised directly.
"""
import os

from rainbow.agilent import method


# A synthetic acquisition method, laid out the way ChemStation writes one: each
# instrument module is a section named for the module with its model number in
# the section ID, and every other section carries a settings-group ID instead.
# Plus the specific settings the reader distills.
ACQ_MACAML = """<?xml version="1.0" encoding="utf-8"?>
<ACAML xmlns="urn:schemas-agilent-com:acaml15">
  <Doc>
    <DocInfo><CreatedByUser>LAB\\analyst1</CreatedByUser></DocInfo>
    <Content><MethodConfiguration><MethodDescription>
      <Section>
        <Name>Acquisition Method</Name>
        <ID>Acquisition_Method</ID>
        <Section>
          <Name>DAD</Name><ID>G7117B</ID>
        </Section>
        <Section>
          <Name>Column Comp.</Name><ID>G7116B</ID>
          <Section>
            <Name>Left Temperature Control</Name><ID>LeftTemp</ID>
            <Parameter>
              <Name>Temperature</Name><ID>LeftTemp_T</ID>
              <Unit>&#176;C</Unit><Value>40.0</Value>
            </Parameter>
            <Section>
              <Name>Enable Analysis Left Temperature</Name><ID>x</ID>
              <Parameter>
                <Name>Enable Analysis Left Temperature Value</Name><ID>y</ID>
                <Unit>&#176;C</Unit><Value>0.8</Value>
              </Parameter>
            </Section>
          </Section>
        </Section>
        <Section>
          <Name>Multisampler</Name><ID>G7167B</ID>
          <Section>
            <Name>Injection</Name><ID>Injection</ID>
            <Parameter>
              <Name>Injection Volume</Name><ID>Inj_Vol</ID>
              <Unit>&#181;L</Unit><Value>2.50</Value>
            </Parameter>
          </Section>
        </Section>
        <Section>
          <Name>Quat. Pump</Name><ID>G7104A</ID>
          <Parameter>
            <Name>Flow</Name><ID>Flow</ID>
            <Unit>mL/min</Unit><Value>0.700</Value>
          </Parameter>
          <Section>
            <Name>Stoptime</Name><ID>StopTime</ID>
            <Parameter>
              <Name>Stoptime Mode</Name><ID>Mode</ID><Value>Time set</Value>
            </Parameter>
            <Parameter>
              <Name>Stoptime</Name><ID>Stop</ID>
              <Unit>min</Unit><Value>5.00</Value>
            </Parameter>
          </Section>
        </Section>
      </Section>
    </MethodDescription></MethodConfiguration></Content>
  </Doc>
</ACAML>
"""


def _sample_xml(method_path):
    return (
        '<?xml version="1.0"?>\n'
        "<Sample>\n"
        "  <Name>synthetic_sample</Name>\n"
        "  <Amount>0</Amount>\n"
        "  <Multiplier>1</Multiplier>\n"
        "  <Dilution>2</Dilution>\n"
        f"  <ACQMethodPath>{method_path}</ACQMethodPath>\n"
        "</Sample>\n"
    )


def _make_d(tmp_path, acq=ACQ_MACAML, sample=None, encoding="utf-8"):
    """Builds a synthetic .D directory with the given sidecars."""
    d = tmp_path / "synthetic.D"
    d.mkdir()
    if acq is not None:
        (d / "acq.macaml").write_text(acq, encoding="utf-8")
    if sample is not None:
        (d / "SAMPLE.XML").write_bytes(sample.encode(encoding))
    return str(d)


def test_method_settings_are_distilled():
    md = method.parse_injection_metadata(_make_d_tmp())
    assert md["operator"] == "LAB\\analyst1"
    assert md["injection_volume"] == {"value": 2.5, "unit": "µL"}
    assert md["flow_rate"] == {"value": 0.7, "unit": "mL/min"}
    assert md["column_temperature"] == {"value": 40.0, "unit": "°C"}
    assert md["run_time"] == {"value": 5.0, "unit": "min"}


def test_modules_read_from_section_headers():
    md = method.parse_injection_metadata(_make_d_tmp())
    models = {m["name"]: m["model"] for m in md["modules"]}
    assert models == {
        "DAD": "G7117B",
        "Column Comp.": "G7116B",
        "Multisampler": "G7167B",
        "Quat. Pump": "G7104A",
    }


def test_modules_read_from_a_real_acq_macaml():
    # The synthetic fixture above is written to match the vendor layout, so it
    # can agree with the reader and still both be wrong. red.D is a real
    # ChemStation acquisition method and settles which spelling is the real one.
    md = method.parse_injection_metadata("tests/inputs/red.D")
    models = {m["name"]: m["model"] for m in md["modules"]}
    assert models == {
        "Quat. Pump": "G4204A",
        "Valve": "G1160A",
        "DAD": "G4212A",
        "Column Comp.": "G1316C",
        "HiP Sampler": "G4226A",
    }


def _settings_of(md, driver):
    [module] = [m for m in md["module_settings"] if m.get("driver") == driver]
    return module["settings"]


def test_pump_solvents_and_timetable_read_from_a_real_acq_macaml():
    # red.D's quaternary pump, read by the .amx reader's pump table: the same
    # keys an OpenLab method gives.
    md = method.parse_injection_metadata("tests/inputs/red.D")
    pump = _settings_of(md, "AgilentPumpDriver")
    assert pump["flow_rate"] == {"value": 0.5, "unit": "mL/min"}
    assert pump["stop_time"] == {"value": 14.0, "unit": "min"}
    assert pump["solvents"] == [
        {"channel": "A", "solvent": "100.0 % Water V.03", "used": True,
         "percent": {"value": 95.0, "unit": "%"}},
        {"channel": "B", "used": False},
        {"channel": "C", "solvent": "100.0 % Acetonitrile V.03", "used": True,
         "percent": {"value": 0.0, "unit": "%"}},
        {"channel": "D", "solvent": "100.0 % Water V.03", "used": True,
         "percent": {"value": 5.0, "unit": "%"}},
    ]
    # ChemStation's timetable has no starting-conditions row: the start is
    # the solvent table's percentages.
    assert [row["time"]["value"] for row in pump["timetable"]] == \
        [10.0, 10.1, 13.0]
    assert [row["percent_d"]["value"] for row in pump["timetable"]] == \
        [95.0, 5.0, 5.0]
    # "---" (unchanged) is not stated.
    assert all("high_pressure_limit" not in row for row in pump["timetable"])
    # The other modules read by their .amx drivers' tables too.
    assert _settings_of(md, "AgilentSamplerDriver")["injection_volume"] == \
        {"value": 1.0, "unit": "µL"}
    assert [s["signal"] for s in _settings_of(md, "Agilent1200erDadDriver")[
        "signals"] if s["acquire"]] == ["Signal B", "Signal C"]
    valve = [m for m in md["module_settings"] if m["name"] == "Valve"]
    assert valve == [{"name": "Valve", "model": "G1160A"}]


# An older ChemStation binary pump (G1312B): two bottles per channel behind
# its solvent selection valve, the solvent type spelled SolventType_SolventName,
# and a timetable whose first row is the starting conditions.
BINARY_PUMP_MACAML = """<?xml version="1.0" encoding="utf-8"?>
<ACAML xmlns="urn:schemas-agilent-com:acaml15">
  <Doc><Content><MethodConfiguration><MethodDescription>
    <Section>
      <Name>Acquisition Method</Name><ID>Acquisition_Method</ID>
      <Section>
        <Name>Binary Pump (G1312B)</Name><ID>G1312B</ID>
        <Parameter><Name>Flow</Name><ID>Flow</ID>
          <Unit>mL/min</Unit><Value>0.700</Value></Parameter>
        <Table><Name>Solvent Composition</Name><ID>SolventComposition</ID>
          <Row>
            <Parameter><ID>SolventComposition_Channel</ID><Value>A</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel1SolventType_SolventName</ID><Value>H2O</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel1UserName</ID><Value>bottle A1</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel2SolventType_SolventName</ID><Value>MeOH</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel2UserName</ID><Value>bottle A2</Value></Parameter>
            <Parameter><ID>SolventComposition_SelectedSolventChannel</ID><Value>Ch. 2</Value></Parameter>
            <Parameter><ID>SolventComposition_Used</ID><Value>Yes</Value></Parameter>
            <Parameter><ID>SolventComposition_Percentage</ID><Unit>%</Unit><Value>60.0</Value></Parameter>
          </Row>
          <Row>
            <Parameter><ID>SolventComposition_Channel</ID><Value>B</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel1SolventType_SolventName</ID><Value>ACN</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel1UserName</ID><Value>bottle B1</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel2SolventType_SolventName</ID><Value>IPA</Value></Parameter>
            <Parameter><ID>SolventComposition_Channel2UserName</ID><Value>bottle B2</Value></Parameter>
            <Parameter><ID>SolventComposition_SelectedSolventChannel</ID><Value>Ch. 1</Value></Parameter>
            <Parameter><ID>SolventComposition_Used</ID><Value>Yes</Value></Parameter>
            <Parameter><ID>SolventComposition_Percentage</ID><Unit>%</Unit><Value>40.0</Value></Parameter>
          </Row>
        </Table>
        <Table><Name>Timetable</Name><ID>Timetable</ID>
          <Row>
            <Parameter><ID>Time</ID><Unit>min</Unit><Value>Start. Cond.</Value></Parameter>
            <Parameter><ID>PercentA</ID><Unit>%</Unit><Value>60.0</Value></Parameter>
            <Parameter><ID>PercentB</ID><Unit>%</Unit><Value>40.0</Value></Parameter>
            <Parameter><ID>Flow_DisplayValue</ID><Unit>mL/min</Unit><Value>0.700</Value></Parameter>
          </Row>
          <Row>
            <Parameter><ID>Time</ID><Unit>min</Unit><Value>10.00</Value></Parameter>
            <Parameter><ID>PercentA</ID><Unit>%</Unit><Value>5.0</Value></Parameter>
            <Parameter><ID>PercentB</ID><Unit>%</Unit><Value>95.0</Value></Parameter>
            <Parameter><ID>Flow_DisplayValue</ID><Unit>mL/min</Unit><Value>---</Value></Parameter>
          </Row>
        </Table>
        <Section><Name>Stoptime</Name><ID>StopTime</ID>
          <Parameter><ID>StopTime_StopTimeMode</ID><Value>Time set</Value></Parameter>
          <Parameter><Name>Stoptime</Name><ID>StopTime_StopTimeValue</ID><Unit>min</Unit><Value>12.00</Value></Parameter>
        </Section>
      </Section>
    </Section>
  </MethodDescription></MethodConfiguration></Content></Doc>
</ACAML>
"""


def test_a_binary_pump_states_the_bottle_each_channel_draws_on(tmp_path):
    md = method.parse_injection_metadata(_make_d(tmp_path, BINARY_PUMP_MACAML))
    pump = _settings_of(md, "AgilentPumpDriver")
    assert pump["solvents"] == [
        {"channel": "A", "bottle": 2, "solvent": "MeOH", "name": "bottle A2",
         "used": True, "percent": {"value": 60.0, "unit": "%"}},
        {"channel": "B", "bottle": 1, "solvent": "ACN", "name": "bottle B1",
         "used": True, "percent": {"value": 40.0, "unit": "%"}},
    ]
    assert pump["timetable"] == [
        {"time": "Start. Cond.", "percent_a": {"value": 60.0, "unit": "%"},
         "percent_b": {"value": 40.0, "unit": "%"},
         "flow_rate": {"value": 0.7, "unit": "mL/min"}},
        {"time": {"value": 10.0, "unit": "min"},
         "percent_a": {"value": 5.0, "unit": "%"},
         "percent_b": {"value": 95.0, "unit": "%"}},
    ]
    assert pump["stop_time"] == {"value": 12.0, "unit": "min"}
    assert md["run_time"] == {"value": 12.0, "unit": "min"}


def test_a_binary_pump_whose_selected_bottle_is_unreadable_names_none(
        tmp_path):
    # Which bottle channel A draws on is not stated, so neither is its
    # solvent: bottle 1's would be a guess.
    unread = BINARY_PUMP_MACAML.replace(
        "<Value>Ch. 2</Value>", "<Value>---</Value>")
    md = method.parse_injection_metadata(_make_d(tmp_path, unread))
    solvents = _settings_of(md, "AgilentPumpDriver")["solvents"]
    assert solvents[0] == {"channel": "A", "used": True,
                           "percent": {"value": 60.0, "unit": "%"}}
    assert solvents[1]["bottle"] == 1 and solvents[1]["name"] == "bottle B1"


def test_module_settings_reach_the_directory_metadata():
    import rainbow as rb
    metadata = rb.read("tests/inputs/red.D").metadata
    pump = _settings_of(metadata, "AgilentPumpDriver")
    assert len(pump["timetable"]) == 3


def test_a_method_whose_modules_state_no_settings_has_no_module_settings(
        tmp_path):
    # None of these parameter IDs is one a driver table reads.
    bare = ACQ_MACAML.replace("<ID>Flow</ID>", "<ID>Unread</ID>")
    md = method.parse_injection_metadata(_make_d(tmp_path, bare))
    assert len(md["modules"]) == 4
    assert "module_settings" not in md


def test_a_settings_group_is_not_mistaken_for_a_module(tmp_path):
    # Sections under the acquisition method are not all modules. A settings
    # group carries a name-like ID, not a model number, and taking every
    # section would report "Sample Preparation" as an instrument.
    acq = ACQ_MACAML.replace(
        "        <Section>\n          <Name>DAD</Name><ID>G7117B</ID>\n"
        "        </Section>\n",
        "        <Section>\n          <Name>DAD</Name><ID>G7117B</ID>\n"
        "        </Section>\n"
        "        <Section>\n"
        "          <Name>Sample Preparation</Name><ID>SamplePrep</ID>\n"
        "        </Section>\n")
    assert "SamplePrep" in acq
    md = method.parse_injection_metadata(_make_d(tmp_path, acq=acq))
    assert [m["name"] for m in md["modules"]] == [
        "DAD", "Column Comp.", "Multisampler", "Quat. Pump"]


def test_modules_still_read_the_parenthesised_spelling(tmp_path):
    # Some exports title the section "DAD (G7117B)" instead. Both spellings
    # name the same thing, so both are read.
    acq = ACQ_MACAML.replace("<Name>DAD</Name><ID>G7117B</ID>",
                             "<Name>DAD (G7117B)</Name><ID>DAD_Module</ID>")
    md = method.parse_injection_metadata(_make_d(tmp_path, acq=acq))
    models = {m["name"]: m["model"] for m in md["modules"]}
    assert models["DAD"] == "G7117B"


def test_column_temperature_picks_setpoint_not_equilibration_tolerance():
    # The 0.8 degC "enable analysis" tolerance must not be mistaken for the
    # 40.0 degC setpoint.
    md = method.parse_injection_metadata(_make_d_tmp())
    assert md["column_temperature"]["value"] == 40.0


def test_sample_xml_fields(tmp_path):
    d = _make_d(tmp_path, acq=None,
                sample=_sample_xml("C:\\Methods\\my_method.M"))
    md = method.parse_injection_metadata(d)
    assert md["dilution"] == 2
    assert md["multiplier"] == 1
    assert md["sample_amount"] == 0
    assert md["acq_method"] == "my_method.M"


def test_acq_method_strips_directory_which_can_carry_a_name(tmp_path):
    # The directory part of the method path may contain a user's name; only the
    # method file name should survive.
    d = _make_d(tmp_path, acq=None,
                sample=_sample_xml("C:\\Users\\Jane Doe\\Methods\\assay.M"))
    md = method.parse_injection_metadata(d)
    assert md["acq_method"] == "assay.M"
    assert "Jane" not in str(md)


def test_sample_xml_reads_utf16(tmp_path):
    # Real SAMPLE.XML files are UTF-16; the reader must handle that encoding.
    d = _make_d(tmp_path, acq=None,
                sample=_sample_xml("C:\\Methods\\m.M"), encoding="utf-16")
    md = method.parse_injection_metadata(d)
    assert md["dilution"] == 2
    assert md["acq_method"] == "m.M"


def test_missing_sidecars_yield_nothing(tmp_path):
    d = tmp_path / "bare.D"
    d.mkdir()
    assert method.parse_injection_metadata(str(d)) == {}


def test_unreadable_acaml_is_ignored(tmp_path):
    d = _make_d(tmp_path, acq="not xml at all <<<")
    assert method.parse_injection_metadata(d) == {}


def _write_acqmeth(directory, mode):
    """Writes a minimal UTF-16 acqmeth.txt declaring the acquisition mode."""
    text = ("                  MS ACQUISITION PARAMETERS\n\n"
            "General Information\n"
            "------------------\n"
            f"Acquisition Mode         : {mode}\n")
    (directory / "acqmeth.txt").write_bytes(text.encode("utf-16"))


def _ms_file(name, num_ions):
    """A synthetic MS DataFile with ``num_ions`` m/z columns."""
    import numpy as np
    from rainbow.datafile import DataFile
    xlabels = np.arange(5, dtype=float)
    ylabels = np.arange(100, 100 + num_ions, dtype=float)
    data = np.ones((5, num_ions), dtype=np.uint32)
    return DataFile(name, "MS", xlabels, ylabels, data, {})


def test_acquisition_modes_reads_simscan(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "SIM/Scan")  # UTF-16, exercises decode_text
    assert method.acquisition_modes(str(d)) == {"SIM", "Scan"}


def test_acquisition_modes_tolerates_comma_separator(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "SIM, Scan")  # comma form must not be read as Scan-only
    assert method.acquisition_modes(str(d)) == {"SIM", "Scan"}


def test_acquisition_modes_reads_spelled_out_sim(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "Selected Ion Monitoring")  # spelled-out form
    assert method.acquisition_modes(str(d)) == {"SIM"}


def test_acquisition_modes_missing_report_is_none(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    assert method.acquisition_modes(str(d)) is None


def test_tag_acquisition_modes_splits_a_simultaneous_run(tmp_path):
    # A SIM/Scan run: the *SIM*.ms file is the monitored ions, the other the
    # full scan. The mode comes from the method, not the column counts.
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "SIM/Scan")
    scan = _ms_file("data.ms", 50)
    sim = _ms_file("dataSim.ms", 2)
    method.tag_acquisition_modes(str(d), [scan, sim])
    assert scan.metadata["acquisition_mode"] == "Scan"
    assert sim.metadata["acquisition_mode"] == "SIM"


def test_tag_acquisition_modes_pure_sim_method_tags_multi_ion(tmp_path):
    # A pure-SIM method tags even a multi-column channel SIM, from the method
    # alone (not the single-ion fallback).
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "SIM")
    sim = _ms_file("data.ms", 4)
    method.tag_acquisition_modes(str(d), [sim])
    assert sim.metadata["acquisition_mode"] == "SIM"


def test_acquisition_technique_reads_gc_from_sample_inlet(tmp_path):
    # The separation technique is read from the method's "Sample Inlet" line,
    # not inferred from the detectors.
    d = tmp_path / "x.D"
    d.mkdir()
    text = ("              INSTRUMENT CONTROL PARAMETERS:    5977B GCMS\n\n"
            "Sample Inlet             : GC\n"
            "Injection Source         : GC ALS\n")
    (d / "acqmeth.txt").write_bytes(text.encode("utf-16"))
    assert method.acquisition_technique(str(d)) == "GC"


def test_acquisition_technique_reads_lc_from_sample_inlet(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acqmeth.txt").write_bytes(
        "Sample Inlet             : LC\n".encode("utf-16"))
    assert method.acquisition_technique(str(d)) == "LC"


def test_acquisition_technique_missing_report_is_none(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    assert method.acquisition_technique(str(d)) is None


def test_acquisition_technique_falls_back_to_gcms_descriptor(tmp_path):
    # With no "Sample Inlet" line, a GC/MS instrument descriptor still marks the
    # run gas chromatography.
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acqmeth.txt").write_bytes(
        "   INSTRUMENT CONTROL PARAMETERS:  5977B GCMS\n".encode("utf-16"))
    assert method.acquisition_technique(str(d)) == "GC"


def test_acquisition_technique_ignores_gc_in_the_method_path(tmp_path):
    # The fallback reads only the banner line the instrument names itself on.
    # In the real report layout the method path is the fourth line, so a window
    # even a line or two wider takes an LC run filed under a GC-named folder for
    # gas chromatography, which downgrades every UV detector class downstream.
    d = tmp_path / "x.D"
    d.mkdir()
    text = ("                  INSTRUMENT CONTROL PARAMETERS:    1290 Infinity II\n"
            "                  --------------------------------------------\n"
            "\n"
            "   C:\\Chem32\\1\\METHODS\\porting-from-GCMS\\assay.M\n"
            "      Tue Dec 17 10:13:52 2019\n")
    (d / "acqmeth.txt").write_bytes(text.encode("utf-16"))
    assert method.acquisition_technique(str(d)) is None


def test_acquisition_technique_reads_the_banner_in_the_real_layout(tmp_path):
    # The positive case in the same layout: the rule, blank line and path that
    # follow the banner do not stop the instrument's own claim being read.
    d = tmp_path / "x.D"
    d.mkdir()
    text = ("                  INSTRUMENT CONTROL PARAMETERS:    5977B GCMS\n"
            "                  --------------------------------------------\n"
            "\n"
            "   D:\\MassHunter\\Methods\\assay.M\n")
    (d / "acqmeth.txt").write_bytes(text.encode("utf-16"))
    assert method.acquisition_technique(str(d)) == "GC"


def test_tag_acquisition_modes_single_ion_is_sim_without_a_report(tmp_path):
    # With no method report, a single-ion channel is still SIM, but a
    # multi-column grid is left untagged (the exporter then treats it as scan).
    d = tmp_path / "x.D"
    d.mkdir()
    sim = _ms_file("MSD1.MS", 1)
    scan = _ms_file("MSD2.MS", 80)
    method.tag_acquisition_modes(str(d), [sim, scan])
    assert sim.metadata["acquisition_mode"] == "SIM"
    assert "acquisition_mode" not in scan.metadata


def test_tag_acquisition_modes_a_files_scans_decide_over_the_report(tmp_path):
    # Where the method report says the other of what an .ms file's scan records
    # state, the scans (the data) decide and stay as they are; the report's
    # mode is kept as a disagreement. With no report the file keeps the mode
    # its scans state, whatever its number of ions.
    import numpy as np
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "SIM")
    told = _ms_file("MSD2.MS", 2)
    told.metadata["acquisition_mode"] = "Scan"
    told.metadata["scans"] = {"scan_type": np.array(["Scan"] * 5),
                              "monitoring": np.zeros(5, dtype=bool)}
    method.tag_acquisition_modes(str(d), [told])
    assert told.metadata["acquisition_mode"] == "Scan"
    assert told.metadata["acquisition_mode_from"] == "scans"
    assert told.metadata["method_disagrees"] == {"acquisition_mode": "SIM"}
    assert not told.metadata["scans"]["monitoring"].any()
    assert set(told.metadata["scans"]["scan_type"]) == {"Scan"}
    bare = tmp_path / "y.D"
    bare.mkdir()
    one = _ms_file("MSD1.MS", 1)
    one.metadata["acquisition_mode"] = "Scan"
    method.tag_acquisition_modes(str(bare), [one])
    assert one.metadata["acquisition_mode"] == "Scan"
    assert "method_disagrees" not in one.metadata


def test_tag_acquisition_modes_says_what_said_the_mode(tmp_path):
    # Scans that state nothing: a pure method's report says it; a simultaneous
    # run's file name; with no report, one m/z column.
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acqmeth(d, "SIM")
    sim = _ms_file("MSD1.MS", 3)
    method.tag_acquisition_modes(str(d), [sim])
    assert (sim.metadata["acquisition_mode"],
            sim.metadata["acquisition_mode_from"]) == ("SIM", "method report")
    both = tmp_path / "y.D"
    both.mkdir()
    _write_acqmeth(both, "SIM/Scan")
    named = _ms_file("dataSim.ms", 3)
    method.tag_acquisition_modes(str(both), [named])
    assert (named.metadata["acquisition_mode"],
            named.metadata["acquisition_mode_from"]) == ("SIM", "file name")
    bare = tmp_path / "z.D"
    bare.mkdir()
    one = _ms_file("MSD1.MS", 1)
    method.tag_acquisition_modes(str(bare), [one])
    assert (one.metadata["acquisition_mode"],
            one.metadata["acquisition_mode_from"]) == ("SIM", "one m/z column")


# Shared synthetic .D for the read-only tests, built once under a temp dir.
_D_TMP = None


def _make_d_tmp():
    global _D_TMP
    if _D_TMP is None:
        import tempfile
        base = tempfile.mkdtemp()
        d = os.path.join(base, "synthetic.D")
        os.mkdir(d)
        with open(os.path.join(d, "acq.macaml"), "w", encoding="utf-8") as f:
            f.write(ACQ_MACAML)
        with open(os.path.join(d, "SAMPLE.XML"), "wb") as f:
            f.write(_sample_xml("C:\\Methods\\m.M").encode("utf-16"))
        _D_TMP = d
    return _D_TMP


# One row of a MassHunter method report's ion table, as the report holds it.
_ION_ROW = ("<Section><TableID>ScanType_8</TableID><RowIndex>{row}</RowIndex>"
            "<ParameterID>{parameter}</ParameterID>"
            "<ParameterValue>{value}</ParameterValue></Section>")


def _write_acq_method_xml(directory, ions):
    """
    Writes a minimal AcqData/AcqMethod.xml listing ``ions``, each a
    ``(compound, precursor, product, collision energy)`` tuple with invented
    names. The device report is an XML document held as escaped text, as
    MassHunter writes it.
    """
    from xml.sax.saxutils import escape
    rows = "".join(
        _ION_ROW.format(row=row, parameter=parameter, value=escape(str(value)))
        for row, (name, precursor, product, energy) in enumerate(ions)
        for parameter, value in (("CompoundName", name),
                                 ("Report__Header_PrecursorIon", precursor),
                                 ("Report__Header_ProductIon", product),
                                 ("Collision_Energy", energy)))
    report = ('<?xml version="1.0" standalone="yes"?>'
              '<DSRdlReport xmlns="http://tempuri.org/DSRdlReport.xsd">'
              f"{rows}</DSRdlReport>")
    acq = directory / "AcqData"
    acq.mkdir()
    (acq / "AcqMethod.xml").write_text(
        "<DataFileMethodReport><MethodReport><RCDevicesXml>"
        f"{escape(report)}</RCDevicesXml></MethodReport>"
        "</DataFileMethodReport>", encoding="utf-8")


def test_monitored_compounds_read_from_masshunter_method(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acq_method_xml(d, [("<A>", 512.3, 150, 20),
                              ("IS-1", 300.2, 110, ""),
                              ("", 250.0, 100, 10)])  # names no compound
    md = method.parse_injection_metadata(str(d))
    assert md["monitored_compounds"] == [
        {"compound": "<A>", "precursor_mz": 512.3, "product_mz": 150.0,
         "collision_energy": 20.0},
        {"compound": "IS-1", "precursor_mz": 300.2, "product_mz": 110.0,
         "collision_energy": None},
    ]


def test_monitored_compounds_reach_the_directory_metadata(tmp_path):
    import rainbow as rb
    d = tmp_path / "x.D"
    d.mkdir()
    _write_acq_method_xml(d, [("<A>", 512.3, 150, 20)])
    assert rb.read(str(d)).metadata["monitored_compounds"] == [
        {"compound": "<A>", "precursor_mz": 512.3, "product_mz": 150.0,
         "collision_energy": 20.0}]


def test_monitored_compounds_missing_or_unreadable_is_absent(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    assert "monitored_compounds" not in method.parse_injection_metadata(str(d))
    (d / "AcqData").mkdir()
    (d / "AcqData" / "AcqMethod.xml").write_text("not xml at all <<<")
    assert method.parse_injection_metadata(str(d)) == {}


# ---- what a ChemStation LC/MS method states of each MS signal ----

# The MS section of a ChemStation method report, laid out as acq.txt writes
# it: a Scan signal, a SIM signal of two ions (one naming no compound), and an
# inactive one; a later heading's Polarity is not a signal's.
MS_REPORT = """\
=====================================================================
                       Mass Spectrometer Detector
=====================================================================

Mass Spectrometer Detector (G6135B)
===================================

General Information
------- -----------

Use MSD                  : Enabled
Polarity Switch Delay    : 50 ms


Signals
-------

[Signal 1]

Ionization Mode          : AJS-ES
Polarity                 : Negative
Fragmentor Ramp          : Disabled

Scan Parameters

   Time |      Mass Range    |Frag- | Gain|Thres-| Step-
  (min) |    Low   |  High   |mentor| EMV | hold | size
 -------|----------|---------|------|-----|------|-------
    2.50    800.00   1900.00    80    1.0       0  0.20


[Signal 2]

Ionization Mode          : AJS-ES
Polarity                 : Negative

Sim Parameters

  Time  |                  |  SIM   |Frag- |Gain |Actual|               |
  (min) |    Group Name    |  Ion   |mentor|EMV  |Dwell | Compound Name |ISTD
 -------|------------------|--------|------|-----|------|---------------|----
    2.50 1                  1247.60   200    1.0    39   Cpd A-x          0
                            1511.70   150           39                    0

    4.00 2                  1601.20   150    1.0    39   A-very-long-compound 0


[Signal 3]

Not Active


[Signal 4]

Ionization Mode          : AJS-ES
Polarity                 : Positive

Sim Parameters

  Time  |                  |  SIM   |Frag- |Gain |Actual|               |
  (min) |    Group Name    |  Ion   |mentor|EMV  |Dwell | Compound Name |ISTD
 -------|------------------|--------|------|-----|------|---------------|----
    0.00 1                   333.30   100    1.0    80   Cpd C            0


Spray Chamber
----- -------

Polarity                 : Positive

                      END OF MS ACQUISITION PARAMETERS
"""

SIGNALS = {
    # a Scan signal's table rows, and the step every row states
    1: {"polarity": "-", "ionization_mode": "AJS-ES", "fragmentor": 80.0,
        "mz_step": 0.2,
        "scan_parameters": [{"time": 2.5, "mz_low": 800.0, "mz_high": 1900.0,
                             "fragmentor": 80.0, "mz_step": 0.2}]},
    # a SIM table's second group, after a blank line, is read too; a name
    # running past its column's bar stays whole
    2: {"polarity": "-", "ionization_mode": "AJS-ES",
        "monitored_ions": [
            {"mz": 1247.6, "fragmentor": 200.0, "compound": "Cpd A-x"},
            {"mz": 1511.7, "fragmentor": 150.0, "compound": None},
            {"mz": 1601.2, "fragmentor": 150.0,
             "compound": "A-very-long-compound"}]},
    # every ion at one fragmentor: the signal's fragmentor
    4: {"polarity": "+", "ionization_mode": "AJS-ES", "fragmentor": 100.0,
        "monitored_ions": [{"mz": 333.3, "fragmentor": 100.0, "compound": "Cpd C"}]},
}


def _ms_acaml(signals):
    """An acq.macaml whose MS detector section holds these signals:
    [(polarity, [scan rows], [sim rows])], each row a dict of its ids."""
    def table(id_, rows):
        if not rows:
            return ""
        body = "".join(
            "<Row>" + "".join(
                f"<Parameter><ID>{k}</ID><Value>{v}</Value></Parameter>"
                for k, v in row.items()) + "</Row>" for row in rows)
        return (f"<Section><Name>p</Name><ID>p</ID>"
                f"<Table><ID>{id_}</ID>{body}</Table></Section>")
    sections = "".join(
        f"<Section><Name>[Signal {n}]</Name><ID>[Signal{n}]</ID>"
        f"<Parameter><ID>IonizationMode</ID><Value>API-ES</Value></Parameter>"
        f"<Parameter><ID>Polarity</ID><Value>{pol}</Value></Parameter>"
        + table("ScanParameters", scan) + table("SimParameters", sim)
        + "</Section>"
        for n, (pol, scan, sim) in enumerate(signals, 1))
    return f"""<?xml version="1.0" encoding="utf-8"?>
<ACAML xmlns="urn:schemas-agilent-com:acaml15"><Doc><Content>
<MethodConfiguration><MethodDescription>
<Section><Name>Acquisition Method</Name><ID>Acquisition_Method</ID>
<Section><Name>Mass Spectrometer Detector (G6135B)</Name><ID>MSD</ID>
<Section><Name>Signals</Name><ID>Signals</ID>{sections}</Section>
</Section></Section></MethodDescription></MethodConfiguration></Content></Doc>
</ACAML>
"""


def test_ms_signals_read_from_the_method_report_in_utf16(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acq.txt").write_bytes(MS_REPORT.encode("utf-16"))
    assert method.ms_signals(str(d)) == SIGNALS


def test_ms_signals_read_from_an_older_acq_m_report(tmp_path):
    d = tmp_path / "x.D"
    (d / "ACQ.M").mkdir(parents=True)
    (d / "ACQ.M" / "ACQ.TXT").write_bytes(MS_REPORT.encode("utf-8"))
    assert method.ms_signals(str(d)) == SIGNALS


def test_ms_signals_read_from_acq_macaml_first(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acq.txt").write_bytes(MS_REPORT.encode("utf-16"))
    (d / "acq.macaml").write_text(_ms_acaml([
        ("Positive", [{"Fragmentor": "70"}, {"Fragmentor": "90"}], []),
        ("Negative", [], [{"SIMIon": "300.10", "Fragmentor": "100",
                           "CompoundName": "B"}]),
        ("Alternating", [{"Fragmentor": "70"}], [])]), encoding="utf-8")
    assert method.ms_signals(str(d)) == {
        # two Scan rows of different fragmentors state no one fragmentor;
        # each row keeps its own
        1: {"polarity": "+", "ionization_mode": "API-ES",
            "scan_parameters": [{"fragmentor": 70.0}, {"fragmentor": 90.0}]},
        2: {"polarity": "-", "ionization_mode": "API-ES", "fragmentor": 100.0,
            "monitored_ions": [{"mz": 300.1, "fragmentor": 100.0, "compound": "B"}]},
        # a polarity word other than Positive or Negative is not read
        3: {"ionization_mode": "API-ES", "fragmentor": 70.0,
            "scan_parameters": [{"fragmentor": 70.0}]}}


def test_ms_signals_absent_without_a_method(tmp_path):
    d = tmp_path / "x.D"
    d.mkdir()
    assert method.ms_signals(str(d)) == {}
    (d / "acq.txt").write_bytes("General Information\n".encode("utf-16"))
    assert method.ms_signals(str(d)) == {}


def _ms_file_of(name, mz, mode=None):
    """A synthetic MS DataFile recording these ions (its m/z labels)."""
    import numpy as np
    from rainbow.datafile import DataFile
    metadata = {"acquisition_mode": mode} if mode else {}
    return DataFile(name, "MS", np.arange(5, dtype=float), np.asarray(mz, dtype=float),
                    np.ones((5, len(mz)), dtype=np.uint32), metadata)


def test_ms_signals_tag_the_file_by_the_number_both_state(tmp_path):
    """MSD<n>.MS holds [Signal n]. What the file recorded is a check: ions the
    method names that the file did not record, at the coarser of the .ms
    format's 0.05 step and the method's two decimals, are kept as a
    disagreement and not put on the file. A file whose number names no active
    signal is left as it is."""
    import numpy as np
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acq.txt").write_bytes(MS_REPORT.encode("utf-16"))
    scan = _ms_file_of("MSD1.MS", np.arange(800.0, 1900.0, 1.0), "Scan")
    sim = _ms_file_of("MSD2.MS", [1247.6, 1511.7, 1601.2], "SIM")
    off = _ms_file_of("MSD3.MS", [333.3], "SIM")
    other = _ms_file_of("MSD4.MS", [500.0], "SIM")
    method.tag_ms_signals(str(d), [scan, sim, off, other])
    assert scan.metadata == {"acquisition_mode": "Scan", "method_signal": 1,
                             **SIGNALS[1]}
    assert sim.metadata == {"acquisition_mode": "SIM", "method_signal": 2,
                            **SIGNALS[2]}
    assert off.metadata == {"acquisition_mode": "SIM"}
    assert other.metadata == {"acquisition_mode": "SIM",
                              "method_disagrees": {"signal": 4,
                                                   "settings": SIGNALS[4]}}


def test_ms_signals_a_files_own_statement_stays(tmp_path):
    """Labels 0.4 from the method's ions are other ions, not the method's
    rounded: nothing of the signal goes on the file. Where the ions agree, a
    polarity the file states stays, the method's kept beside it."""
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acq.txt").write_bytes(MS_REPORT.encode("utf-16"))
    sim = _ms_file_of("MSD2.MS", [1248.0, 1512.0, 1601.0], "SIM")
    sim.metadata["polarity"] = "+"
    method.tag_ms_signals(str(d), [sim])
    assert sim.metadata == {"acquisition_mode": "SIM", "polarity": "+",
                            "method_disagrees": {"signal": 2,
                                                 "settings": SIGNALS[2]}}
    same = _ms_file_of("MSD2.MS", [1247.6, 1511.7, 1601.2], "SIM")
    same.metadata["polarity"] = "+"
    method.tag_ms_signals(str(d), [same])
    assert same.metadata["polarity"] == "+"
    assert same.metadata["monitored_ions"] == SIGNALS[2]["monitored_ions"]
    assert same.metadata["method_disagrees"] == {"polarity": "-"}


def test_ms_signals_a_scan_range_that_misses_the_file(tmp_path):
    import numpy as np
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acq.txt").write_bytes(MS_REPORT.encode("utf-16"))
    scan = _ms_file_of("MSD1.MS", np.arange(100.0, 500.0, 1.0), "Scan")
    method.tag_ms_signals(str(d), [scan])
    assert scan.metadata == {"acquisition_mode": "Scan", "method_disagrees": {
        "signal": 1,
        "settings": dict(SIGNALS[1], scan_range=(800.0, 1900.0))}}


def test_ms_detectors_two_in_one_report(tmp_path):
    """A report of two MS detectors states each one's signals; a file is
    paired with the detector its header names (MSD<k>)."""
    second = MS_REPORT.split("Mass Spectrometer Detector (G6135B)", 1)[1]
    second = second.replace("Negative", "Positive").split("Spray Chamber", 1)[0]
    report = MS_REPORT.replace(
        "Spray Chamber", "Mass Spectrometer Detector (G6125C)" + second
        + "Spray Chamber", 1)
    d = tmp_path / "x.D"
    d.mkdir()
    (d / "acq.txt").write_bytes(report.encode("utf-16"))
    detectors = method.ms_detectors(str(d))
    assert [x["name"] for x in detectors] == ["G6135B", "G6125C"]
    assert detectors[0]["signals"][1]["polarity"] == "-"
    assert detectors[1]["signals"][1]["polarity"] == "+"
    assert method.ms_signals(str(d)) == {}

    def ms_file(name, header):
        raw = bytearray(0x200)
        text = header.encode("latin-1")
        raw[0x140] = len(text)
        raw[0x141:0x141 + len(text)] = text
        (d / name).write_bytes(bytes(raw))
    import numpy as np
    ms_file("MSD1.MS", "MSD2, Initial Scan Range=800.0-1900.0")
    one = _ms_file_of("MSD1.MS", np.arange(800.0, 1900.0, 1.0), "Scan")
    method.tag_ms_signals(str(d), [one])
    assert (one.metadata["method_detector"], one.metadata["method_signal"],
            one.metadata["polarity"]) == (2, 1, "+")
    ms_file("MSD1.MS", "Initial Scan Range=800.0-1900.0")
    bare = _ms_file_of("MSD1.MS", np.arange(800.0, 1900.0, 1.0), "Scan")
    method.tag_ms_signals(str(d), [bare])
    assert "method_signal" not in bare.metadata


def test_ms_signals_two_alike_go_by_the_files_number(tmp_path):
    """Two Scan signals over one range: the one numbered as the file is its;
    a file of another name, among several, is left untagged."""
    d = tmp_path / "x.D"
    d.mkdir()
    scan = {"MassRangeLow": "100", "MassRangeHigh": "500"}
    (d / "acq.macaml").write_text(_ms_acaml([
        ("Positive", [{"Fragmentor": "70", **scan}], []),
        ("Negative", [{"Fragmentor": "90", **scan}], [])]), encoding="utf-8")
    one = _ms_file_of("MSD1.MS", [150.0, 300.0], "Scan")
    two = _ms_file_of("MSD2.MS", [150.0, 300.0], "Scan")
    other = _ms_file_of("scan.ms", [150.0, 300.0], "Scan")
    method.tag_ms_signals(str(d), [one, two, other])
    assert (one.metadata["polarity"], two.metadata["polarity"]) == ("+", "-")
    assert other.metadata == {"acquisition_mode": "Scan"}


def test_acq_macaml_is_parsed_once_per_read(monkeypatch):
    import rainbow as rb
    from rainbow.agilent import acaml
    calls = []
    real = acaml.read
    monkeypatch.setattr(acaml, "read", lambda src: calls.append(src) or real(src))
    rb.read("tests/inputs/red.D")
    assert len(calls) == 1


def test_a_d_holding_an_amx_too_reads_only_its_own_method(tmp_path):
    # OpenLab writes its .amx into a .sirslt, whose .D-shaped view never holds
    # an acq.macaml; ChemStation writes acq.macaml into a .D and no .amx. A .D
    # holds both only if a method was copied into it, and then the .D's own
    # record of what ran is kept: an .amx beside it may be another method, or
    # this one edited since. Here an LC/MS method sits beside an LC run.
    import shutil
    import rainbow as rb
    from rainbow.agilent import amx

    alone = rb.read_metadata("tests/inputs/red.D")["metadata"]
    run = str(tmp_path / "red.D")
    shutil.copytree("tests/inputs/red.D", run)
    source = "tests/inputs/jade.sirslt/example_MS_with_SIM.amx"
    shutil.copy(source, run)
    stray = amx.read(source)
    both = rb.read_metadata(run)["metadata"]

    # Everything the acq.macaml states is unchanged, the modules among it:
    # the run's own five, not the .amx's mass spectrometer.
    assert {key: both[key] for key in alone} == alone
    assert [module["name"] for module in both["module_settings"]] == [
        "Quat. Pump", "Valve", "DAD", "Column Comp.", "HiP Sampler"]
    assert stray["module_settings"][0]["driver"] == "LCSQ"
    # Nor does the .amx fill in what the acq.macaml leaves out: it is not
    # read at all, so the run states nothing more than it did alone.
    assert both == alone
