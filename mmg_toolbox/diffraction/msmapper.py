"""
msmapper utils
"""

import os
from pathlib import Path
import numpy as np
import json
import subprocess
import h5py

from mmg_toolbox import version_info
from mmg_toolbox.nexus.nexus_functions import nx_find_external_links
from mmg_toolbox.nexus import nexus_writer as nw
from mmg_toolbox.fitting import FitResults
from .plotly_colourmaps import PLOTLY_CMAPS


MSMAPPER_VERSION = '1.9.1'
MSMAPPER_CONFIG = '/tmp/msmapper_config'
MSMAPPER_LOG = '/tmp/msmapper_result.log'
MSMAPPER = f"/dls_sw/apps/msmapper/{MSMAPPER_VERSION}/msm/msmapper"
SHELL_CMD = "{msmapper} -configuration {config} -bean {bean}"
TRANSFORMATIONS = {
    # NXtransformation angle: NXdata array
    '/entry/instrument/transformations/delta': '/entry/measurement/delta_',
    '/entry/instrument/transformations/gamma': '/entry/measurement/gam_',
    '/entry/instrument/transformations/offsetdelta': '/entry/measurement/delta_axis_offset',
    '/entry/sample/transformations/kappa': '/entry/measurement/kap_',
    '/entry/sample/transformations/mu': '/entry/measurement/mu_',
    '/entry/sample/transformations/phi': '/entry/measurement/kphi_',
    '/entry/sample/transformations/theta': '/entry/measurement/kth_'
}
DIFFCALC2LAB = [[0, 0, 1], [1, 0, 0], [0, 1, 0]]  # transformation matrix from Diffcalc coords to Lab coords


def create_bean(input_files: str | list[str], output_file: str, start=None, shape=None, step=None,
                output_mode=None, to_crystal=None, normalisation=None, polarisation=None,
                detector_region=None, reduce_box=None, third_axis=None,
                azi_plane_normal=None) -> dict:
    """
    Create a bean file for msmapper in a temporary directory
     currently only allows a few standard inputs: hkl_start, shape and step values.

    :param input_files: list of scan file locations
    :param output_file: str location of output file
    :param start: [h, k, l] start of box (None to omit and calculate autobox)
    :param shape: [n, m, o] size of box in voxels (None to omit and calculate autobox)
    :param step: [dh, dk, dl] step size in each direction - size of voxel in reciprocal lattice units
    :param output_mode: 'Volume_HKL' or 'Volume_Q' type of calculation
    :param to_crystal: for Volume_Q, use the crystal frame if True, or Lab frame otherwise
    :param normalisation: Monitor value to use for normalisation, e.g. 'rc'
    :param polarisation: Bool apply polarisation correction
    :param detector_region: [sx, ex, sy, ey] region of interest on detector
    :param reduce_box: Bool, reduce box to non-zero elements
    :param third_axis: [h, k, l] direction of Z-axis of voxel grid
    :param azi_plane_normal: [h, k, l] sets X-axis of voxel grid, normal to Z-axis
    :return: str file location of bean file
    """
    input_files = np.asarray(input_files, dtype=str).reshape(-1).tolist()
    # Remove empty entries
    while '' in input_files:
        input_files.remove('')

    if step is None:
        step = [0.001, 0.001, 0.001]
    else:
        step = np.asarray(step, dtype=float).reshape(-1).tolist()

    if shape is not None:
        shape = np.asarray(shape, dtype=int).reshape(-1).tolist()

    if start is not None:
        start = np.asarray(start, dtype=float).reshape(-1).tolist()

    if reduce_box is None:
        reduce_box = False

    bean = {
        "inputs": input_files,  # Filename of scan file
        "output": output_file,
        # Output filename - must be in processing directory, or somewhere you can write to
        # one of the following strings "nearest", "gaussian", "negexp", "inverse"
        "splitterName": "gaussian",
        "splitterParameter": 2.0,
        # splitter's parameter is distance to half-height of the weight function.
        # If you use None or "" then it is treated as "nearest"
        "scaleFactor": 2.0,
        # the oversampling factor for each image; to ensure that are no gaps in between pixels in mapping
        "step": step,
        # a single value or list if 3 values and determines the lengths of each side of the voxels in the volume
        # location in HKL space of the bottom corner of the array.
        "start": start,
        "shape": shape,  # size of the array to create for reciprocal space volume
        # True/False, if True, attempts to reduce the volume output
        "reduceToNonZero": reduce_box
    }
    if output_mode:
        bean['outputMode'] = output_mode
    if MSMAPPER_VERSION > '1.8' and to_crystal is not None:
        bean['toCrystalFrame'] = to_crystal
    if normalisation:
        bean['monitorName'] = normalisation
    if polarisation:
        bean['correctPolarization'] = polarisation
    if detector_region:
        bean['region'] = detector_region
    if MSMAPPER_VERSION > '1.7' and third_axis:
        bean['thirdAxis'] = np.array(third_axis).tolist()
        bean['aziPlaneNormal'] = np.array(azi_plane_normal).tolist()
    return bean


