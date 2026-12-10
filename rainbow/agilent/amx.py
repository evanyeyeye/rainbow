"""
Read an Agilent OpenLab CDS acquisition method (.amx).

An .amx is an Open Packaging Conventions (zip) package, like a .docx::

    [Content_Types].xml, _rels/.rels      the package's own parts
    package/services/metadata/core-properties/<id>.psmdcp
                                          title, version, created, modified
    Agilent/MethodType                    "AcquisitionMethod" (UTF-16)
    Agilent/ReportableInformation         the method as ACAML: one Section
                                          per module, each Parameter with
                                          its name, ID, value and unit
    DeviceMethodSettings/<driver>%231     one part per module, named for its
                                          driver (AgilentPumpDriver,
                                          Agilent1200erDadDriver, LCSQ, ...):
                                          the settings as the driver keeps
                                          them
    MethodProperties/MethodProperties     technique (LC, GC) and run time
    SchemaVersion/SchemaVersion
    *.chk                                 SHA-1 of the part beside it

The settings are read from ``ReportableInformation``, the method as OpenLab
reports it: the same ACAML a ChemStation .D keeps as ``acq.macaml``, with each
value in the unit it states. The driver parts keep some values as codes: in
every method read so far, the DAD part's ``<Slitwidth>2`` is reported as
``4 nm``, its ``<Peakwidth>4`` as ``> 0.1 min (2 s response time) (2.5 Hz)``,
and its analog attenuation ``10`` as ``1000 mAU``; and no driver part states a
unit. So the driver parts are read for which modules the method drives (the
driver's name and the module type it records: its root's ``ModuleType``, or
for a single quad's ``<MSAcqMethod>`` its ``<msModel>``), and the report for
what each is set to. An integrated LC's report gives every module the
system's type (a 1220 Infinity II: G4290B) where its driver parts record each
component's own (the pump G4281B, the sampler G4282B); a module no driver part
records the type of is matched to a driver by its name (:func:`driver_named`).

What a module's report section states is read by its driver's table in
:data:`MODULES`: the ACAML parameter IDs read, each to the field it is
stated as. A report table's row is one of a driver table's rows where it
holds that table's first ID, so one report table can hold rows of two kinds
(a single quad's scan row and its SIM ion rows). A module whose driver has no table is listed (name, model,
driver) with no settings. A value the report leaves empty, or writes as
``---`` (a timetable row that does not change it), is not stated.

"""
import os
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

from rainbow.agilent import acaml

# The report's timing rows, which each module's section carries.
_TIMES = {
    'StopTime_StopTimeMode': 'stop_time_mode',
    'StopTime_StopTimeValue': 'stop_time',
    'PostTime_PostTimeMode': 'post_time_mode',
    'PostTime_PostTimeValue': 'post_time',
}

