"""
Functions to load data from i06-1 and i10-1 beamline XAS measurements
"""

import numpy as np
import h5py
import datetime
from itertools import chain
from pathlib import Path
from hdfmap import NexusMap, load_hdf

from mmg_toolbox.utils.file_functions import get_scan_number
from mmg_toolbox.utils.file_reader import read_dat_file
from mmg_toolbox.utils.polarisation import (get_polarisation, get_polarisation_angle,
                                            check_polarisation, opposite_polarisations,
                                            get_i16_polarisation_from_phaseplate_cmd)
from mmg_toolbox.nexus.nexus_functions import nx_find, nx_find_all, nx_find_data
from mmg_toolbox.nexus.nexus_names import NX_EDGE
from mmg_toolbox.beamline_metadata.hdfmap_generic import HdfMapXASMetadata as Md
from mmg_toolbox.beamline_metadata.hdfmap_generic import ROI_SUFFIXES

from .absorption_edges import MultiEdge
from .spectra import Spectra
from .spectra_container import SpectraContainer, SpectraContainerSubtraction
from .metadata import XasMetadata


def is_nxxas(filename: str) -> bool:
    """Return True if the NeXus file contains an entry or sub-entry with application definition NXxas"""
    return bool(nx_find_data(load_hdf(filename), 'NXentry', 'definition') == 'NXxas')


def is_i16vortex(filename: str) -> bool:
    """Return True if file is from i16 and uses the vortex detector"""
    return bool(nx_find(load_hdf(filename), 'NXinstrument', ['xmapMca', 'xsp3']))


def is_processed(filename: str) -> bool:
    """Return True if the NeXus file has been written by mmg_toolbox.xas"""
    return bool(nx_find_data(load_hdf(filename), 'NXentry', 'NXprocess', 'program') == 'mmg_toolbox.xas')


def is_subtraction(filename: str) -> bool:
    """Return True if the NeXus file contains Spectra Subtraction like XMCD or XMLD"""
    return bool(nx_find(load_hdf(filename), 'NXxas', 'sum_rules'))


def create_xas_scan(name, energy: np.ndarray, monitor: np.ndarray, raw_signals: dict[str, np.ndarray],
                    filename: str = '', beamline: str = '', scan_no: int = 0, start_date_iso: str = '',
                    end_date_iso: str = '', cmd: str = '', count_time: float = 1., default_mode: str = 'tey',
                    pol: str = 'pc', pol_angle: float = 0.0,
                    sample_name: str = '', temp: float = 300, mag_field: float = 0, pitch: float = 0,
                    element_edge: str | None = None) -> SpectraContainer:
    """
    Function to load data from i06-1 and i10-1 beamline XAS measurements
    """
    # Check spectra
    if default_mode not in raw_signals:
        raise KeyError(f"mode '{default_mode}' is not available in {list(raw_signals.keys())}")
    # Find absorption edge
    if element_edge is None:
        edges = MultiEdge.from_spectra(energy, raw_signals[default_mode])
    else:
        edges = MultiEdge.from_symbol(element_edge)
    element = edges.element.symbol
    edge = edges.symbol

    for detector, array in raw_signals.items():
        if len(array) != len(energy):
            print(f"Removing signal '{detector}' as the length is wrong")
        if np.max(array) < 0.1:
            print(f"Removing signal '{detector}' as the values are 0")
    raw_signals = {
        detector: array for detector, array in raw_signals.items()
        if len(array) == len(energy)
    }

    if len(raw_signals) == 0:
        raise ValueError("No raw_signals found")
    if np.max(monitor) < 0.001:
        print(f"Monitor values are too low, setting monitor values to 1")
        monitor = np.ones_like(monitor)

    # perform Analysis steps
    spectra = {
        name: Spectra(energy, signal / monitor, label=str(scan_no), mode=name, process_label='raw',
                      process=f"{name} / monitor")
        for name, signal in raw_signals.items()
    }
    metadata = XasMetadata(
        filename=filename,
        beamline=beamline,
        scan_no=scan_no,
        start_date_iso=start_date_iso,
        end_date_iso=end_date_iso,
        cmd=cmd,
        count_time=count_time,
        default_mode=default_mode,
        pol=pol,
        pol_angle=pol_angle,
        sample_name=sample_name,
        temp=temp,
        mag_field=mag_field,
        pitch=pitch,
        element=element,
        edge=edge,
        energy=energy,
        raw_signals=raw_signals,
        monitor=monitor
    )
    return SpectraContainer(name, spectra, metadata=metadata)


