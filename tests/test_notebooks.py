"""
Test autoprocessing notebooks using papermill
"""

import json
import os
from pathlib import Path

import h5py
import numpy as np
import pytest

from mmg_toolbox.diffraction.lattice import bmatrix, cal2theta
from mmg_toolbox.utils.xray_utils import photon_wavelength
from . import only_dls_file_system
from .example_files import FILES_DICT

NOTEBOOKS = os.path.join(os.path.dirname(__file__), '..', 'notebooks')
NB_PATHS = {
    name: os.path.join(NOTEBOOKS, name)
    for name in os.listdir(NOTEBOOKS) if name.endswith('.ipynb')
}


@only_dls_file_system
def test_nexus_processor():
    import papermill as pm
    import nbformat

    dat_file = '/dls/science/groups/das/ExampleData/hdfmap_tests/i10/spool/i10-618365.dat'
    if os.path.isfile(dat_file):
        os.remove(dat_file)

    pm.execute_notebook(
        NB_PATHS['nexus_processor.ipynb'],
        'output.ipynb',
        parameters={
            'inpath': FILES_DICT['i10 scan'],
            'outpath': 'output.nxs',
            'nxs2dat': True,
        }
    )

    nb = nbformat.read('output.ipynb', as_version=4)
    assert nb.metadata.papermill.exception is None
    assert os.path.isfile(dat_file)

    os.remove('output.ipynb')
    os.remove(dat_file)


@only_dls_file_system
def test_nexus2srs_processor():
    import papermill as pm
    import nbformat

    dat_file = '/dls/science/groups/das/ExampleData/hdfmap_tests/i10/spool/i10-921636.dat'
    if os.path.isfile(dat_file):
        os.remove(dat_file)

    pm.execute_notebook(
        NB_PATHS['nexus2srs_processor.ipynb'],
        'output.ipynb',
        parameters={
            'inpath': FILES_DICT['i10 pimte new scan'],
            'outpath': 'output.nxs',
        }
    )

    nb = nbformat.read('output.ipynb', as_version=4)
    assert nb.metadata.papermill.exception is None
    assert os.path.isfile(dat_file)

    os.remove('output.ipynb')
    os.remove(dat_file)


@only_dls_file_system
def test_autoprocess_xas_notebook():
    import papermill as pm
    pm.execute_notebook(
        NB_PATHS['xas_notebook.ipynb'],
        'output_xas.ipynb',
        parameters={
            'inpath': FILES_DICT['i06-1 zacscan'],
            'outpath': 'output_xas.nxs',
        }
    )
    assert os.path.isfile('output_xas.ipynb')
    assert os.path.isfile('output_xas.nxs')

    with h5py.File('output_xas.nxs', 'r') as hdf:
        assert isinstance(hdf['/processed/tey/absorbed_beam'], h5py.Dataset)

    os.remove('output_xas.ipynb')
    os.remove('output_xas.nxs')


@only_dls_file_system
def test_autoprocess_xmcd_processor():
    assert os.path.isfile(NB_PATHS['xmcd_processor.ipynb'])
    import papermill as pm
    import json

    # inject working files into notebook
    # Construct the new notebook cell
    new_code = (
        "scan_files = ['/dls/science/groups/das/ExampleData/hdfmap_tests/i10/i10-1-37436.nxs',\n"
        " '/dls/science/groups/das/ExampleData/hdfmap_tests/i10/i10-1-37437.nxs',\n"
        " '/dls/science/groups/das/ExampleData/hdfmap_tests/i10/i10-1-37438.nxs',\n"
        " '/dls/science/groups/das/ExampleData/hdfmap_tests/i10/i10-1-37439.nxs']"
    )
    new_cell = {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": new_code.splitlines(keepends=True)
    }

    # Load notebook JSON
    with open(NB_PATHS['xmcd_processor.ipynb'], "r", encoding="utf-8") as f:
        nb = json.load(f)
    # Insert after the 4th cell (index 3)
    nb["cells"].insert(4, new_cell)

    # Save modified notebook
    # temp_path = NB_PATHS['xmcd_processor.ipynb'].replace(".ipynb", "_temp.ipynb")
    with open('output.ipynb', "w", encoding="utf-8") as f:
        json.dump(nb, f, indent=2)

    pm.execute_notebook(
        'output.ipynb',
        'output.ipynb',
        parameters={
            'inpath': FILES_DICT['i06-1 xmcd_processor dummy'],  # need example with scan x -10 -1 1 xmcd_processor
            'outpath': 'output.nxs',
        }
    )
    assert os.path.isfile('37436-37439_xmcd.nxs')

    with h5py.File('37436-37439_xmcd.nxs', 'r') as hdf:
        assert isinstance(hdf['/xmcd/tey/absorbed_beam'], h5py.Dataset)

    os.remove('output.ipynb')
    os.remove('37436-37439_xmcd.nxs')


