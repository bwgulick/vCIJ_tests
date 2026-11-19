"""
Single-panel C44 extrapolation to the shear instability - Fig. 4(c).

Measured C44 (0-12.5 GPa) with the finite-strain and Taylor fits carried out
to ~80 GPa, where the 4th-order and Taylor curves drive C44 -> 0 (the BCC
shear instability).  Built on plot_single's styling, so every GUI control
(colour / marker / legend name / show / layer, bounds, legend, panel label,
PRB size presets) applies unchanged.  Series and their sources:

    CK    measured C44 + ncrt error bars   VCIJplotdata.xlsx ("All" sheet)
    4O    4th-order FS fit, extrapolated   data/C44_extrapolation_data.csv
    FS    3rd-order FS fit, extrapolated   data/C44_extrapolation_data.csv
    Tay   Taylor quadratic C44(P)          TAYLOR parameters below
    Ant   Antonangeli et al. IXS C44       VCIJplotdata.xlsx ("P Ant" / "C44 Ant")
    Kat   Katahara et al. C44              VCIJplotdata.xlsx ("P Kat" / "C44 Kat")
    Kat3O Katahara, 3rd-order FS extrap.   fit to the Kat points at render time

The workbook's own short "C44 4O" block is NOT drawn here: the extrapolation
CSV replaces it for this figure.

Decoration: a dashed C44 = 0 line.
"""
import os

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.ticker import AutoMinorLocator, MaxNLocator

import vplot_common as vc

KEY = "C44"
PANELS = [(KEY, "$C_{44}$ (GPa)")]

# Extrapolation curves live in the repo's data/ folder.  Override with
# VPLOT_C44_CSV if the file moves.
_DATA_DIR = os.path.abspath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "data"))
EXTRAP_CSV = os.environ.get(
    "VPLOT_C44_CSV", os.path.join(_DATA_DIR, "C44_extrapolation_data.csv"))

# Taylor quadratic fit to measured C44(P), from the "No Vp 100 4O" sheet of
# V_Cij_current_Oct.xlsx:  C44(P) = C0 + C' P + 0.5 C'' P^2  (zero at ~75.3 GPa)
TAYLOR = {"C0": 47.004, "dP": 0.2438, "d2P": -0.02304}

# 3rd-order Birch-Murnaghan EOS for the f <-> P mapping (same sheet).  The
# 3rd-order FS form C44(f) = (1-2f)^3.5 (C0 - a f) + P(f) reproduces both the
# CSV's 3rd-order column and the workbook's Katahara curve to < 0.005 GPa.
EOS = {"KT0": 158.5714, "Kp": 4.126385}

# Fits are drawn out to here (GPa); the CSV itself stops at 80
P_MAX = 85.0


def read_blocks(path):
    """Parse a multi-block CSV into a list of {col: array} dicts.

    Blank lines and comment lines ('#', or '"#' as Excel quotes them) are
    skipped; any line starting with "P_" opens a new block with that header.
    """
    blocks = []
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.lstrip('"').startswith("#"):
                continue
            parts = [p.strip() for p in line.split(",")]
            if parts[0].startswith("P_"):
                blocks.append({c: [] for c in parts})
            elif blocks:
                for c, v in zip(blocks[-1], parts):
                    blocks[-1][c].append(float(v))
    return [{c: np.asarray(v, float) for c, v in b.items()} for b in blocks]


def _find(blocks, col):
    """The (P, y) arrays of the first block holding column `col`."""
    for b in blocks:
        if col in b:
            p = next(iter(b))                  # pressure is the first column
            return b[p], b[col]
    raise KeyError(f"no '{col}' column in {EXTRAP_CSV}")


def eos_P(f):
    """BM3 pressure (GPa) at Eulerian strain f (negative under compression)."""
    return (-3 * EOS["KT0"] * (1 - 2 * f) ** 2.5
            * (1 + 1.5 * (4 - EOS["Kp"]) * f) * f)


def fs3_extrap(P, C, p_max=P_MAX):
    """Fit the 3rd-order FS form to (P, C) and return the curve to p_max.

    f is recovered from P by inverting the EOS on a fine grid (P(f) is
    monotonic over the range used), then C0 and a are a linear least-squares
    fit of C - P = (1-2f)^3.5 (C0 - a f).
    """
    fg = np.linspace(0.0, -0.2, 20001)
    Pg = eos_P(fg)
    f = np.interp(P, Pg, fg)
    w = (1 - 2 * f) ** 3.5
    (c0, a), *_ = np.linalg.lstsq(np.c_[w, -w * f], C - P, rcond=None)
    m = Pg <= p_max
    fg, Pg = fg[m], Pg[m]
    return Pg, (1 - 2 * fg) ** 3.5 * (c0 - a * fg) + Pg


