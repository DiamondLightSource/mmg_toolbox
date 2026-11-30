"""
mmg_toolbox tests
Test diffraction/msmapper functions
"""

import os
from pytest import approx
import numpy as np
import h5py
from mmg_toolbox.diffraction.msmapper import (create_bean, write_bean, msmapper_runner,
                                              create_corrected_i16_nexus, update_msmapper_nexus)
from . import only_dls_file_system
from .example_files import DIR

@only_dls_file_system
def test_msmapper_runner():

    f = DIR + 'i16/1116988.nxs'
    create_corrected_i16_nexus(f, 'corrected_i16_nexus.nxs')
    bean = create_bean(
        input_files=['corrected_i16_nexus.nxs'],
        output_file='test_msmapper.nxs',
        step=0.01,
        reduce_box=True
    )
    write_bean('msmapper_bean.json', bean)
    msmapper_runner('msmapper_bean.json')

    assert os.path.isfile('test_msmapper.nxs')
    # update_msmapper_nexus('test_msmapper.nxs')

    with h5py.File('test_msmapper.nxs', 'r') as hdf:
        assert isinstance(hdf.get('processed/reciprocal_space/h-axis'), h5py.Dataset)
        assert sum(hdf['processed/reciprocal_space/volume'].shape) > 1
        hkl_meas = (
            np.mean(hdf['/entry0/instrument/diffractometer_sample/h']),
            np.mean(hdf['/entry0/instrument/diffractometer_sample/k']),
            np.mean(hdf['/entry0/instrument/diffractometer_sample/l'])
        )
        hkl_vol = (
            np.mean(hdf['processed/reciprocal_space/h-axis'][()]),
            np.mean(hdf['processed/reciprocal_space/k-axis'][()]),
            np.mean(hdf['processed/reciprocal_space/l-axis'][()])
        )
        assert hkl_vol == approx(hkl_meas, abs=0.02)

    os.remove('test_msmapper.nxs')
    os.remove('msmapper_bean.json')
    os.remove('corrected_i16_nexus.nxs')