def load_from_dat(filename: str, sample_name='', element_edge=None, mode: str | list[str] = 'all') -> SpectraContainer:
    """
    Load XAS Spectra from ASCII .dat file (SRS format)

    Parameters
    :param filename: path to file
    :param sample_name: sample name, e.g. 'sample1' or None to load from NeXus file
    :param element_edge: element edge, e.g. 'FeL3' or None to determine from energy range
    :param mode: detector values to load, 'all', 'default' or e.g. 'tey', 'tfy' as specified in file
    :return: SpectraContainer
    """
    # read file
    scan = read_dat_file(filename)

    # read Scan data
    scannables = scan.keys()
    energy = next(iter(scan.values()))  # fastEnergy or something else
    if 'C1' in scannables:
        signals = {
            'tey': scan['C1'],
            'tfy': scan['C3'],
        }
        monitor = scan['C2']
    elif 'msc19' in scannables:
        signals = {
            'tey': scan['msc19'],
            'tfy': scan['msc18'],
        }
        monitor = scan['msc19']
    else:
        raise ValueError(f"file {filename} does not contain a known signal scannable")

    if isinstance(mode, str):
        if mode == 'default':
            mode = 'tey'
        if mode in signals:
            signals = {mode: signals[mode]}
        else:
            mode = 'tey'
    else:
        signals = {_mode: signals[_mode] for _mode in mode}
        mode = mode[0]

    # read Metadata
    metadata = scan.metadata
    beamline = metadata.get('SRSPRJ', '?').lower()
    pol_from_id = 'pc' if metadata.get('iddtrp', 1) > 0 else 'nc'
    pol = check_polarisation(metadata.get('polarisation', pol_from_id))
    temp = metadata.get('Tsample_mag', 300)
    mag_field = metadata.get('magz', 0)
    cmd = metadata.get('command', '')
    date_str = metadata.get('date', '')
    date = datetime.datetime.strptime(date_str, '%a %b %d %H:%M:%S %Y')
    date_iso = date.isoformat()
    scan_no = metadata.get('SRSRUN', get_scan_number(filename))

    return create_xas_scan(
        name=str(scan_no),
        energy=energy,
        raw_signals=signals,
        monitor=monitor,
        filename=filename,
        beamline=beamline,
        scan_no=scan_no,
        start_date_iso=date_iso,
        end_date_iso=date_iso,
        cmd=cmd,
        count_time=1.,  # TODO: add dat count time
        default_mode=mode,
        pol=pol,
        sample_name=sample_name,
        temp=temp,
        mag_field=mag_field,
        element_edge=element_edge
    )


def requested_modes(hdf: h5py.File, mode: str | list[str] = 'all') -> list[str]:
    """Return modes requested"""
    if isinstance(mode, str):
        mode = [mode]
    # Get default mode
    if mode[0].lower() == 'default':
        default_mode = str(nx_find_data(hdf, 'NXxas', 'NXdata', 'mode'))
        if default_mode is None:
            raise ValueError(f"NXxas:NXdata:mode not found in {hdf.file.filename}")
        mode[0] = default_mode
    return [_mode.lower() for _mode in mode]


def get_absorption_edge(hdf: h5py.File) -> tuple[str, str]:
    """Return absorption element and edge"""
    element = str(
          nx_find_data(hdf, 'NXelement', 'name', default=None) or
          nx_find_data(hdf, 'NXxas', 'element', default='None')
    )
    edge = str(
        nx_find_data(hdf, 'NXedge', 'name', default=None) or
        nx_find_data(hdf, NX_EDGE, 'name', default=None) or
        nx_find_data(hdf, 'NXxas', 'edge', default='None')
    )
    return element, edge


