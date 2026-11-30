"""
Test nx_find
"""

import h5py

from . import only_dls_file_system
from .example_files import DIR
from mmg_toolbox.nexus.nexus_functions import nx_find, nx_find_all, nx_find_external_links


@only_dls_file_system
def test_nx_find():
    f = DIR + 'i06/i06-1-372210.nxs'

    with h5py.File(f) as hdf:

        dataset = nx_find(hdf, 'NXdata', 'signal')
        assert isinstance(dataset, h5py.Dataset)
        assert dataset.shape == (500, )

        dataset = nx_find(hdf, 'axes')
        assert isinstance(dataset, h5py.Dataset)
        assert dataset.shape == (500, )
        assert dataset.name == '/entry/fesData/fastEnergy'

        dataset = nx_find(hdf, ['beamline', 'NXinstrument'], 'NXdetector', ['signal', 'data'])
        assert isinstance(dataset, h5py.Dataset)
        assert dataset.shape == (500,)
        assert dataset.name == '/entry/xas_entry/instrument/absorbed_beam/data'

        datasets = nx_find_all(hdf, 'axes')
        assert isinstance(datasets, list)
        assert len(datasets) == 6

        datasets = nx_find_all(hdf, 'NXinstrument', 'NXslit', ['y_gap', 'x_gap'])
        assert isinstance(datasets, list)
        assert len(datasets) == 8

        dataset = nx_find(hdf, 'NXentry', 'instrument/s1/x_gap')
        assert isinstance(dataset, h5py.Dataset)
        assert dataset.name == '/entry/instrument/s1/x_gap'

    f = DIR + 'i16/processed/1090391_msmapper.nxs'

    with h5py.File(f) as hdf:
        # broken link
        dataset = nx_find(hdf, 'NXinstrument', 'NXdetector', 'data')
        assert dataset is None
        # re-assigned @signal, @axes
        dataset = nx_find(hdf, 'NXdata', 'signal')
        assert dataset.name == '/processed/reciprocal_space/volume'


@only_dls_file_system
def test_nx_find_external_links():
    f = DIR + 'i16/1116988.nxs'

    with h5py.File(f) as hdf:
        links = nx_find_external_links(hdf)
    assert len(links) == 2
    assert links['entry/instrument/pil3_100k/data'].filename == '1116988-pilatus3_100k.hdf'
