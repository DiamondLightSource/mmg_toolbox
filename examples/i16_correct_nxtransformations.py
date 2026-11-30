"""
Python script to re-write the NeXus files with correct NXtransformations

Fix for the bug found in reciprocal space mapping results on 25 Nov
https://jira.diamond.ac.uk/projects/I16/issues/I16-1037
Developed for experiment:
/dls/i16/data/2026/mm45252-1

Usage

module load python/3.13
python i16_correct_nxtransformations.py ../1165802.nxs

This will create a new file in processing/corrected_files/1165802.nxs (will also copy the .hdf detector file)
The new file has the correct values for NXtransformations, that are shortened in the current data.

By Dan Porter
26 Nov 2026
"""

import sys
from pathlib import Path
from shutil import copy2
import h5py

TRANSFORMATIONS = {
    # measurement: transformation
    '/entry/measurement/delta_': '/entry/instrument/transformations/delta',
    '/entry/measurement/gam_': '/entry/instrument/transformations/gamma',
    '/entry/measurement/delta_axis_offset': '/entry/instrument/transformations/offsetdelta',
    '/entry/measurement/kap_': '/entry/sample/transformations/kappa',
    '/entry/measurement/mu_': '/entry/sample/transformations/mu',
    '/entry/measurement/kphi_': '/entry/sample/transformations/phi',
    '/entry/measurement/kth_': '/entry/sample/transformations/theta',
}


def create_updated_nexus(old_filename: str, new_filename: str):
    with h5py.File(old_filename, 'r') as orig, h5py.File(new_filename, 'w') as new:
        # Copy over complete tree to new file
        orig.copy('/entry', new['/'], 'entry')

        # Get diffractometer motor angles
        for measurement_path, transformation_path in TRANSFORMATIONS.items():
            measurement_ds = orig.get(measurement_path, None)
            transformation_ds = orig.get(transformation_path, None)
            if transformation_ds is None:
                print(f"'{transformation_path}' is missing")
                continue
            if measurement_ds is None:
                print(f"'{transformation_path}' is missing")
                continue
            if measurement_ds.shape > transformation_ds.shape:
                value_array = orig[measurement_path][()]
                orig_shape = measurement_ds.shape
                del new[transformation_path]
                new.copy(measurement_path, transformation_path)
                new[transformation_path].attrs.clear()
                new[transformation_path].attrs.update(orig[transformation_path].attrs)
                # Fix delta axis offset
                if transformation_path.endswith('/delta'):
                    true_delta = orig['/entry/measurement/delta_'][()] + orig['/entry/measurement/delta_axis_offset'][()]
                    new[transformation_path][:] = true_delta
                old_value = orig[transformation_path][()].mean()
                new_value = new[transformation_path][()].mean()
                new_shape = new[transformation_path].shape
                vector = new[transformation_path].attrs['vector']
                print(f"'{transformation_path}' had shape {orig_shape}, updated to {new_shape}, vector: {vector}. Old value: {old_value:.2f}, new value: {new_value:.2f}")
                assert new_shape == value_array.shape, f"copied Shape is wrong: {new_shape} != {value_array.shape}"

        # remove tif image path to force msmapper to use hdf data
        # if '/entry/instrument/pil3_100k/image_data' in new:
        #     print(f"Deleting path: '/entry/instrument/pil3_100k/image_data'")
        #     print(new['/entry/instrument/pil3_100k/image_data'])
        #     del new['/entry/instrument/pil3_100k/image_data']


if __name__ == '__main__':
    args = sys.argv[1:]

    if len(args) < 1:
        args = ['/dls/i16/data/2026/mm45252-1/1165802.nxs']

    for filename in args:
        old_file = Path(filename)
        if not old_file.is_file():
            raise FileNotFoundError(f"'{filename}' is not a file")
        if not old_file.suffix == '.nxs':
            raise NotImplementedError(f"'{filename}' is not a Nexus file")
        new_directory = old_file.parent / 'processing' / 'corrected_files'
        if not new_directory.parent.is_dir():
            raise NotADirectoryError(f"'{new_directory.parent}' is not a directory")
        if not new_directory.is_dir():
            new_directory.mkdir(parents=True)
        new_filename = new_directory / old_file.name
        create_updated_nexus(old_file.as_posix(), new_filename.as_posix())
        print(f"Created '{new_filename.as_posix()}'")
        # copy detector data
        old_detector = old_file.parent / (old_file.stem + '-pilatus3_100k.hdf')
        print(old_detector.as_posix(), old_detector.is_file())
        new_detector = new_directory / old_detector.name
        if old_detector.is_file() and not new_detector.is_file():
            copy2(old_detector.as_posix(), new_detector.as_posix())
            print(f"Copied '{new_detector.as_posix()}'")
        # copy merlin data
        old_detector = old_file.parent / (old_file.stem + '-merlin.hdf5')
        print(old_detector.as_posix(), old_detector.is_file())
        new_detector = new_directory / old_detector.name
        if old_detector.is_file() and not new_detector.is_file():
            copy2(old_detector.as_posix(), new_detector.as_posix())
            print(f"Copied '{new_detector.as_posix()}'")