def _load_from_nxxas(hdf: h5py.File | h5py.Group, sample_name=None, element_edge=None,
                     mode: str | list[str] = 'all') -> SpectraContainer:
    """Load XAS Spectra from HDF object"""
    # Get modes
    mode = requested_modes(hdf, mode)

    # read Scan data - NXxas application definition
    energy = nx_find_data(hdf, 'NXxas', 'NXdata', ['axes', 'energy'])
    if energy is None:
        raise ValueError(f"NXxas:NXdata:energy not found in {hdf.file.filename}")
    monitor = nx_find_data(hdf, 'NXxas', 'NXmonitor', ['signal', 'data'])
    if monitor is None:
        raise ValueError(f"NXxas:NXmonitor not found in {hdf.file.filename}")
    signals = {
        str(nx_find_data(grp, 'mode')).lower(): data
        for grp in nx_find_all(hdf, 'NXxas', 'NXdata')
        if (data := nx_find_data(grp, 'signal')) is not None and
           (mode[0] == 'all' or str(nx_find_data(grp, 'mode')).lower() in mode)
    }
    default_mode = str(nx_find_data(hdf, 'NXxas', 'NXdata', 'mode')).lower()

    # read Metadata
    sample_name = sample_name or nx_find_data(hdf, 'NXsample', 'name', default='')
    beamline = nx_find_data(hdf, 'NXinstrument', 'name', default='?')
    temp = nx_find_data(hdf, 'NXsample', 'temperature', default=300)
    mag_field = nx_find_data(hdf, 'NXsample', 'magnetic_field', default=0)
    monitor_preset = nx_find_data(hdf, 'NXmonitor', 'preset', default=1.)
    element, edge = get_absorption_edge(hdf)
    # DLS specific metadata
    cmd = nx_find_data(hdf, 'scan_command', default='')
    start_date_iso = nx_find_data(hdf, 'start_time', default='')
    end_date_iso = nx_find_data(hdf, 'end_time', default=start_date_iso)
    scan_no = nx_find_data(hdf, 'entry_identifier', default=get_scan_number(hdf.file.filename))
    count_time = nx_find_data(hdf, 'count_time', default=monitor_preset)
    pol = get_polarisation(hdf)
    pol_angle = get_polarisation_angle(hdf)

    # Processed files
    if nx_find_data(hdf, 'NXentry', 'NXprocess', 'program') == 'mmg_toolbox.xas':
        # raw_energy = nx_find_data(hdf, 'NXxas', 'raw', 'energy')
        # raw_signals = {
        #     str(nx_find_data(grp, 'mode')).lower(): nx_find_data(grp, 'signal')
        #     for grp in nx_find_all(nx_find(hdf, 'NXxas', 'raw'), 'NXdata')
        #     if mode[0] == 'all' or str(nx_find_data(grp, 'mode')).lower() in mode
        # }
        # raw_spectra = {
        #     name: Spectra(raw_energy, signal, label=str(scan_no), mode=name, process_label='raw')
        #     for name, signal in raw_signals.items()
        # }
        spectra = {
            name: Spectra(energy, signal, label=str(scan_no), mode=name,
                          process_label='processed', process=name)
            for name, signal in signals.items()
        }
        name = nx_find(hdf, 'NXxas', 'NXdata').name.split('/')[-1]
        metadata = XasMetadata(
            filename=hdf.file.filename,
            beamline=beamline,
            scan_no=scan_no,
            start_date_iso=start_date_iso,
            end_date_iso=end_date_iso,
            cmd=cmd,
            count_time=count_time,
            default_mode=default_mode,
            pol=pol,
            pol_angle=pol_angle,
            sample_name=sample_name,
            temp=temp,
            mag_field=mag_field,
            pitch=nx_find_data(hdf, 'NXsample', 'rotation_angle', default=0),
            element=element,
            edge=edge,
            energy=energy,
            raw_signals={},#raw_spectra,
            monitor=monitor
        )
        # Add raw files for each polarisation
        group = nx_find(hdf, 'sum_rules')
        if group:

            for name in ['raw_files1', 'raw_files2']:
                params = group[name]
                files = {
                    scan_no: str(nx_find_data(params, scan_no))
                    for scan_no in params
                }
                setattr(metadata, name, files)
        return SpectraContainer(name, spectra, metadata=metadata)
    # Raw files
    return create_xas_scan(
        name=str(scan_no),
        energy=energy,
        raw_signals=signals,
        monitor=monitor,
        filename=hdf.file.filename,
        beamline=beamline,
        scan_no=int(scan_no),
        start_date_iso=str(start_date_iso),
        end_date_iso=str(end_date_iso),
        cmd=cmd,
        count_time=float(np.mean(count_time)),
        default_mode=default_mode,
        pol=pol,
        pol_angle=pol_angle,
        sample_name=sample_name,
        temp=float(temp),
        mag_field=float(mag_field),
        element_edge=element_edge
    )