# One table per module driver, keyed by the driver's name as its part is
# named (DeviceMethodSettings/<driver>%231). In each:
#
#   settings   parameter ID -> field, for the section's parameters outside
#              a table (in its sub-sections too)
#   tables     table name -> {parameter ID -> field}: each row of the
#              section's tables that holds the first of those IDs is stated
#              under that name, one dict per row, in the report's order
#   run        run-level key -> field: what the module states that rainbow
#              states for a whole run (as a .D's acq.macaml gives it)
#   finish     (optional) a function given the settings once read, to tidy
#              them in place
#   segments   (optional) a module whose settings come in segments, each its
#              own sub-section: 'name' the list they are stated under,
#              'section' the sub-sections' IDs (numbered), 'header' the
#              segment table's row of each, 'tables' each segment's own
#              tables as above, and 'named' the tables whose rows also
#              state their table's name
#
# Adding a module is adding its driver's table here.
MODULES = {
    'AgilentPumpDriver': {
        'settings': dict(_TIMES, **{
            'Flow': 'flow_rate',
            'LowPressureLimit': 'low_pressure_limit',
            'HighPressureLimit': 'high_pressure_limit',
            'MaximumFlowRamp': 'max_flow_ramp_up',
            'FlowRampDown': 'max_flow_ramp_down',
        }),
        'tables': {
            # A binary pump has two bottles per channel (Channel1 and
            # Channel2, behind its solvent selection valve), each with its
            # own solvent type and name; a row states the bottle the method
            # selects (_selected_bottles). The solvent type is spelled
            # ExtendedSolventType_Parameter by OpenLab and newer ChemStation
            # pumps, SolventType_SolventName by older ChemStation ones.
            'solvents': {
                'SolventComposition_Channel': 'channel',
                'SolventComposition_Channel1ExtendedSolventType_Parameter':
                    'solvent_1',
                'SolventComposition_Channel1SolventType_SolventName':
                    'solvent_1',
                'SolventComposition_Channel1UserName': 'name_1',
                'SolventComposition_Channel2ExtendedSolventType_Parameter':
                    'solvent_2',
                'SolventComposition_Channel2SolventType_SolventName':
                    'solvent_2',
                'SolventComposition_Channel2UserName': 'name_2',
                'SolventComposition_SelectedSolventChannel': 'bottle',
                'SolventComposition_Used': 'used',
                'SolventComposition_Percentage': 'percent',
            },
            'timetable': {
                'Time': 'time',
                'PercentA': 'percent_a',
                'PercentB': 'percent_b',
                'PercentC': 'percent_c',
                'PercentD': 'percent_d',
                'Flow_DisplayValue': 'flow_rate',
                'HighPressureLimit_DisplayValue': 'high_pressure_limit',
            },
        },
        'run': {'flow_rate': 'flow_rate', 'run_time': 'stop_time'},
        'finish': lambda settings: _selected_bottles(settings),
    },
    'Agilent1200erDadDriver': {
        'settings': dict(_TIMES, **{
            'Peakwidth': 'peak_width',
            'Slitwidth': 'slit_width',
            'SpectraAcquisition_SpectraRangeFrom': 'spectrum_from',
            'SpectraAcquisition_SpectraRangeTo': 'spectrum_to',
            'SpectraAcquisition_SpectraStep': 'spectrum_step',
            'SpectraAcquisition_SpectraAcqMode': 'spectrum_store',
        }),
        'tables': {
            'signals': {
                'Signals_Signal_ID': 'signal',
                'Signals_Signal_UseSignal': 'acquire',
                'Signals_Signal_Wavelength': 'wavelength',
                'Signals_Signal_Bandwidth': 'bandwidth',
                'Signals_Signal_UseReference': 'use_reference',
                'Signals_Signal_RefWavelength': 'reference_wavelength',
                'Signals_Signal_RefBandwidth': 'reference_bandwidth',
            },
        },
        'run': {},
    },
    'AgilentColumnCompDriver': {
        'settings': dict(_TIMES, **{
            'LeftTemperatureControl_TemperatureControlMode':
                'left_temperature_mode',
            'LeftTemperatureControl_Temperature': 'left_temperature',
            'RightTemperatureControl_TemperatureControlMode':
                'right_temperature_mode',
            'RightTemperatureControl_Temperature': 'right_temperature',
        }),
        'tables': {},
        # As for a .D: the left temperature, where it is controlled.
        'run': {'column_temperature': 'left_temperature'},
    },
    # A single quad (LC/MSD iQ). Each time segment is stated with its own
    # rows (see 'segments' below), as the report keeps them.
    'LCSQ': {
        'settings': {
            'IonSource': 'ion_source',
            'TuneFile': 'tune_file',
            'Acquire_Mode': 'acquire_mode',
            'StopMode': 'stop_mode',
            'TimeFilterEnabled': 'time_filter',
            'TimeFilterPeakWidth': 'time_filter_width',
            'Estimated_Points_Per_Second': 'points_per_second',
            'SIM_Percent': 'sim_percent',
            'PostRun_Diverter_Position': 'post_run_diverter_position',
        },
        'tables': {
            'timetable': {
                'TimeTable_Type': 'type',
                'StartTime': 'time',
                'TimeTable_Value': 'value',
            },
        },
        'segments': {
            'name': 'time_segments',
            # The section of segment n is TimeSegment<n>; the row of segment
            # n in the Time Segment table, the n-th row holding ScanType.
            'section': re.compile(r'^TimeSegment(\d+)$'),
            'header': {
                'ScanType': 'scan_type',
                'StartTime': 'time',
            },
            'tables': {
                'scan_parameters': {
                    'StartMass': 'mz_low',
                    'EndMass': 'mz_high',
                    'ScanTime': 'scan_time',
                    'Fragmentor': 'fragmentor',
                    'Polarity': 'polarity',
                    'IonMode': 'ionization_mode',
                    'DataStorage': 'data_storage',
                    'DetectorGainFactor': 'gain_factor',
                    'Threshold': 'threshold',
                },
                'monitored_ions': {
                    'Mass': 'mz',
                    'CompoundName': 'compound',
                    'Dwell': 'dwell',
                    'Fragmentor': 'fragmentor',
                    'Polarity': 'polarity',
                    'IonMode': 'ionization_mode',
                    'DetectorGainFactor': 'gain_factor',
                },
                # A fragmentor ramp: a scan row whose fragmentor is
                # "Ramp(1)" takes the rows of the table of that name.
                'fragmentor_ramps': {
                    'FragmentorRampMass': 'mz',
                    'FragmentorRampVoltage': 'voltage',
                },
                'source': {
                    'ParameterId': 'parameter',
                    'PositiveValue': 'positive',
                    'NegativeValue': 'negative',
                },
            },
            # Each row of these also states the name of its table.
            'named': {'fragmentor_ramps': 'ramp'},
        },
        'run': {},
    },
    'AgilentSamplerDriver': {
        'settings': dict(_TIMES, **{
            'Injection_InjectionVolume': 'injection_volume',
            'SamplingSpeed_DrawSpeed': 'draw_speed',
            'SamplingSpeed_EjectSpeed': 'eject_speed',
            'SamplingSpeed_WaitTimeAfterDrawing': 'wait_after_drawing',
            'Injection_NeedleWashMode': 'needle_wash_mode',
        }),
        'tables': {},
        'run': {'injection_volume': 'injection_volume'},
    },
}