def zero_crossing(x, y):
    """First x where y falls through zero (linear interpolation), or None."""
    s = np.flatnonzero((y[:-1] > 0) & (y[1:] <= 0))
    if s.size == 0:
        return None
    i = s[0]
    return x[i] + (x[i + 1] - x[i]) * y[i] / (y[i] - y[i + 1])


def main(path=None, show=False):
    df = vc.load_all_data(path)
    curves = read_blocks(EXTRAP_CSV)

    s = vc.set_scale((7, 5))          # text/marker scale for the chosen size
    fig, ax = plt.subplots(figsize=vc.figsize_in((7, 5)))

    # --- backdrop: C44 = 0 line ---
    ax.axhline(0, color="0.5", lw=1.2 * s, ls=(0, (4, 3)), zorder=1)

    crossings = []

    # --- extrapolated fits (lines) ---
    p4, c4 = _find(curves, "C44_4thorder_GPa")
    p3, c3 = _find(curves, "C44_3rdorder_GPa")
    pt = np.linspace(0.0, P_MAX, 500)
    ct = TAYLOR["C0"] + TAYLOR["dP"] * pt + 0.5 * TAYLOR["d2P"] * pt ** 2
    fits = [("FS", p3, c3), ("4O", p4, c4), ("Tay", pt, ct)]
    has_kat = {"P Kat", f"{KEY} Kat"} <= set(df.columns)
    if has_kat:
        pk, ck, _, _ = vc.series_xy(df, "P Kat", f"{KEY} Kat")
        if pk.size >= 2:
            fits.append(("Kat3O", *fs3_extrap(pk, ck)))
    for k, x, y in fits:
        if not vc.visible(k):
            continue
        vc.draw_pts(ax, x, y, color=vc.COL[k], marker=vc.MARK[k],
                    label=vc.LABEL[k], key=k)
        pz = zero_crossing(x, y)
        if pz is not None:
            crossings.append(f"{k} {pz:.1f}")

    # --- measured C44 (this work) with the shared ncrt uncertainties ---
    if vc.visible("CK") and f"{KEY} CK" in df.columns:
        ncrt_y = f"ncrt {KEY}" if f"ncrt {KEY}" in df.columns else None
        xe = "ncrt P" if "ncrt P" in df.columns else None
        x, y, ye, xe = vc.series_xy(
            df, "P EXP", f"{KEY} CK", yerrcol=ncrt_y, xerrcol=xe)
        vc.draw_pts(ax, x, y, yerr=ye, xerr=xe,
                    color=vc.COL["CK"], marker=vc.MARK["CK"],
                    label=vc.LABEL["CK"], key="CK")

    # --- Antonangeli IXS (markers only) ---
    if vc.visible("Ant") and {"P Ant", f"{KEY} Ant"} <= set(df.columns):
        x, y, _, _ = vc.series_xy(df, "P Ant", f"{KEY} Ant")
        vc.draw_pts(ax, x, y,
                    color=vc.COL.get("Ant", "#CC79A7"),
                    marker=vc.MARK.get("Ant", "^"),
                    label=vc.LABEL.get("Ant", "Antonangeli et al."), key="Ant")

    # --- Katahara et al. (workbook points) ---
    if vc.visible("Kat") and has_kat:
        vc.draw_pts(ax, pk, ck,
                    color=vc.COL.get("Kat", "#56B4E9"),
                    marker=vc.MARK.get("Kat", "v"),
                    label=vc.LABEL.get("Kat", "Katahara et al."), key="Kat")

    ax.set_ylabel(vc.ylabel_for(KEY, PANELS[0][1]),
                  fontsize=vc.font_pt("label", 12) * vc.AXIS_FONT_SCALE)
    ax.set_xlabel("Pressure (GPa)", fontsize=vc.font_pt("label", 12) * vc.AXIS_FONT_SCALE)
    ax.tick_params(axis="both", labelsize=vc.font_pt("tick", 10) * vc.AXIS_FONT_SCALE)
    ax.tick_params(axis="both", which="both", direction="in",
                   top=True, right=True)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax.xaxis.set_minor_locator(AutoMinorLocator(2))
    ax.yaxis.set_minor_locator(AutoMinorLocator(2))
    ax.set_xlim(0, P_MAX)
    ax.margins(y=0.08)

    vc.apply_ylim(ax, KEY)              # GUI-set y bounds (blank => auto)
    vc.apply_xlim(ax)                   # GUI-set x bounds (blank => 0-85)

    vc.draw_legends(fig, [ax], vc.font_pt("legend", 10),
                    default_loc="center left")
    vc.place_panel_label(fig, ax, vc.font_pt("panel", 12))

    out = vc.output_path("C44_extrapolation.png")
    vc.save_figure(fig, out)
    vc.save_figure(fig, os.path.splitext(out)[0] + ".pdf")
    print(f"C44 extrapolation (zero crossings, GPa: {', '.join(crossings) or 'none'}) -> {out}")
    if show:
        plt.show()
    return fig


if __name__ == "__main__":
    main()