def load_from_nxs(filename: str, sample_name=None, element_edge=None,
                  mode: str | list[str] = 'all') -> SpectraContainer | SpectraContainerSubtraction:
    """
    Load XAS Spectra from NeXus file with NXxas application Definition

    Parameters
    :param filename: path to file
    :param sample_name: sample name, e.g. 'sample1' or None to load from NeXus file
    :param element_edge: element edge, e.g. 'FeL3' or None to determine from energy range
    :param mode: detector values to load, 'all', 'default' or e.g. 'tey', 'tfy' as specified in file
    :return: SpectraContainer
    """
    with h5py.File(filename, 'r') as hdf:
        default = nx_find(hdf, 'NXxas')
        spectra = _load_from_nxxas(default, sample_name=sample_name, element_edge=element_edge, mode=mode)
        # Add non-default processed spectra as parents
        groups = nx_find_all(hdf, 'NXxas')
        if len(groups) > 1:
            parents = [
                _load_from_nxxas(group, mode=mode)
                for group in groups
                if group != default and group.name in hdf  # omit links
            ]
            spectra.parents = tuple(parents)
            if len(parents) == 2 and nx_find(hdf, 'NXxas', ['subtract_1', 'xmcd_1', 'xmld_1']):
                return SpectraContainerSubtraction(*parents)
    return spectra


def load_from_nxs_using_hdfmap(filename: str, sample_name: str | None = None,
                               element_edge: str | None = None, mode: str | list[str] = 'all',
                               hdfmap: NexusMap | None = None) -> SpectraContainer:
    """
    Load XAS Spectra from NeXus file with arbitrary application definition

    Parameters
    :param filename: path to file
    :param sample_name: sample name, e.g. 'sample1' or None to load from NeXus file
    :param element_edge: element edge, e.g. 'FeL3' or None to determine from energy range
    :param mode: detector values to load, 'all', 'default' or e.g. 'tey', 'tfy' as specified in file
    :param hdfmap: NexusMap from hdfmap, namespace of datasets in NeXus file
    :return: SpectraContainer
    """
    if isinstance(mode, str):
        mode = [mode]

    with load_hdf(filename) as hdf:
        # HdfMap creates data-path namespace
        if hdfmap is None:
            m = NexusMap()
            m.populate(hdf)
        else:
            m = hdfmap

        # scan data
        scan_no = m.eval(hdf, 'entry_identifier', default=get_scan_number(filename))
        energy = m.eval(hdf, Md.energy)
        monitor = m.eval(hdf, Md.monitor)
        default_mode = 'tey' if mode[0].lower() in ['default', 'all'] else mode[0]
        mode_spec = {'tey': Md.tey, 'tfy': Md.tfy}
        if mode[0].lower() == 'all':
            use_modes = mode_spec.keys()
        else:
            use_modes = [default_mode if _mode.lower() == 'default' else _mode for _mode in mode]

        signals = {
            _mode: m.get_data(hdf, 'd90') if _mode == 'd90' else m.eval(hdf, mode_spec[_mode])
            for _mode in use_modes
        }
        if 'd90' in signals and signals['d90'] is None:
            raise KeyError(f"Detector 'd90' not found in {filename}")

        # metadata
        beamline = m.eval(hdf, 'f"{beamline}_{end_station}" if end_station else instrument_name')
        start_date_iso = m.eval(hdf, 'str(start_time)')
        end_date_iso = m.eval(hdf, 'str(end_time)')
        cmd = m.eval(hdf, Md.cmd)
        pol = get_polarisation(hdf)
        pol_angle = get_polarisation_angle(hdf)
        count_time = m.eval(hdf, Md.count_time)
        if sample_name is None:
            sample_name = m.eval(hdf, 'sample_name', '')
        temp = m.eval(hdf, Md.temp)
        mag_field = m.eval(hdf, Md.field_z)
        pitch = m.eval(hdf, Md.rot)
    return create_xas_scan(
        name=str(scan_no),
        energy=energy,
        raw_signals=signals,
        monitor=monitor,
        filename=filename,
        beamline=beamline,
        scan_no=scan_no,
        start_date_iso=start_date_iso,
        end_date_iso=end_date_iso,
        cmd=cmd,
        count_time=float(np.mean(count_time)),
        default_mode=default_mode,
        pol=pol,
        pol_angle=float(pol_angle),
        sample_name=sample_name,
        temp=float(temp),
        mag_field=float(np.mean(mag_field)),
        pitch=float(pitch),
        element_edge=element_edge
    )