def write_bean(filename: str, bean: dict):
    """Write an msmapper bean object to a json file"""
    with open(filename, 'w') as f:
        json.dump(bean, f)


def msmapper_runner(bean_file, msmapper_app: str = MSMAPPER,
                    config: str = MSMAPPER_CONFIG, log: str = MSMAPPER_LOG):
    """
    Run msmapper in subprocess
      (python 3.9)$ msmapper -bean bean_file


    :param bean_file: str location of json file with input options
    :param msmapper_app: msmapper app file
    :param config: config folder, detault='/tmp/msmapper_config', will be created if it doesn't exist
    :param log: filename of log file, default='/tmp/msmapper_result.log'
    :return: Returns on completion
    """
    if not os.path.isfile(bean_file):
        raise FileNotFoundError(f"msmapper bean file not found at {bean_file}")
    if not os.path.exists(msmapper_app):
        raise ValueError(f"MSMAPPER not found at {msmapper_app}")
    # make config dir
    if not os.path.exists(config):
        print(f"Creating msmapper config folder at {config}")
        os.makedirs(config, exist_ok=True)

    print('\n\n\n################# Starting msmapper ###################')
    cmd = SHELL_CMD.format(msmapper=msmapper_app, config=config, bean=bean_file)
    print(f"Running command:\n{cmd}\n\n\n")
    output = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print('Output written to:', log)
    with open(log, 'w') as f:
        f.write(f"Running command:\n{cmd}\n\n\n")
        f.write(output.stderr)
        f.write('\n\n')
        f.write(output.stdout)
    output.check_returncode()
    print('\n\n\n################# msmapper finished ###################\n\n\n')


def create_corrected_i16_nexus(old_filename: str, new_filename: str):
    """
    Create a corrected version of an i16 NeXus file with common issues overwritten.

    Fixes applied:
        - if sample/ub_matrix does not match Diffcalc UB, the Diffcalc UB is used.
        - if Degrees are not included in transformations, this is applied.
        - if NXtransformations does not have the correct size, this is copied from measurement path.

    :param old_filename: filepath of current i16 NeXus file
    :param new_filename: filepath of corrected NeXus file to create
    :return: None
    """
    print(f"Creating corrected i16 nexus file at {new_filename}")
    with h5py.File(old_filename, 'r') as orig, h5py.File(new_filename, 'w') as new:
        # Copy over complete tree to new file
        orig.copy('/entry', new['/'], 'entry')

        # Nexus UB matrix
        ub_matrix = orig['/entry/sample/ub_matrix'][0]  # stored as [1, 3, 3]
        # I16 Specific fields, stored DiffCalc data
        diffcalc_ub = np.zeros([3, 3])
        for n in range(3):
            for m in range(3):
                diffcalc_ub[n, m] = orig[f'/entry/instrument/xtlinfo_extra/UB{n + 1}{m + 1}'][...]
        # Transform coordinate system from Diffcalc (diffractometer) to Nexus (lab)
        diffcalc_ub_lab = (DIFFCALC2LAB @ diffcalc_ub) / (2 * np.pi)
        difference = np.sum(np.square(ub_matrix - diffcalc_ub_lab))
        if abs(difference) > 0.01:
            print(f"Difference between matrices: {difference}")
            print(f"Replacing sample/ub_matrix with transformed DiffCalc UB")
            new['/entry/sample/ub_matrix'][0] = diffcalc_ub_lab

        # Get diffractometer motor angles
        for transformation_path, measurement_path in TRANSFORMATIONS.items():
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
                    true_delta = orig['/entry/measurement/delta_'][()] + orig['/entry/measurement/delta_axis_offset'][
                        ()]
                    new[transformation_path][:] = true_delta
                old_value = orig[transformation_path][()].mean()
                new_value = new[transformation_path][()].mean()
                new_shape = new[transformation_path].shape
                vector = new[transformation_path].attrs['vector']
                print(
                    f"'{transformation_path}' had shape {orig_shape}, updated to {new_shape}, vector: {vector}. Old value: {old_value:.2f}, new value: {new_value:.2f}")
                assert new_shape == value_array.shape, f"copied Shape is wrong: {new_shape} != {value_array.shape}"
            if new[transformation_path].attrs.get('units') != b'deg':
                new[transformation_path].attrs['units'] = b'deg'

        # Update path to external data
        external_links = nx_find_external_links(orig)
        for path, link in external_links.items():
            # resolve external link
            external_file = (Path(old_filename).parent / Path(link.filename)).resolve()
            del new[path]
            new[path] = h5py.ExternalLink(external_file, link.path)
            print(f"Updating link {path} -> {external_file.as_posix()}:{link.path}")


