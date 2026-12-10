"""CSV imports through the XAS scan loader."""

import numpy as np
import pytest
from mmg_toolbox.xas import Spectra, SpectraContainer, load_xas_scans


def test_load_exported_xas_csv(tmp_path):
    energy = np.array([705.0, 710.0, 716.0])
    tey = np.array([0.2, 0.7, 0.48])
    tfy = np.array([0.4, 0.6, 0.5])
    original = SpectraContainer('iron scan', {
        'tey': Spectra(energy, tey, mode='tey'),
        'tfy': Spectra(energy, tfy, mode='tfy'),
    })
    path = tmp_path / 'scan.CSV'
    original.write_csv(path)

    scan, = load_xas_scans(str(path), sample_name='Iron', element_edge='FeL3')

    assert list(scan.spectra) == ['tey', 'tfy']
    assert scan.metadata.filename == str(path)
    assert scan.metadata.sample_name == 'Iron'
    assert scan.metadata.element == 'Fe'
    assert scan.metadata.edge == 'L3'
    assert scan.metadata.default_mode == 'tey'
    assert np.isnan(scan.metadata.temp)
    assert np.isnan(scan.metadata.mag_field)
    assert scan.metadata.pol == ''
    np.testing.assert_array_equal(scan.tey.energy, energy)
    np.testing.assert_array_equal(scan.tey.signal, tey)
    np.testing.assert_array_equal(scan.tfy.signal, tfy)

    selected, = load_xas_scans(str(path), mode=['tfy', 'tey'])
    assert list(selected.spectra) == ['tfy', 'tey']
    assert selected.metadata.default_mode == 'tfy'
    assert selected.metadata.element == 'Fe'
    assert selected.metadata.edge == 'L3'

    default, = load_xas_scans(str(path), mode='default')
    assert list(default.spectra) == ['tey']


def test_load_exported_csv_with_multiline_scan_name(tmp_path):
    path = tmp_path / 'multiline.csv'
    original = SpectraContainer('Iron scan\nroom temperature', {
        'tey': Spectra(np.array([705.0, 710.0]), np.array([0.2, 0.7]), mode='tey'),
    })
    original.write_csv(path)

    scan, = load_xas_scans(str(path))
    np.testing.assert_array_equal(scan.tey.energy, [705.0, 710.0])
    np.testing.assert_array_equal(scan.tey.signal, [0.2, 0.7])


def test_load_exported_csv_without_an_edge_in_range(tmp_path):
    path = tmp_path / 'no_edge.csv'
    path.write_text('# energy, tey\n1, 0.1\n2, 0.2\n', encoding='utf8')

    scan, = load_xas_scans(str(path))

    np.testing.assert_array_equal(scan.tey.signal, [0.1, 0.2])
    assert not scan.metadata.element
    assert not scan.metadata.edge


def test_load_one_channel_single_row_xas_csv(tmp_path):
    path = tmp_path / 'one.csv'
    path.write_text('# test scan\n# energy, tfy\n711, -0.4\n', encoding='utf8')

    scan, = load_xas_scans(str(path), element_edge='FeL3', mode='tfy')
    np.testing.assert_array_equal(scan.tfy.energy, [711.0])
    np.testing.assert_array_equal(scan.tfy.signal, [-0.4])
    assert scan.metadata.default_mode == 'tfy'


@pytest.mark.parametrize(('data', 'message'), [
    ('# test\n# eV, tey\n710, 1\n', 'energy'),
    ('# test\n# energy, tey, tey\n710, 1, 2\n', 'unique'),
    ('# test\n# energy, tey\n', 'no data'),
    ('# test\n# energy, tey, tfy\n710, 1\n', 'column'),
    ('# test\n# energy, tey\nnan, 1\n', 'finite'),
])
def test_load_invalid_xas_csv(tmp_path, data, message):
    path = tmp_path / 'bad.csv'
    path.write_text(data, encoding='utf8')

    with pytest.raises(ValueError, match=message):
        load_xas_scans(str(path))


def test_load_xas_csv_rejects_unavailable_channel(tmp_path):
    path = tmp_path / 'single.csv'
    path.write_text('# test\n# energy, tfy\n710, 1\n716, 2\n', encoding='utf8')

    with pytest.raises(ValueError, match="tey"):
        load_xas_scans(str(path), mode='tey')