# The report's Method Information rows, stated under acq_method_info.
_METHOD_INFO = {
    'ID_Method_Version': 'version',
    'ID_Method_Created': 'created',
    'ID_Method_CreatedBy': 'created_by',
    'ID_Method_Modified': 'modified',
    'ID_Method_ModifiedBy': 'modified_by',
    'ID_Method_ApprovalState': 'status',
    'ID_Method_Description': 'description',
}

_REPORT = 'Agilent/ReportableInformation'
_PROPERTIES = 'MethodProperties/MethodProperties'
_DRIVER_DIR = 'DeviceMethodSettings/'

# A driver part's name, once unquoted: "AgilentPumpDriver#1".
_DRIVER_RE = re.compile(r'^(?P<driver>[^#]+)#(?P<instance>\d+)$')

# What the report writes for a value a timetable row leaves unchanged.
_UNCHANGED = '---'


def find(path):
    """
    The acquisition method in a folder: the .amx named after the folder, else
    its only .amx; None when it holds none, or several and none named after
    it.

    Args:
        path (str): A run's folder (a .sirslt, or a .D).

    Returns:
        str or None: The .amx's path.

    """
    try:
        names = sorted(name for name in os.listdir(path)
                       if name.lower().endswith('.amx')
                       and os.path.isfile(os.path.join(path, name)))
    except OSError:
        return None
    stem = os.path.splitext(os.path.basename(os.path.normpath(path)))[0]
    named = [name for name in names if os.path.splitext(name)[0] == stem]
    chosen = named or names
    return os.path.join(path, chosen[0]) if len(chosen) == 1 else None