def load_xmcd_from_processed_nxs(filename: str, mode: str | list[str] = 'all') -> SpectraContainerSubtraction:
    """
    Load XMCD/XMLD Spectra from NeXus file saved by SpectraContainerSubtraction
    """
    spectra: SpectraContainerSubtraction = load_from_nxs(filename, mode=mode)
    # # Add raw files for each polarisation
    # with load_hdf(filename) as hdf:
    #     group = nx_find(hdf, 'sum_rules')
    #     if group:
    #         files1 = {scan_no: filename for scan_no, filename in group['raw_files1'].items()}
    #         files2 = {scan_no: filename for scan_no, filename in group['raw_files2'].items()}
    #         spectra.metadata.raw_files1 = files1
    #         spectra.metadata.raw_files2 = files2
    return spectra


def load_from_i16_vortex(filename: str, sample_name: str | None = None,
                         element_edge: str | None = None, mode: str | list[str] = 'all',
                         hdfmap: NexusMap | None = None) -> SpectraContainer:
    """
    Load XAS Spectra from NeXus file from I16 with a VorteX energy dispersion detector

    If the scan is in energy, the incident energy will be used. Otherwise, the detector spectrum will be returned.

    :param filename: path to file
    :param sample_name: sample name, e.g. 'sample1' or None to load from NeXus file
    :param element_edge: element edge, e.g. 'FeL3' or None to determine from energy range
    :param mode: detector values to load, 'all', 'default' or e.g. 'tey', 'tfy' as specified in file
    :param hdfmap: NexusMap from hdfmap, namespace of datasets in NeXus file
    :return: SpectraContainer
    """
    if isinstance(mode, str):
        mode = [mode]

    with load_hdf(filename) as hdf:
        if hdfmap is None:
            m = NexusMap()
            m.populate(hdf)
        else:
            m = hdfmap

        # scan data
        scan_no = m.eval(hdf, 'entry_identifier', default=get_scan_number(filename))
        monitor = m.eval(hdf, '(ic1monitor / ic1monitor[0]) / (rc / 300.)')
        axes, signal = m.nexus_default_names()
        if 'energy2' in axes:
            # incident energy scan
            energy = m.eval(hdf, 'measurement_energy2') * 1000  # keV -> eV
            mode_spec = {
                'tfy': m.eval(hdf, 'signal'),
            }
            if 'Window_1' in signal:  # Vortex energy scan with energy window
                mode_spec['pfy'] = m.eval(hdf, 'Window_1')
            # Find ROIs
            alternate_name_rois = {
                next((name.removesuffix(sfx) for sfx in ROI_SUFFIXES if name.endswith(sfx)), name)
                for name, expression in m.alternate_names.items()
                if expression.startswith('d_xsp3')
            }
            for roi in alternate_name_rois:
                mode_spec[roi] = m.eval(hdf, roi + '_total')
            # Add other input options
            for _mode in mode:
                if _mode in m.scannables or _mode in m.alternate_names:
                    _signal = m.eval(hdf, _mode)
                    if np.size(_signal) == np.size(energy):
                        mode_spec[_mode] = _signal
        elif  'xsp3' in m or 'xmapMca' in m:
            # vortex spectrum
            volume = m.get_image(hdf, ())
            spectrum = volume.sum(axis=tuple(range(volume.ndim-1)))
            monitor = np.mean(monitor) * np.ones_like(spectrum)
            energy = 10 * np.arange(len(spectrum))  # 10eV per channel
            mode_spec = {
                'xes': spectrum
            }
        else:
            raise Exception(f"No energy spectra found in scan {filename}")

        default_mode = next(iter(mode_spec)) if mode[0].lower() in ['default', 'all'] else mode[0]

        if mode[0].lower() == 'all':
            use_modes = mode_spec.keys()
        else:
            use_modes = [default_mode if _mode.lower() == 'default' else _mode for _mode in mode]

        signals = {_mode: mode_spec[_mode] for _mode in use_modes}

        # metadata
        beamline = m.eval(hdf, 'beamline')
        start_date_iso = m.eval(hdf, 'str(start_time)')
        end_date_iso = m.eval(hdf, 'str(end_time)')
        cmd = m.eval(hdf, Md.cmd)
        pol = get_polarisation(hdf)
        pol_angle = get_polarisation_angle(hdf)
        # if pol == 'lh':
        #     pol = get_i16_polarisation_from_phaseplate_cmd(cmd)
        count_time = m.eval(hdf, Md.count_time)
        if sample_name is None:
            sample_name = m.eval(hdf, 'sample_name', '')
        temp = m.eval(hdf, Md.temp)
        mag_field = m.eval(hdf, Md.field_z)
        pitch = m.eval(hdf, '/entry/instrument/diffractometer_sample/alpha')
    return create_xas_scan(
        name=str(scan_no),
        energy=energy,
        raw_signals=signals,
        monitor=monitor,
        filename=filename,
        beamline=beamline,
        scan_no=scan_no,
        start_date_iso=start_date_iso,
        end_date_iso=end_date_iso,
        cmd=cmd,
        count_time=float(np.mean(count_time)),
        default_mode=default_mode,
        pol=pol,
        pol_angle=float(pol_angle),
        sample_name=sample_name,
        temp=float(temp),
        mag_field=float(np.mean(mag_field)),
        pitch=float(pitch),
        element_edge=element_edge
    )