@only_dls_file_system
def test_msmapper_processor():
    import papermill as pm
    import nbformat

    # Remove analysis group from output if it exists
    with h5py.File(FILES_DICT['msmapper volume 527'], 'a') as hdf:
        if 'analysis' in hdf:
            del hdf['analysis']

    pm.execute_notebook(
        NB_PATHS['msmapper_processor.ipynb'],
        'output.ipynb',
        parameters={
            'inpath': FILES_DICT['i16 pilatus eta scan, new nexus format'],
            'outpath': 'output.nxs',
        }
    )

    nb = nbformat.read('output.ipynb', as_version=4)
    assert nb.metadata.papermill.exception is None

    with h5py.File(FILES_DICT['msmapper volume 527']) as hdf:
        assert isinstance(hdf['/analysis/h_axis/fit'], h5py.Dataset)

    os.remove('output.ipynb')



def _require_msmapper_cell(notebook, marker, path):
    matches = []
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            source = "".join(cell["source"])
            if any(line.lstrip().startswith(marker) for line in source.splitlines()):
                matches.append(source)
    assert matches, f"MSMapper code cell starting with {marker!r} not found in {path.name}"
    assert len(matches) == 1, f"Multiple MSMapper code cells start with {marker!r} in {path.name}"
    return matches[0]


@pytest.mark.parametrize("notebook_name", [
    "examples/example_msmapper.ipynb",
    "notebooks/msmapper_processor.ipynb",
    "notebooks/msmapper_processor_pyvista.ipynb",
])
@pytest.mark.parametrize("unit_cell", [
    (4.0, 4.0, 4.0, 90.0, 90.0, 90.0),
    (4.0, 5.0, 6.0, 72.0, 78.0, 82.0),
])
def test_msmapper_notebook_scattering_units(notebook_name, unit_cell):
    path = Path(__file__).resolve().parents[1] / notebook_name
    notebook = json.loads(path.read_text(encoding="utf-8"))
    h = np.array([0.0, 0.1, 0.2])
    k = np.array([-0.08, 0.0, 0.12, 0.16])
    l = np.linspace(1.8, 2.2, 9)
    energy = 8.0
    volume = np.ones((len(h), len(k), len(l)))
    a, b, c, alpha, beta, gamma = unit_cell

    data = {"unit_cell": unit_cell, "incident_energy": energy}
    namespace = {
        "np": np, "scan": data.__getitem__,
        "a": a, "b": b, "c": c, "alpha": alpha, "beta": beta, "gamma": gamma,
        "h": h, "k": k, "l": l, "haxis": h, "kaxis": k, "laxis": l,
        "vol": volume, "volume": volume, "energy": energy,
    }
    if notebook_name.startswith("examples/"):
        namespace.update(bmatrix=bmatrix, cal2theta=cal2theta,
                         photon_wavelength=photon_wavelength)
    geometry = _require_msmapper_cell(notebook, "qmag = np.sqrt", path)
    exec(compile(geometry, str(path), "exec"), namespace)

    cos_alpha, cos_beta, cos_gamma = np.cos(np.deg2rad(unit_cell[3:]))
    metric = np.array([
        [a**2, a*b*cos_gamma, a*c*cos_beta],
        [a*b*cos_gamma, b**2, b*c*cos_alpha],
        [a*c*cos_beta, b*c*cos_alpha, c**2],
    ])
    hkl = np.stack(np.meshgrid(h, k, l, indexing="ij"), axis=-1)
    magnitude = 2*np.pi*np.sqrt(
        np.einsum("...i,ij,...j->...", hkl, np.linalg.inv(metric), hkl))
    np.testing.assert_allclose(namespace["qmag"], magnitude)

    if not notebook_name.endswith("_pyvista.ipynb"):
        histogram = _require_msmapper_cell(notebook, "bin_tth =", path)
        exec(compile(histogram, str(path), "exec"), namespace)
        wavelength = 12.398419843 / energy
        expected = np.rad2deg(2*np.arcsin(namespace["bin_cen"] * wavelength
                                          / (4*np.pi)))
        np.testing.assert_allclose(namespace["bin_tth"], expected, rtol=1e-5)