def read(path):
    """
    Reads an OpenLab CDS acquisition method (.amx).

    Args:
        path (str): Path of the .amx file.

    Returns:
        dict: What the method states, in the keys a .D's acq.macaml is
        stated in, any of:

        - ``acq_method``: the method's file name, from the path it was last
          saved as (the directory is not stated);
        - ``acq_method_info``: its ``version``, ``created``, ``created_by``,
          ``modified``, ``modified_by``, ``status`` and ``description``;
        - ``technique``: ``'LC'`` or ``'GC'``;
        - ``modules``: ``{"name", "model"}`` per module, in the method's
          order;
        - ``injection_volume``, ``flow_rate``, ``column_temperature``,
          ``run_time``: as :func:`rainbow.agilent.method.parse_injection_metadata`
          states them for a .D;
        - ``module_settings``: per module, in the method's order,
          ``{"name", "model", "driver", "settings"}``, ``settings`` holding
          the fields its driver's table in :data:`MODULES` reads.

        A quantity is ``{"value": float, "unit": str}`` in the unit the report
        states; a Yes/No setting is a bool; any other value is stated as its
        text (``slit_width`` ``'4 nm'``, a timetable's first ``time``
        ``'Start. Cond.'``).

    Raises:
        zipfile.BadZipFile: ``path`` is not a zip package.

    """
    with zipfile.ZipFile(path) as package:
        names = set(package.namelist())
        report = _xml(package, _REPORT, names)
        properties = _xml(package, _PROPERTIES, names)
        drivers = _drivers(package, names)
    out = {}
    if report is not None:
        sections = acaml.sections(report)
        out.update(_method_info(sections))
    technique = _technique(properties)
    if technique:
        out['technique'] = technique
    if report is not None:
        modules = _modules(sections, drivers)
        if modules:
            out['modules'] = [{'name': module['name'],
                               'model': module['model']}
                              for module in modules]
            for module in modules:
                table = MODULES.get(module.get('driver'), {})
                for key, field in table.get('run', {}).items():
                    value = module.get('settings', {}).get(field)
                    if isinstance(value, dict):
                        out.setdefault(key, value)
            out['module_settings'] = modules
    return out


def read_run(path):
    """
    What the acquisition method in a run's folder states (:func:`find`,
    :func:`read`): {} when the folder holds none, or one that cannot be read.
    """
    found = find(path)
    if found is None:
        return {}
    try:
        return read(found)
    except (zipfile.BadZipFile, ET.ParseError, ValueError, LookupError,
            OSError, KeyError):
        # A method that cannot be read contributes nothing, as any other
        # sidecar of a run does.
        return {}


def _xml(package, name, names):
    """A part of the package, parsed, or None when it is absent."""
    if name not in names:
        return None
    return ET.fromstring(package.read(name))


def _drivers(package, names):
    """
    The driver parts: {(module type, instance): driver name}, from the part
    names (DeviceMethodSettings/AgilentPumpDriver%25231 is
    "AgilentPumpDriver#1", its name percent-encoded twice) and the module
    type each part records (:func:`_model`).
    """
    found = {}
    for name in sorted(names):
        if not name.startswith(_DRIVER_DIR) or name.endswith('.chk'):
            continue
        part = posixpath.basename(name)
        for _ in range(2):
            part = urllib.parse.unquote(part)
        match = _DRIVER_RE.match(part)
        if not match:
            continue
        model = _model(ET.fromstring(package.read(name)))
        if model:
            found[(model, match.group('instance'))] = match.group('driver')
    return found


def _model(root):
    """The module type a driver part records: its root's ModuleType
    (G7117A), else a single quad's <msModel> (LC/MSD iQ), as the report's
    ModuleType states each."""
    model = (root.get('ModuleType') or '').strip()
    if not model:
        found = root.find('msModel')
        model = (found.text or '').strip() if found is not None else ''
    return model


def _technique(properties):
    """MethodProperties' <InstrumentTechnique>, where it is LC or GC."""
    if properties is None:
        return None
    for element in properties.iter():
        if element.tag.rsplit('}', 1)[-1] == 'InstrumentTechnique':
            text = (element.text or '').strip().upper()
            return text if text in ('LC', 'GC') else None
    return None