def _load_exported_xas_csv(filename: str, sample_name: str | None, element_edge: str | None,
                          mode: str | list[str]) -> SpectraContainer:
    """Read the energy and detector columns from a SpectraContainer CSV export."""
    path = Path(filename)
    with path.open(encoding='utf-8-sig') as stream:
        header = ''
        first_row = None
        for line in stream:
            content = line.strip()
            if content.startswith('#'):
                header = content
            elif content:
                first_row = line
                break

        # The exporter writes its column names last, after the scan description.
        columns = [column.strip() for column in header.removeprefix('#').split(',')]
        if not header or columns[0] != 'energy' or len(columns) < 2:
            raise ValueError(f"{filename}: expected a CSV header with energy and detector columns")
        detectors = columns[1:]
        if not all(detectors) or len(set(detectors)) != len(detectors):
            raise ValueError(f"{filename}: detector names must be nonempty and unique")
        if first_row is None:
            raise ValueError(f"{filename}: no data rows")
        data = np.loadtxt(chain((first_row,), stream), delimiter=',', ndmin=2)
    if data.shape[1] != len(columns):
        raise ValueError(f"{filename}: data column count does not match the CSV header")
    energy = data[:, 0]
    if not np.isfinite(energy).all():
        raise ValueError(f"{filename}: energy values must be finite")

    if mode == 'all':
        requested = detectors
    elif mode == 'default':
        requested = detectors[:1]
    else:
        requested = [mode] if isinstance(mode, str) else mode
    if not requested or any(detector not in detectors for detector in requested):
        raise ValueError(f"{filename}: requested detectors {requested} are not available in {detectors}")

    signals = dict(zip(detectors, data[:, 1:].T, strict=True))
    signals = {detector: signals[detector] for detector in requested}
    spectra = {
        detector: Spectra(energy, signal, label=path.stem, mode=detector, process_label='CSV import')
        for detector, signal in signals.items()
    }
    metadata = XasMetadata(
        filename=filename, sample_name=sample_name or '', default_mode=requested[0],
        energy=energy, raw_signals=signals, monitor=np.ones_like(energy),
        count_time=np.nan, pol='', pol_angle=np.nan, temp=np.nan, mag_field=np.nan, pitch=np.nan,
    )
    edge = None
    if element_edge is not None:
        edge = MultiEdge.from_symbol(element_edge)
    elif energy.size > 1:
        try:
            edge = MultiEdge.from_spectra(energy, signals[requested[0]])
        except ValueError:
            # A valid export may not span any absorption edge.
            pass
    if edge is not None:
        metadata.element = edge.element.symbol
        metadata.edge = edge.symbol
    return SpectraContainer(path.stem, spectra, metadata=metadata)