@pytest.mark.parametrize(
    ("name", "intensity_key"),
    [
        ("examples/example_msmapper.ipynb", "bin_mean"),
        ("notebooks/msmapper_processor.ipynb", "bin_sum"),
    ],
)
def test_msmapper_angle_export_omits_unreachable_bins(tmp_path, name, intensity_key):
    from mmg_toolbox.diffraction.msmapper import update_msmapper_nexus

    root = Path(__file__).resolve().parents[1]
    notebook_path = root / name
    notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
    cell = (4., 4., 4., 90., 90., 90.)
    h = np.linspace(-0.01, 0.01, 5)
    k = np.linspace(-0.02, 0.02, 7)
    l = np.linspace(1.4, 5.8, 121)
    h_grid, k_grid, l_grid = np.meshgrid(h, k, l, indexing="ij")
    q = np.pi / 2 * np.sqrt(h_grid**2 + k_grid**2 + l_grid**2)
    energy = 8.0
    q_max = 4 * np.pi / photon_wavelength(energy)
    volume = (q <= q_max).astype(float)
    scan_values = {"unit_cell": cell, "incident_energy": energy}
    namespace = dict(
        np=np, bmatrix=bmatrix, cal2theta=cal2theta, photon_wavelength=photon_wavelength,
        scan=scan_values.__getitem__, h=h, k=k, l=l, haxis=h, kaxis=k, laxis=l,
        a=4., b=4., c=4., alpha=90., beta=90., gamma=90., energy=energy,
        vol=volume, volume=volume,
    )
    for marker in ("qmag = np.sqrt", "bin_tth ="):
        source = _require_msmapper_cell(notebook, marker, notebook_path)
        exec(compile(source, str(notebook_path), "exec"), namespace)

    q_bins = namespace["bin_cen"]
    intensities = namespace[intensity_key]
    angle_bins = namespace["bin_tth"]
    file_path = str(tmp_path / "angle-domain.nxs")
    with h5py.File(file_path, "w") as data:
        defaults = data.create_group("/processed/reciprocal_space")
        for key, values in (("h-axis", h), ("k-axis", k), ("l-axis", l),
                            ("volume", volume), ("weight", volume)):
            defaults.create_dataset(key, data=values)
    update_msmapper_nexus(
        file_path,
        (volume.sum((1, 2)), volume.sum((0, 2)), volume.sum((0, 1))),
        tuple(namespace[name] for name in ("qx", "qy", "qz")),
        (q_bins, angle_bins, intensities),
    )
    valid = q_bins <= q_max
    assert valid.any() and not valid.all()
    with h5py.File(file_path, "r") as data:
        np.testing.assert_array_equal(data["/analysis/wavevector/q"][()], q_bins)
        np.testing.assert_array_equal(data["/analysis/wavevector/intensity"][()], intensities)
        np.testing.assert_array_equal(data["/analysis/twotheta/tth"][()], angle_bins[valid])
        np.testing.assert_array_equal(data["/analysis/twotheta/intensity"][()], intensities[valid])
        assert np.all(np.isfinite(data["/analysis/twotheta/tth"][()]))