def _method_info(sections):
    """acq_method and acq_method_info, from the Method Information rows."""
    out, info = {}, {}
    for section in sections:
        if section.get('id') != 'Method_Information':
            continue
        for parameter in section['parameters']:
            value = (parameter.get('value') or '').strip()
            if not value:
                continue
            if parameter.get('id') == 'ID_Method_Original':
                out['acq_method'] = value.replace('\\', '/').rsplit('/', 1)[-1]
            elif parameter.get('id') in _METHOD_INFO:
                info[_METHOD_INFO[parameter['id']]] = value
    if info:
        out['acq_method_info'] = info
    return out


def _modules(sections, drivers):
    """
    One entry per module section of the report (a section stating its
    ModuleType), in its order, with what its driver's table reads.
    """
    modules = []
    for section in sections:
        own = {parameter.get('id'): (parameter.get('value') or '').strip()
               for parameter in section['parameters']}
        model = own.get('ModuleType')
        if not model:
            continue
        name = own.get('ModuleDisplayName') or None
        module = {'name': name,
                  'model': model,
                  'driver': _driver_of(drivers, model, own.get('Order'), name)}
        module = {key: value for key, value in module.items() if value}
        table = MODULES.get(module.get('driver'))
        if table:
            settings = read_settings(section, table)
            if settings:
                module['settings'] = settings
        modules.append(module)
    return modules


def _driver_of(drivers, model, order, name=None):
    """The driver of a module: by its type and order, else by its type alone
    where one driver part records that type. Where no driver part records
    its type (an integrated LC's modules, all stated as the system's type),
    by its name, where the method has a part of that driver."""
    if (model, order) in drivers:
        return drivers[(model, order)]
    of_type = [driver for (kind, _), driver in drivers.items()
               if kind == model]
    if of_type:
        return of_type[0] if len(of_type) == 1 else None
    driver = driver_named(name)
    return driver if driver in drivers.values() else None


# A module's driver as its name tells it, for where nothing else does: an
# integrated LC's modules in an .amx, and every module of a .D (which keeps
# no driver parts). Names as the report gives them: "Quat. Pump",
# "Binary Pump", "Grad. Pump", "DAD", "VWD", "Column Comp.", "Column Oven",
# "Sampler", "HiP Sampler".
_DRIVERS_BY_NAME = (
    (re.compile(r'\bpump\b', re.I), 'AgilentPumpDriver'),
    (re.compile(r'^DAD\b', re.I), 'Agilent1200erDadDriver'),
    (re.compile(r'^VWD\b', re.I), 'AgilentVwdDriver'),
    (re.compile(r'\bcolumn\s*(comp|thermostat|oven)', re.I),
     'AgilentColumnCompDriver'),
    (re.compile(r'sampler\b', re.I), 'AgilentSamplerDriver'),
)


def driver_named(name):
    """
    The driver of an Agilent LC module, from its name as a method report
    gives it ("Quat. Pump" is ``AgilentPumpDriver``), or None.
    """
    return next((driver for pattern, driver in _DRIVERS_BY_NAME
                 if pattern.search(name or '')), None)


def read_settings(section, table):
    """
    What a module's section of a method report states, read by its driver's
    table in :data:`MODULES`: a dict of its settings, its tables' rows among
    them. `section` is a parsed ACAML section (an .amx report's, or a .D's
    ``acq.macaml``'s), `table` the driver's entry.
    """
    settings = {}
    for parameter in _parameters(section):
        field = table['settings'].get(parameter.get('id'))
        if field and field not in settings:
            value = _value(parameter)
            if value is not None:
                settings[field] = value
    for name, fields in table['tables'].items():
        rows = _rows(section, fields)
        if rows:
            settings[name] = rows
    segments = table.get('segments')
    if segments:
        found = _segments(section, segments)
        if found:
            settings[segments['name']] = found
    if table.get('finish'):
        table['finish'](settings)
    return settings