def load_xas_scans(*filenames: str, sample_name: str | None = None, element_edge: str | None = None,
                   mode: str | list[str] = 'all', dls_loader: bool = False,
                   hdfmap: NexusMap | None = None) -> list[SpectraContainer]:
    """
    Load XAS Spectra from a list of scan files

    Parameters
    :param filenames: paths to SRS '*.dat', NeXus '*.nxs', or SpectraContainer CSV exports.
    :param sample_name: sample name, e.g. 'sample1' or None to load from NeXus file
    :param element_edge: element edge, e.g. 'FeL3' or None to determine from energy range
    :param mode: detector values to load, 'all', 'default' or e.g. 'tey', 'tfy' as specified in file
    :param dls_loader: bool, if True uses explicit loading of metadata from DLS MMG beamlines
    :param hdfmap: NexusMap from hdfmap, namespace of datasets in NeXus file
    :return: SpectraContainer

    CSV exports contain energy and detector values only. Measurement metadata
    remains unknown unless supplied. The first selected detector is used to
    infer the absorption edge when an explicit edge is omitted.
    """
    scans = [
        _load_exported_xas_csv(filename, sample_name, element_edge, mode)
        if filename.lower().endswith('.csv')
        else load_from_dat(filename, sample_name=sample_name, element_edge=element_edge, mode=mode)
        if filename.endswith('.dat')
        else load_from_i16_vortex(filename, sample_name=sample_name, element_edge=element_edge, mode=mode, hdfmap=hdfmap)
        if is_i16vortex(filename)
        else load_xmcd_from_processed_nxs(filename, mode=mode)
        if is_subtraction(filename)
        else load_from_nxs(filename, sample_name=sample_name, element_edge=element_edge, mode=mode)
        if not dls_loader and is_nxxas(filename)
        else load_from_nxs_using_hdfmap(filename, sample_name=sample_name, element_edge=element_edge, mode=mode, hdfmap=hdfmap)
        for filename in filenames
    ]
    return scans


def find_similar_measurements(*filenames: str, temp_tol: float = 1., field_tol: float = 0.1,
                              sample_name: str | None = None, element_edge: str | None = None,
                              mode: str | list[str] = 'all', dls_loader: bool = False) -> list[SpectraContainer]:
    """
    Find similar measurements based on energy, temperature and field.

    Each measurement is compared to the first one in the list, using energy, temperature and field tolerances.

    The polarisation is also checked to be similar (lh, lv or cl, cr).

    Scans with different or missing metadata are removed from the list.

    :param filenames: List of filenames to compare
    :param temp_tol: Tolerance for temperature comparison (default: 0.1 K)
    :param field_tol: Tolerance for field comparison (default: 0.1 T)
    :param sample_name: sample name, e.g. 'sample1' or None to load from NeXus file
    :param element_edge: element edge, e.g. 'FeL3' or None to determine from energy range
    :param mode: detector values to load, 'all', 'default' or e.g. 'tey', 'tfy' as specified in file
    :param dls_loader: bool, if True uses explicit loading of metadata from DLS MMG beamlines
    :return: List of similar measurements
    """
    from mmg_toolbox.nexus.nexus_reader import find_matching_scans
    ini_scan, = load_xas_scans(filenames[0], sample_name=sample_name, element_edge=element_edge,
                              mode=mode, dls_loader=dls_loader)
    if len(filenames) == 1:
        filenames = find_matching_scans(filenames[0])
    element = ini_scan.metadata.element
    edge = ini_scan.metadata.edge
    temperature = ini_scan.metadata.temp
    field_z = abs(ini_scan.metadata.mag_field)  # allow +/- field
    pol = ini_scan.metadata.pol
    similar_pols = opposite_polarisations(pol)

    similar = []
    for filename in filenames:
        try:
            scan, = load_xas_scans(filename, sample_name=sample_name, element_edge=element_edge,
                                   mode=mode, dls_loader=dls_loader)
        except ValueError as ve:
            print(f"Error loading {filename} as xas_scan: {ve}")
            continue
        m = scan.metadata
        if (
            m.element == element and
            m.edge == edge and
            abs(m.temp - temperature) < temp_tol and
            abs(abs(m.mag_field) - field_z) < field_tol and
            m.pol in similar_pols
        ):
            similar.append(scan)
        else:
            print(f"Measurement {repr(scan)} is not similar to {repr(ini_scan)}")
    return similar