def update_msmapper_nexus(filename: str, hkl_slice: tuple[np.ndarray, np.ndarray, np.ndarray],
                          orthogonal_axes: tuple[np.ndarray,
                                                 np.ndarray, np.ndarray] | None = None,
                          average_axes: tuple[np.ndarray,
                                              np.ndarray, np.ndarray] | None = None,
                          fit_options: dict | None = None, h_result: FitResults | None = None,
                          k_result: FitResults | None = None, l_result: FitResults | None = None,
                          q_result: FitResults | None = None, tth_result: FitResults | None = None):
    """
    Update the NeXus file generated by msmapper with additional analysis data.

    This function opens an existing NeXus file produced by **msmapper** and appends
    analysis-related datasets and metadata. Typical additions include HKL slices,
    optional orthogonal/averaged axis data, fitting results (e.g., peak fits along
    H, K, L, Q, and 2θ), and any options/configuration used during fitting.

    The function is non-destructive with respect to the original raw datasets
    written by msmapper; new fields are appended under appropriate NXgroups.

    :param filename: Path to the NeXus (.nxs/.h5) file to be updated in-place.
    :type filename: str

    :param hkl_slice: slices of the reciprocal space volume in each of h, k, l directions
    :type hkl_slice: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray]

    :param orthogonal_axes: Optional tuple of three arrays representing an
        orthogonal coordinate system (e.g., lab-frame axes) mapped to the same points
        as the HKL slice. If provided, these are stored alongside HKL for reference.
        Order is expected to be (axis_x, axis_y, axis_z) and shape must match volume.
    :type orthogonal_axes: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None

    :param average_axes: Optional tuple of three arrays representing averaged axes
        (e.g., binned or smoothed directions) corresponding to the HKL slice. Order
        is (wavevector==|Q|, two-theta [Deg], averaged intensities).
    :type average_axes: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None

    :param fit_options: Optional dictionary of fitting options used to produce the
        FitResults (e.g., model type, bounds, initial guesses, weighting). This is
        serialized into the NeXus file for provenance.
    :type fit_options: dict | None

    :param h_result: Peak Fit results for the H direction (e.g., peak positions, widths,
        amplitudes, residuals). If provided, these are written under the appropriate
        group in the NeXus file.
    :type h_result: FitResults | None

    :param k_result: Fit results for the K direction.
    :type k_result: FitResults | None

    :param l_result: Fit results for the L direction.
    :type l_result: FitResults | None

    :param q_result: Fit results for Q (|Q| or wavevector magnitude).
    :type q_result: FitResults | None

    :param tth_result: Fit results for two-theta (2θ).
    :type tth_result: FitResults | None

    :returns: None. The function updates the specified NeXus file on disk.
    :rtype: None

    :raises FileNotFoundError: If ``filename`` does not exist.
    :raises ValueError: If array lengths in ``hkl_slice`` (or provided axes) do not match,
        or if the input shapes are incompatible with the expected structure.
    :raises IOError: If the file cannot be opened for read/write.
    :raises RuntimeError: If writing the analysis groups/datasets fails due to
        backend/format issues.

    **Notes**
    - The function assumes the target file already follows the msmapper NeXus layout
      and will append analysis under a dedicated NXgroup (e.g., ``/entry/analysis``).

    **Example**
    ::
        import numpy as np

        H = np.linspace(-1.0, 1.0, 201)
        K = np.zeros_like(H)
        L = np.zeros_like(H)

        # Optional axes (example placeholders)
        ox = H.copy()
        oy = K.copy()
        oz = L.copy()

        update_msmapper_nexus(
            filename="scan_001.nxs",
            hkl_slice=(H, K, L),
            orthogonal_axes=(ox, oy, oz),
            average_axes=None,
            fit_options={"model": "gaussian", "max_iter": 500},
            h_result=h_fit,  # instances of FitResults
            k_result=None,
            l_result=None,
            q_result=q_fit,
            tth_result=None
        )
    """

    h_slice, k_slice, l_slice = hkl_slice
    qx, qy, qz = orthogonal_axes
    wavevector, tth, mag_average = average_axes

    print(f"Updating NeXus file: {filename}")

    with h5py.File(filename, 'a') as hdf:
        entry = nw.add_nxentry(hdf, 'analysis', definition=None, default=True)
        nw.add_nxprocess(entry, 'process',
                         program='mmg_toolbox', version=version_info())

        # hkl
        h = hdf['/processed/reciprocal_space/h-axis'][:]
        k = hdf['/processed/reciprocal_space/k-axis'][:]
        l = hdf['/processed/reciprocal_space/l-axis'][:]
        h_axis = nw.add_nxdata(entry, 'h_axis', ['h'], 'intensity')
        h_axis['h'] = h5py.SoftLink('/processed/reciprocal_space/h-axis')
        nw.add_nxfield(h_axis, 'intensity', h_slice)

        k_axis = nw.add_nxdata(entry, 'k_axis', ['k'], 'intensity')
        k_axis['k'] = h5py.SoftLink('/processed/reciprocal_space/k-axis')
        nw.add_nxfield(k_axis, 'intensity', k_slice)

        l_axis = nw.add_nxdata(
            entry, 'l_axis', ['l'], 'intensity', default=True)
        l_axis['l'] = h5py.SoftLink('/processed/reciprocal_space/l-axis')
        nw.add_nxfield(l_axis, 'intensity', l_slice)

        # Q
        orthog = nw.add_nxdata(entry, 'orthogonal_axes', ['Qx', 'Qy', 'Qz'], 'volume', 'weight')
        nw.add_nxfield(orthog, 'Qx', qx, units='1/angstrom')
        nw.add_nxfield(orthog, 'Qy', qy, units='1/angstrom')
        nw.add_nxfield(orthog, 'Qz', qz, units='1/angstrom')
        orthog['volume'] = h5py.SoftLink('/processed/reciprocal_space/volume')
        orthog['weight'] = h5py.SoftLink('/processed/reciprocal_space/weight')
        nw.add_attr(orthog, Qx_indices=1, Qy_indices=2,
                    Qz_indices=0, default_slice=len(l) // 2)

        # volume averaged at each magnitude
        qvsi = nw.add_nxdata(entry, 'wavevector', ['q'], 'intensity')
        nw.add_nxfield(qvsi, 'q', wavevector, units='1/angstrom')
        nw.add_nxfield(qvsi, 'intensity', mag_average)

        tthvsi = nw.add_nxdata(entry, 'twotheta', ['tth'], 'intensity')
        tth = np.asarray(tth)
        angle_intensity = np.asarray(mag_average)
        finite_tth = np.isfinite(tth)
        nw.add_nxfield(tthvsi, 'tth', tth[finite_tth], units='deg')
        nw.add_nxfield(tthvsi, 'intensity', angle_intensity[finite_tth])

        if fit_options:
            fit_proc = nw.add_nxprocess(entry, 'peak_fit',
                                        program='mmg_toolbox.utils.fitting.multipeakfit',
                                        **fit_options)
            nw.add_nxnote(fit_proc, 'fit_results_h',
                          'fit results for h-axis', data=str(h_result))
            nw.add_nxparameters(fit_proc, 'fit_data_h', **h_result.results())
            nw.add_nxnote(fit_proc, 'fit_results_k',
                          'fit results for k-axis', data=str(k_result))
            nw.add_nxparameters(fit_proc, 'fit_data_k', **k_result.results())
            nw.add_nxnote(fit_proc, 'fit_results_l',
                          'fit results for l-axis', data=str(l_result))
            nw.add_nxparameters(fit_proc, 'fit_data_l', **l_result.results())
            nw.add_nxnote(fit_proc, 'fit_results_q',
                          'fit results for wavevector magnitude |Q|', data=str(q_result))
            nw.add_nxparameters(fit_proc, 'fit_data_q', **q_result.results())
            nw.add_nxnote(fit_proc, 'fit_results_tth',
                          'fit results for remapped two-theta', data=str(tth_result))
            nw.add_nxparameters(fit_proc, 'fit_data_tth',
                                **tth_result.results())

            nw.add_nxfield(h_axis, 'fit', h_result.fit_data(
                h, ntimes=1)[1], add_to_signal=True)
            nw.add_nxfield(k_axis, 'fit', k_result.fit_data(
                k, ntimes=1)[1], add_to_signal=True)
            nw.add_nxfield(l_axis, 'fit', l_result.fit_data(
                l, ntimes=1)[1], add_to_signal=True)
            nw.add_nxfield(qvsi, 'fit', q_result.fit_data(
                wavevector, ntimes=1)[1], add_to_signal=True)
            nw.add_nxfield(tthvsi, 'fit', tth_result.fit_data(
                tth, ntimes=1)[1], add_to_signal=True)


def plot_voxel_image(
        h: np.ndarray,
        k: np.ndarray,
        l: np.ndarray,
        values: np.ndarray,
        title: str | None = None,
        cmap: str = "inferno",
        figsize: tuple[int, int] = (9, 6),
        isomin: float = 0.001,
        isomax: float = 1.0,
):
    """
    Plots an interactive 3D volume using Plotly and ipywidgets.

    :param h: 3D array containing h coordinates.
    :type h: np.ndarray

    :param k: 3D array containing k coordinates.
    :type k: np.ndarray

    :param l: 3D array containing l coordinates.
    :type l: np.ndarray

    :param values: 3D array containing the voxel values.
    :type values: np.ndarray

    :param title: Title to be displayed on the plot.
    :type title: str | None

    :param cmap: Name of the colourmap to be used in plot. Defaults to "inferno".
    :type cmap: str

    :param figsize: Tuple containing the width and height of the plot in inches.
    :type figsize: tuple[int,int] | None

    :param isomin: Float that sets the minimum boudary for the iso-surface plot.
    :type isomin: float

    :param isomax: Float that sets the maximum boundary for the iso-surface plot.
    :type isomax: float

    :returns: VBox. ipywidgets VBox containing controls and the figure widget.
    :rtype ipywidgets.Box:

    :returns: fig.write_image. A function to save the figure to a given filepath
    :rtype fig.write_image: function (str) -> void
    """

    import plotly.graph_objects as go
    from ipywidgets import VBox, HBox, Dropdown, FloatText

    fig = go.FigureWidget(
        data=go.Volume(
            x=h.flatten(),
            y=k.flatten(),
            z=l.flatten(),
            value=values.flatten(),
            colorscale=cmap,
            isomin=isomin,
            isomax=isomax,
            opacity=0.1,
            surface_count=10,
            showscale=False,
        ),
        layout={
            'title': title,
            'scene': {
                'xaxis': {'title': 'H (r.l.u.)'},
                'yaxis': {'title': 'K (r.l.u.)'},
                'zaxis': {'title': 'L (r.l.u.)'},
                'aspectmode': 'data',
                'camera': {
                    'eye': {
                        'x': 1.5,
                        'y': 1.5,
                        'z': 1.5,
                    }
                }
            },
            'width': figsize[0] * 96,
            'height': figsize[1] * 96,
        },
    )

    colourmap_dropdown = Dropdown(
        options=PLOTLY_CMAPS,
        value=cmap,
        description='Colourmap:',
        style={'description_width': 'initial'}
    )

    isomin_input = FloatText(
        value=isomin,
        description="isomin:",
        style={"description_width": "50px"},
        layout={"width": "150px"},
    )

    isomax_input = FloatText(
        value=isomax,
        description="isomax:",
        style={"description_width": "50px"},
        layout={"width": "150px"},
    )

    def update_plot(_) -> None:
        cmap = colourmap_dropdown.value
        vmin = isomin_input.value
        vmax = isomax_input.value

        with fig.batch_update():
            fig.data[0].colorscale = cmap
            fig.data[0].isomin = vmin
            fig.data[0].isomax = vmax

    colourmap_dropdown.observe(update_plot, names='value')
    isomin_input.observe(update_plot, names='value')
    isomax_input.observe(update_plot, names='value')

    iso_controls = HBox([isomin_input, isomax_input])

    widget = VBox([colourmap_dropdown, iso_controls, fig])
    return widget, fig.write_image