# A solvent row's selected bottle as the report writes it: "Ch. 2".
_BOTTLE_RE = re.compile(r'(?<!\d)([12])\s*$')
_SOLVENT_FIELDS = ('channel', 'bottle', 'solvent', 'name', 'used', 'percent')


def _selected_bottles(settings):
    """
    Each solvent row's ``solvent`` and ``name``: those of the bottle the
    method selects. Where the pump has two bottles per channel, the row also
    states which (``bottle``, 1 or 2); where it has two but the selection
    cannot be read ("---"), it states neither the bottle nor a solvent or
    name, rather than guess. The other bottle's are dropped: the pump does
    not draw on it. A pump with one bottle per channel states bottle 1's.
    """
    rows = []
    for row in settings.get('solvents', []):
        selected = row.pop('bottle', None)
        two = selected is not None or 'solvent_2' in row or 'name_2' in row
        match = _BOTTLE_RE.search(selected) \
            if isinstance(selected, str) else None
        bottle = int(match.group(1)) if match else (None if two else 1)
        out = dict(row)
        for field in ('solvent', 'name'):
            for n in (1, 2):
                value = out.pop('%s_%d' % (field, n), None)
                if n == bottle and value is not None:
                    out[field] = value
        if two and bottle is not None:
            out['bottle'] = bottle
        rows.append({key: out[key] for key in _SOLVENT_FIELDS if key in out})
    if rows:
        settings['solvents'] = rows


def _rows(section, fields, label=None):
    """The rows of a section's tables (its sub-sections' too) holding the
    first of `fields`' IDs, each read by `fields`; `label`: the field each
    row also states its table's name under."""
    key = next(iter(fields))
    rows = []
    for found in _tables(section):
        for row in found['rows']:
            if not any(p.get('id') == key for p in row):
                continue
            entry = {}
            for parameter in row:
                field = fields.get(parameter.get('id'))
                value = _value(parameter) if field else None
                if value is not None:
                    entry[field] = value
            if label and found.get('name'):
                entry[label] = found['name']
            rows.append(entry)
    return rows


def _segments(section, spec):
    """A module's segments, in their numbers' order: each the segment
    table's row of it and its own sub-section's rows."""
    numbered = []
    for sub in _sections(section):
        match = spec['section'].match(sub.get('id') or '')
        if match:
            numbered.append((int(match.group(1)), sub))
    headers = _rows(section, spec['header'])
    segments = []
    for n, sub in sorted(numbered, key=lambda item: item[0]):
        segment = dict(headers[n - 1]) if 0 < n <= len(headers) else {}
        for name, fields in spec['tables'].items():
            rows = _rows(sub, fields, spec.get('named', {}).get(name))
            if rows:
                segment[name] = rows
        segments.append(segment)
    return segments


def _sections(section):
    """A section's sub-sections, at every depth."""
    for sub in section['sections']:
        yield sub
        for deeper in _sections(sub):
            yield deeper


def _parameters(section):
    """A section's parameters outside its tables, its sub-sections' too."""
    for parameter in section['parameters']:
        yield parameter
    for sub in section['sections']:
        for parameter in _parameters(sub):
            yield parameter


def _tables(section):
    """A section's tables, its sub-sections' too."""
    for table in section['tables']:
        yield table
    for sub in section['sections']:
        for table in _tables(sub):
            yield table


def _value(parameter):
    """
    A report value as stated: a number with its unit as a quantity, Yes/No
    as a bool, anything else as its text; None when empty or ``---``.
    """
    text = (parameter.get('value') or '').strip()
    if not text or text == _UNCHANGED:
        return None
    unit = (parameter.get('unit') or '').strip()
    if text in ('Yes', 'No'):
        return text == 'Yes'
    try:
        number = float(text)
    except ValueError:
        return text
    if unit:
        return {'value': number, 'unit': unit}
    return int(number) if number.is_integer() and '.' not in text else number
