"""
Shared helpers for the vanadium elastic-property plots.

Data source is VCIJplotdata.xlsx, sheet "All", which holds three datasets in
side-by-side blocks (header on row 0):

  CK block   : P EXP + C11/C12/C44/C'/Anisotropy/GV/GR/GH/K  (Cook's method, 22 pts)
  ncrt block : ncrt P + ncrt C11 ... ncrt K                  (shared error bars)
  poly block : Ppoly, ncrt Ppoly, Kpoly, ncrt Kpoly,
               Gpoly, ncrt Gpoly                             (aggregate, 19 pts)
  FS block   : P FS  + C11/C12/... /K                        (finite strain, 22 pts)

CK and FS have their OWN pressure arrays but SHARE the single ncrt uncertainty
block (the uncertainties are identical for the two derivations).  The poly
columns carry their own single pressure (Ppoly) and their own uncertainties.

This module only loads data and provides the broken-axis machinery; the
plot_*.py scripts do the drawing.
Style note: axes are never made bold unless explicitly requested.
"""
import os
import re
import numpy as np
import pandas as pd
from matplotlib.text import Annotation

# ----------------------------------------------------------------------
# Data location.  Override with the VPLOT_XLSX env var if the file moves.
#
# VCIJplotdata.xlsx is the *final* plot-data workbook: the paper figures are
# drawn only from here.  Day-to-day fitting happens in V_Cij_current_Oct.xlsx
# (see tools/), and results are pasted across once they are settled.  It lives
# outside the repo, so the default is relative to the home directory rather
# than hardcoding a user name.
# ----------------------------------------------------------------------
DEFAULT_XLSX = os.environ.get(
    "VPLOT_XLSX",
    os.path.join(os.path.expanduser("~"), "Downloads", "VCIJplotdata.xlsx"),
)
ALL_SHEET = "All"

# ----------------------------------------------------------------------
# Colour palette - series are distinguished by DATASET (CK vs FS vs poly),
# not by quantity, because each panel now overlays the two derivations.
#
# Default is the Okabe-Ito colour-blind-safe set.  Saturated red-on-blue is
# deliberately avoided: it causes chromostereopsis (a false 3-D "float"
# where the red and blue markers overlap).  The GUI can override COL live
# from PALETTES below or from any custom hex / matplotlib colour name.
# ----------------------------------------------------------------------
COL = {
    "CK":   "#0072B2",   # blue   - this work (Cook's-method lengths)
    "FS":   "#E69F00",   # orange - 3rd-order finite-strain fit to CK
    "4O":   "#D55E00",   # vermillion - 4th-order finite-strain fit (C44 only)
    "Tay":  "#000000",   # black  - Taylor quadratic C44(P) (extrapolation fig.)
    "Kat3O": "#56B4E9",  # sky blue - Katahara 3rd-order FS extrap. (matches Kat)
    "poly": "#009E73",   # green  - polycrystalline aggregate (Kpoly / Gpoly)
    "vv0":  "#0072B2",   # blue   - measured V/V0 compression points (this work)
    "ding": "#000000",   # black  - Ding et al. 2007 BM3 reference curve (a line)
}

# marker per dataset (shape is a second, redundant cue - helps in greyscale
# and for viewers who can't separate the hues).  The fits (FS, 4O) and "ding"
# default to lines so they are drawn as curves, not scattered points.
MARK = {"CK": "o", "FS": "-", "4O": "--", "Tay": "-.", "Kat3O": ":",
        "poly": "D", "vv0": "o", "ding": "-"}

# ----------------------------------------------------------------------
# Editable legend names per dataset.  These are the "base" tags the GUI lets
# the user rename; the plot scripts prepend the quantity where needed
# (e.g. the moduli panels build "K CK", "GVRH CK", "K PC", "G PC").  The
# tri-plot uses them verbatim.  The GUI writes chosen names into LABEL
# before each render, so renaming a series updates every legend.
# ----------------------------------------------------------------------
LABEL = {"CK": "This work", "FS": "3rd-order FS fit", "4O": "4th-order FS fit",
         "Tay": "Taylor ($C_{44}''$)", "Kat3O": "Katahara 3rd-order FS",
         "poly": "Gulick et al. 2025", "vv0": "This work", "ding": "Ding et al. 2007"}

# ----------------------------------------------------------------------
# Literature / comparison series - AUTO-DISCOVERED from the workbook.
#
# Every comparison source follows the same header convention as CK / FS: a
# pressure column "P <tag>" plus quantity columns "<C11|C12|C44|...> <tag>".
# discover_series() (called by load_all_data on every read) scans the sheet,
# finds each such <tag> that is not one of the core blocks, and registers it
# here with an auto-assigned colour + marker.  So adding a whole new dataset
# needs NO code change: just paste its columns into the "All" sheet with a new
# tag and it appears on every figure and in the GUI.
#
# A panel/quantity is drawn only where that source's column exists and has
# data, so a source that reports only some constants (e.g. C11 + C44 but no
# C12) simply skips the missing ones.  Markers only, no error bars.
#
# LIT_SERIES is filled at load time; each entry is {"xcol", "suffix"}.
# ----------------------------------------------------------------------
LIT_SERIES = {}

# Tags that are NOT comparison sources: the core CK / FS pressure columns
# ("P EXP" -> CK, "P FS" -> FS).  poly / ncrt blocks use their own non-
# "P <tag>" column names and so are never picked up as sources.
_RESERVED_TAGS = {"EXP", "FS"}

# Optional pretty legend names per tag; any tag not listed falls back to the
# raw tag (and is still editable live in the GUI).  Add a line here to give a
# source a nicer default legend name.
LIT_LABELS = {
    "Ant": "Antonangeli et al.",
    "Kat": "Katahara et al.",
}

# Colours + markers handed out (in column order) to auto-discovered sources.
# Chosen to avoid the core CK/FS/poly hues and the saturated red+blue pairing;
# the GUI can still override any of them per source.
_LIT_COLOR_CYCLE = ["#CC79A7", "#56B4E9", "#F0E442", "#D55E00", "#661100",
                    "#332288", "#117733", "#999999", "#000000"]
_LIT_MARKER_CYCLE = ["^", "v", "P", "X", "*", "p", "h", "<", ">", "8"]


def discover_series(df):
    """Scan a loaded "All" DataFrame for comparison sources and register them.

    Finds every "P <tag>" column whose <tag> is not a core block, and adds a
    LIT_SERIES entry plus a default colour / marker / label / visibility for
    it.  Idempotent: existing keys (including GUI-edited styles) are never
    overwritten, so it is safe to call on every render.  Colours/markers are
    assigned in column order, so a given source keeps the same defaults run to
    run.  Returns the list of source tags found (in column order).
    """
    tags = []
    for col in df.columns:
        m = re.match(r"^P (.+)$", str(col).strip())
        if not m:
            continue
        tag = m.group(1).strip()
        if not tag or tag in _RESERVED_TAGS or tag in tags:
            continue
        tags.append(tag)

    for i, tag in enumerate(tags):
        LIT_SERIES[tag] = {"xcol": f"P {tag}", "suffix": tag}
        COL.setdefault(tag,   _LIT_COLOR_CYCLE[i % len(_LIT_COLOR_CYCLE)])
        MARK.setdefault(tag,  _LIT_MARKER_CYCLE[i % len(_LIT_MARKER_CYCLE)])
        LABEL.setdefault(tag, LIT_LABELS.get(tag, tag))
        SHOW.setdefault(tag,  True)
    return tags

# ----------------------------------------------------------------------
# Per-dataset visibility, toggled live by the GUI.  A series whose key maps
# to False is skipped entirely on the next render - no markers and no legend
# entry.  Keyed the same as COL / MARK / LABEL (CK / FS / poly + each
# literature tag); missing keys default to shown via the `visible` helper.
# ----------------------------------------------------------------------
SHOW = {"CK": True, "FS": True, "poly": True,   # sources added by discover_series
        "vv0": True, "ding": True}              # V/V0 figure series


def visible(key):
    """True if series `key` should be drawn (default True for unknown keys)."""
    return SHOW.get(key, True)

# ----------------------------------------------------------------------
# Per-series draw order (z-order), set live by the GUI.  HIGHER draws on
# top; series that share a value fall back to draw order (later = on top).
# Keyed the same as COL / MARK / LABEL (CK / FS / poly / vv0 / ding + each
# literature tag).  A missing key falls back to DEFAULT_ZORDER via
# zorder_for(), so the stack is unchanged until the user picks a layer.
# The plot scripts pass the series key to draw_pts, which looks it up here.
# ----------------------------------------------------------------------
DEFAULT_ZORDER = 4
ZORDER = {}


def zorder_for(key):
    """Draw z-order for series `key` (higher = on top); default if unset."""
    try:
        return int(ZORDER.get(key, DEFAULT_ZORDER))
    except (TypeError, ValueError):
        return DEFAULT_ZORDER

# ----------------------------------------------------------------------
# Single-quantity registry for the "Single element" figure.  Maps a quantity
# key to (default y-axis label, poly value col or None, poly ncrt col or None).
# For every quantity the CK/FS columns are "<key> CK" / "<key> FS" and the
# shared vertical uncertainty is "ncrt <key>" (used where that column exists).
# Only K and GH have a polycrystalline overlay (Kpoly / Gpoly); the rest set
# the poly columns to None so plot_single skips that series for them.
# SINGLE holds the quantity the single-element plot should draw; the GUI sets
# it live before each render.
# ----------------------------------------------------------------------
SINGLE = "C11"

QUANTITIES = {
    "C11":        ("$C_{11}$ (GPa)",             None,    None),
    "C12":        ("$C_{12}$ (GPa)",             None,    None),
    "C44":        ("$C_{44}$ (GPa)",             None,    None),
    "C'":         ("$C'$ (GPa)",                 None,    None),
    "Anisotropy": ("Anisotropy $A$",            None,    None),
    "GV":         ("Shear modulus $G_V$ (GPa)", None,    None),
    "GR":         ("Shear modulus $G_R$ (GPa)", None,    None),
    "GH":         ("Shear modulus $G_H$ (GPa)", "Gpoly", "ncrt Gpoly"),
    "K":          ("Bulk modulus $K$ (GPa)",    "Kpoly", "ncrt Kpoly"),
}

# ----------------------------------------------------------------------
# Ready-made colour-blind-friendly palettes (CK, FS, poly).  All chosen to
# avoid the saturated red+blue pairing.  The GUI exposes these by name.
# ----------------------------------------------------------------------
PALETTES = {
    "Okabe-Ito (CB-safe)":  {"CK": "#0072B2", "FS": "#E69F00", "poly": "#009E73"},
    "Tol bright (CB-safe)": {"CK": "#4477AA", "FS": "#228833", "poly": "#AA3377"},
    "MATLAB":               {"CK": "#0072BD", "FS": "#D95319", "poly": "#77AC30"},
    "Viridis":              {"CK": "#3B528B", "FS": "#21908C", "poly": "#5DC863"},
    "High contrast":        {"CK": "#000000", "FS": "#E69F00", "poly": "#56B4E9"},
}

# ----------------------------------------------------------------------
# Error-bar visibility, toggled live by the GUI.  When off, that whole
# family of error bars is dropped from every series on the next render.
# These two gate the MARKER (scatter) series only; line-drawn series use
# LINE_UNC below so a fit line's uncertainty is controlled independently
# (you can keep error bars on the measured points and still show the fit
# line clean, or as a shaded band).
# ----------------------------------------------------------------------
SHOW_YERR = True    # vertical   (y) error bars on marker series
SHOW_XERR = True    # horizontal (x) error bars on marker series

# How a LINE-drawn series (marker set to "-", "--", ":", "-.") shows its
# uncertainty, set live by the GUI.  Independent of SHOW_YERR / SHOW_XERR
# (those stay for the marker series), because a finite-strain fit line is
# not a set of measured points:
#   "none" : just the line, no uncertainty drawn
#   "bars" : error-bar caps at each underlying point (y and x where present)
#   "band" : a shaded vertical envelope (y +/- yerr) behind the line
# The measurement sigma is the shared ncrt block (identical for CK and FS),
# so a band on the FS line and error bars on the CK points show the SAME
# numbers - usually you want one or the other, not both.
LINE_UNC = "band"

# ----------------------------------------------------------------------
# Axis limits, set live by the GUI.  None on either end => autoscale that
# end (so you can pin just a floor or just a ceiling and let the other
# side breathe).
#   XLIM : the shared pressure (x) axis for the whole figure -> [lo, hi]
#   YLIM : per-panel y limits, keyed by panel key (C11, K, ...) -> [lo, hi]
# The plot scripts call apply_xlim / apply_ylim after drawing.
# ----------------------------------------------------------------------
XLIM = [None, None]
YLIM = {}

# ----------------------------------------------------------------------
# Per-panel y-axis label overrides, set live by the GUI.  Keyed by panel key
# (C11, K, ...) -> label string.  A blank / missing entry falls back to the
# plot module's own default label, so the GUI can let you trim
# "Shear modulus $G_H$ (GPa)" down to just "GH".  The plot scripts pass the
# default through ylabel_for() when calling set_ylabel.
# ----------------------------------------------------------------------
YLABEL = {}

# ----------------------------------------------------------------------
# Legend placement, set live by the GUI.
#   LEGEND_XY   : (x, y) anchor in axes fraction for the legend's upper-left
#                 corner, or None => let matplotlib auto-place it ("best" /
#                 the module's own default corner).  The GUI fills this in
#                 when you type coordinates OR drag the legend on the canvas.
#   LEGEND_NCOL : number of legend columns, or None => each plot's own default.
# The plot scripts draw the combined legend through place_legend() below.
# ----------------------------------------------------------------------
LEGEND_XY = None
LEGEND_NCOL = None
LEGEND_SHOW = True

# ----------------------------------------------------------------------
# Font-size multipliers, set live by the GUI.  Each scales the plot modules'
# base font sizes (which already carry the figure-size SCALE), so the user can
# enlarge / shrink text without touching the figure dimensions:
#   LEGEND_FONT_SCALE : applied inside place_legend() to the legend fontsize.
#   AXIS_FONT_SCALE   : applied to the x/y axis labels AND the tick-label
#                       sizes in every plot module.
# 1.0 = each plot's original size.
# ----------------------------------------------------------------------
LEGEND_FONT_SCALE = 1.0
AXIS_FONT_SCALE = 1.0


def place_legend(ax, handles, labels, fontsize, *,
                 default_ncol=1, default_loc="best"):
    """Draw the combined legend on `ax`, honouring the GUI's column count and
    position, and make it draggable so it can be moved with the mouse.

    LEGEND_XY None  => matplotlib's automatic placement (default_loc).
    LEGEND_XY (x,y) => pin the legend's upper-left corner there (axes fraction).
    LEGEND_NCOL None => default_ncol (each plot's own preferred column count).

    Returns the Legend so the GUI can read back a dragged position.
    """
    if not LEGEND_SHOW:
        return None
    fontsize = fontsize * LEGEND_FONT_SCALE   # GUI legend font-size multiplier
    ncol = max(1, int(LEGEND_NCOL if LEGEND_NCOL else default_ncol))
    if LEGEND_XY is not None:
        leg = ax.legend(handles, labels, fontsize=fontsize, frameon=False,
                        ncol=ncol, loc="upper left",
                        bbox_to_anchor=tuple(LEGEND_XY), borderaxespad=0.0)
    else:
        leg = ax.legend(handles, labels, fontsize=fontsize, frameon=False,
                        ncol=ncol, loc=default_loc)
    try:
        leg.set_draggable(True)
    except Exception:
        pass          # older matplotlib without draggable support
    return leg


# ----------------------------------------------------------------------
# Legend layout, set live by the GUI.  SHARED_KEYS are this work's series
# (data + both fits), which appear on every panel of the paper figure;
# everything else is a literature / comparison source.
#   LEGEND_MODE "panel"  : one combined legend on the top panel (the default).
#               "banner" : the shared series in ONE horizontal figure-level
#                          legend above the top panel; literature sources get
#                          a small legend in each panel they appear on.
#               "lit"    : no shared series at all, literature legend per
#                          panel only - for panels whose key is carried by the
#                          banner on another panel of the same figure.
# ----------------------------------------------------------------------
LEGEND_MODE = "panel"
SHARED_KEYS = ("CK", "FS", "4O", "Tay")


def _dedup(pairs):
    """Unique (handle, label) pairs by label, in first-seen order."""
    seen, out = set(), []
    for h, l in pairs:
        if l not in seen:
            seen.add(l)
            out.append((h, l))
    return out


def place_banner(fig, ax, handles, labels, fontsize):
    """Horizontal, frameless figure-level legend centred just above `ax`.

    Anchored in `ax`'s coordinates so it follows the top panel when
    fit_to_size() moves the axes; one column per entry unless LEGEND_NCOL
    is set.
    """
    if not LEGEND_SHOW or not handles:
        return None
    ncol = max(1, int(LEGEND_NCOL if LEGEND_NCOL else len(handles)))
    return fig.legend(handles, labels, fontsize=fontsize * LEGEND_FONT_SCALE,
                      frameon=False, ncol=ncol, loc="lower center",
                      bbox_to_anchor=(0.5, 1.0), bbox_transform=ax.transAxes,
                      borderaxespad=0.3, columnspacing=1.2, handlelength=2.0)


def draw_legends(fig, axes, fontsize, *, default_ncol=1, default_loc="best"):
    """Draw the figure's legend(s) according to LEGEND_MODE.

    `axes` is the top-to-bottom panel list; the combined legend and the
    banner both sit on axes[0].
    """
    axes = list(axes)
    pairs = [hl for ax in axes for hl in zip(*ax.get_legend_handles_labels())]
    if LEGEND_MODE not in ("banner", "lit"):
        uniq = _dedup(pairs)
        if uniq:
            place_legend(axes[0], [h for h, _ in uniq], [l for _, l in uniq],
                         fontsize, default_ncol=default_ncol,
                         default_loc=default_loc)
        return

    shared = {LABEL.get(k) for k in SHARED_KEYS}
    for ax in axes:
        lit = [(h, l) for h, l in zip(*ax.get_legend_handles_labels())
               if l not in shared]
        if lit:
            place_legend(ax, [h for h, _ in lit], [l for _, l in lit],
                         fontsize, default_loc=default_loc)
    if LEGEND_MODE == "banner":
        uniq = _dedup((h, l) for h, l in pairs if l in shared)
        place_banner(fig, axes[0], [h for h, _ in uniq], [l for _, l in uniq],
                     fontsize)


# ----------------------------------------------------------------------
# Panel label ("(a)", "b", ...) for multi-panel paper figures, set live by
# the GUI.
#   PANEL_LABEL       : the text to draw; blank => no label.
#   PANEL_LABEL_POS   : "inside"  => top-left corner inside the top axes,
#                       "outside" => level with the top axes' top edge, flush
#                                    with the left edge of its y-axis label.
#   PANEL_LABEL_XY    : (x, y) in the top axes' fraction for the label's
#                       upper-left corner, or None => use PANEL_LABEL_POS.  The
#                       GUI fills this in when you type coordinates OR drag the
#                       label.  (Axes, not figure, fraction: savefig's
#                       bbox_inches="tight" remaps figure fraction to the
#                       cropped box, so the label would jump on export.)
#   PANEL_LABEL_SCALE : font-size multiplier (1.0 = axis-label size).
#   PANEL_LABEL_BOLD  : bold weight on/off.
# The plot scripts draw it through place_panel_label() below.
# ----------------------------------------------------------------------
PANEL_LABEL = ""
PANEL_LABEL_POS = "inside"
PANEL_LABEL_XY = None
PANEL_LABEL_SCALE = 1.0
PANEL_LABEL_BOLD = True
PANEL_LABEL_GID = "panel_label"   # lets the GUI find the artist for dragging


def place_panel_label(fig, ax, fontsize):
    """Draw the GUI's panel label on `fig`, anchored to the top axes `ax`.

    The label is a FIGURE-level artist (positioned in `ax`'s coordinates), so
    it draws above every panel and can be dragged onto any of them; a child
    of `ax` would be hidden under the panels drawn after it.

    Returns the (draggable) Annotation, or None when the label is blank.
    """
    text = PANEL_LABEL.strip()
    if not text:
        return None
    kw = dict(fontsize=fontsize * PANEL_LABEL_SCALE,
              fontweight="bold" if PANEL_LABEL_BOLD else "normal",
              ha="left", va="top", zorder=20, annotation_clip=False)
    if PANEL_LABEL_XY is not None:
        xy, coords = tuple(PANEL_LABEL_XY), ax.transAxes
    elif PANEL_LABEL_POS == "outside":
        # x from the y-label's own bbox (0 = its left edge), y from the axes
        xy, coords = (0.0, 1.0), (ax.yaxis.label, ax.transAxes)
    else:
        xy, coords = (0.03, 0.97), ax.transAxes
    ann = Annotation(text, xy=xy, xycoords=coords, **kw)
    fig.add_artist(ann)
    ann.anchor_ax = ax            # the GUI converts drags into this axes' fraction
    ann.set_gid(PANEL_LABEL_GID)
    try:
        ann.draggable(True)
    except Exception:
        pass          # older matplotlib without draggable support
    return ann


# ----------------------------------------------------------------------
# Output resolution and figure size, set live by the GUI.
#   DPI     : dots-per-inch used for every savefig (disk + GUI "Save").
#   FIGSIZE : (width_in, height_in) override, or None to let each plot
#             module use its own default size.  The GUI takes centimetres
#             and converts with CM_PER_IN before storing here.
# ----------------------------------------------------------------------
DPI = 600
FIGSIZE = None
CM_PER_IN = 2.54

# Text / marker scale factor.  1.0 at a module's default figure size; shrinks
# with the figure so fonts and markers stay proportional when the GUI resizes
# it.  Each plot's main() sets this via set_scale() before drawing.
SCALE = 1.0


def figsize_in(default):
    """Return the GUI-chosen figure size (inches), or the module default."""
    return FIGSIZE if FIGSIZE else default


# ----------------------------------------------------------------------
# Physical Review B figure-size presets (inches).
#   Single-column text width : 3.375 in  (8.6 cm)
#   Double-column text width : 7.0   in  (17.8 cm)
#   Max figure height        : ~8.5 in   (leaves room for the caption on a
#                                          full page; the hard page limit is
#                                          ~9.25 in).
# Single-panel heights follow a ~1.35:1 aspect (single-column) and a near
# golden-ratio ~1.75:1 (double-column).  Stacked panels sharing one x-axis
# get ~2.3 in per panel plus 0.7 in for the shared bottom axis label.
# ----------------------------------------------------------------------
PRB_SINGLE_COL_IN = 3.375
PRB_DOUBLE_COL_IN = 7.0
PRB_MAX_HEIGHT_IN = 8.5


def prb_single(height=2.5):
    """PRB single-column size (inches): 3.375 wide x `height` tall."""
    return (PRB_SINGLE_COL_IN, height)


def prb_double(height=4.0):
    """PRB double-column size (inches): 7.0 wide x `height` tall."""
    return (PRB_DOUBLE_COL_IN, height)


def prb_stacked(n_panels, double=True):
    """PRB size for `n_panels` stacked panels sharing an x-axis (inches).

    Height ~= 2.3 in per panel + 0.7 in for the shared bottom axis label,
    clamped to PRB_MAX_HEIGHT_IN so it never overruns the page.
    """
    width = PRB_DOUBLE_COL_IN if double else PRB_SINGLE_COL_IN
    height = min(2.3 * max(1, int(n_panels)) + 0.7, PRB_MAX_HEIGHT_IN)
    return (width, height)


# ----------------------------------------------------------------------
# Journal (fixed-point) sizing.  Once a figure size is set (FIGSIZE, e.g. a
# PRB preset) text is drawn at these ABSOLUTE point sizes instead of scaling
# with the figure, and markers / lines / caps use the one FIXED_SCALE.  So
# every exported figure carries the same type and marker size, however tall
# or busy it is (scaling made a 3.375 in single panel ~4.9 pt but the
# triplot ~6.4 pt).  AXIS_FONT_SCALE / LEGEND_FONT_SCALE still multiply on
# top.  With no size set, each module's own default size and proportional
# scaling apply, as before.
#   PAD_IN : whitespace (inches) kept around the content on export.
# ----------------------------------------------------------------------
FONT_PT = {"label": 9.0, "tick": 8.0, "legend": 7.5, "panel": 9.0}
FIXED_SCALE = 0.6
PAD_IN = 0.02


def font_pt(role, base):
    """Font size for `role` (label / tick / legend / panel).

    Fixed journal points from FONT_PT when a figure size is set, else the
    module's `base` size times the current SCALE.
    """
    return FONT_PT[role] if FIGSIZE else base * SCALE


def set_scale(default):
    """Set & return the text/marker scale for the current figure size.

    The factor is the geometric mean of the width and height ratios relative
    to `default`, so a figure half as wide and half as tall scales text to
    half size (not a quarter).  Returns 1.0 when no size override is set, and
    FIXED_SCALE (identical for every figure) when one is.
    """
    global SCALE
    if FIGSIZE:
        SCALE = FIXED_SCALE
        return SCALE
    w, h = figsize_in(default)
    dw, dh = default
    SCALE = ((w / dw) * (h / dh)) ** 0.5
    return SCALE


def fit_to_size(fig, pad=PAD_IN):
    """Spread the axes so the drawn content (tick labels, axis labels, legend,
    panel label) fills the figure to within `pad` inches on every side.

    savefig(bbox_inches="tight") would instead CROP the empty margins, so a
    3.375 in PRB canvas came out ~3.1 in wide.  Fitting the axes keeps the
    exported file at exactly FIGSIZE.  Two passes, because widening the axes
    can change the tick labels.
    """
    W, H = fig.get_size_inches()
    renderer = fig.canvas.get_renderer()
    for _ in range(2):
        bb = fig.get_tightbbox(renderer)            # inches
        sp = fig.subplotpars
        left = sp.left + (pad - bb.x0) / W
        right = sp.right + (W - pad - bb.x1) / W
        bottom = sp.bottom + (pad - bb.y0) / H
        top = sp.top + (H - pad - bb.y1) / H
        if not (0 <= left < right <= 1 and 0 <= bottom < top <= 1):
            return                                  # content can't fit; leave as is
        fig.subplots_adjust(left=left, right=right, bottom=bottom, top=top)


def save_figure(fig, path, dpi=None):
    """Save `fig`: at exactly FIGSIZE when a size is set, else tight-cropped."""
    dpi = dpi or DPI
    if FIGSIZE:
        fit_to_size(fig)
        fig.savefig(path, dpi=dpi)
    else:
        fig.savefig(path, dpi=dpi, bbox_inches="tight", pad_inches=PAD_IN)


def apply_xlim(ax):
    """Apply the shared x (pressure) limits, if either end is set."""
    lo, hi = XLIM
    if lo is not None or hi is not None:
        ax.set_xlim(left=lo, right=hi)


def ylabel_for(key, default):
    """Return the GUI-set y-axis label for panel `key`, or `default`.

    A blank / unset override means "leave the module's default label", so the
    plot scripts can call ax.set_ylabel(ylabel_for(key, default_label)).
    """
    lab = YLABEL.get(key)
    return lab if lab else default


def apply_ylim(ax, key):
    """Apply the y limits for panel `key`, if set for that panel."""
    lim = YLIM.get(key)
    if not lim:
        return
    lo, hi = lim
    if lo is not None or hi is not None:
        ax.set_ylim(bottom=lo, top=hi)


def load_all_data(path=None):
    """Return the whole "All" sheet as an all-numeric DataFrame.

    Every column is coerced to float; the blank spacer columns and any
    trailing text rows become NaN and are simply skipped when plotting.
    Blocks of different length (poly has 19 rows vs 22) coexist happily -
    the short columns just carry NaN in the extra rows.
    """
    path = path or DEFAULT_XLSX
    df = pd.read_excel(path, sheet_name=ALL_SHEET, header=0)
    for c in df.columns:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    discover_series(df)          # register any "P <tag>" comparison sources
    return df


# Sheet holding the per-point uncertainty propagation (length -> V, density,
# velocities, Cij).  The V/V0 error bars are read from its 'v/v0 ncrt' column,
# which the workbook computes as 3 L^2 sigma_L / V0 from the length uncertainty
# 'L uncert' (sigma_L ~ 1 um on the 0.704 mm sample).  We only READ this sheet,
# never write it, so its formulas / charts stay intact.
UNC_SHEET = "uncertainty calcs"


def load_vv0(path=None):
    """Return (P, vv0, sig_vv0, sigP) numpy arrays for the compression curve.

    P and V/V0 come from the "All" sheet ("P EXP" / "V/V0").  The vertical
    uncertainty sig_vv0 is the length-propagated "v/v0 ncrt" from the
    "uncertainty calcs" sheet, matched to each pressure; sigP is the shared
    "ncrt P".  If the uncertainty sheet or its column is missing, sig_vv0 is
    returned as None so the points are still drawn (without y error bars).
    """
    path = path or DEFAULT_XLSX
    allv = pd.read_excel(path, sheet_name=ALL_SHEET, header=0)
    P = pd.to_numeric(allv.get("P EXP"), errors="coerce")
    V = pd.to_numeric(allv.get("V/V0"), errors="coerce")
    sP = pd.to_numeric(allv.get("ncrt P"), errors="coerce") if "ncrt P" in allv else None

    m = P.notna() & V.notna()
    P, V = P[m].to_numpy(float), V[m].to_numpy(float)
    sP = sP[m].to_numpy(float) if sP is not None else None

    # map pressure -> propagated sigma(V/V0) from the uncertainty sheet
    ncrt = _vv0_ncrt_map(path)
    if ncrt:
        sig = np.array([ncrt.get(round(p, 4), np.nan) for p in P], float)
        if not np.isfinite(sig).any():
            sig = None
    else:
        sig = None
    return P, V, sig, sP


def _vv0_ncrt_map(path):
    """{round(P,4): sigma_vv0} from the uncertainty sheet, or {} if unavailable.

    Restricts to the compression block (0.5 <= V/v0 <= 1.001) so an unrelated
    reuse of the same columns lower in the sheet is excluded, and pairs each
    row with its pressure from the first "V100 Pressure" column.
    """
    try:
        d = pd.read_excel(path, sheet_name=UNC_SHEET, header=0)
    except Exception:
        return {}

    def find(name):
        for c in d.columns:
            if str(c).strip().lower() == name:
                return c
        return None

    pcol, vcol, ecol = find("v100 pressure"), find("v/v0"), find("v/v0 ncrt")
    if not (pcol and vcol and ecol):
        return {}
    Pn = pd.to_numeric(d[pcol], errors="coerce")
    Vn = pd.to_numeric(d[vcol], errors="coerce")
    En = pd.to_numeric(d[ecol], errors="coerce")
    ok = Pn.notna() & Vn.between(0.5, 1.001) & En.notna()
    return {round(p, 4): e for p, e in zip(Pn[ok], En[ok])}


def series_xy(df, xcol, ycol, yerrcol=None, xerrcol=None):
    """Pull (x, y, yerr, xerr) numpy arrays for one series, NaN-masked.

    Rows where x or y is not finite are dropped from every returned array so
    the error-bar lengths always line up with the plotted points.
    """
    x = df[xcol].to_numpy(dtype=float)
    y = df[ycol].to_numpy(dtype=float)
    m = np.isfinite(x) & np.isfinite(y)
    ye = df[yerrcol].to_numpy(dtype=float)[m] if yerrcol else None
    xe = df[xerrcol].to_numpy(dtype=float)[m] if xerrcol else None
    return x[m], y[m], ye, xe


# matplotlib line-style codes.  When one of these is passed to draw_pts as the
# `marker`, the series is drawn as a connecting line (no point markers) instead
# of scattered points - handy for smooth literature curves such as Katahara.
# The GUI exposes these alongside the marker shapes in its style dropdown.
LINE_STYLES = {"-", "--", ":", "-."}


def draw_pts(ax, x, y, yerr=None, xerr=None, *, color, marker="o", label=None,
             key=None):
    """Draw one series as markers, OR as a connecting line.

    If `marker` is a matplotlib line-style code ("-", "--", ":", "-.") the
    series is drawn as a line with no point markers (points are sorted by x so
    the line reads left-to-right); otherwise it is drawn as markers with no
    connecting line.  Markers carry no edge.

    Uncertainty display differs by draw type:
      * markers - SHOW_YERR / SHOW_XERR gate the vertical / horizontal caps.
      * lines   - LINE_UNC picks "none" (bare line), "bars" (caps at each
        underlying point) or "band" (a shaded y +/- yerr envelope), so a fit
        line is controlled independently of the measured points' error bars.

    `key` is the series key (CK / FS / vv0 / ...).  Its GUI-chosen z-order
    (higher = drawn on top) is looked up via zorder_for(); pass None to keep
    the default depth.
    """
    z = zorder_for(key)

    if marker in LINE_STYLES:
        order = np.argsort(x)               # a line must read left-to-right
        x, y = x[order], y[order]
        ye = yerr[order] if yerr is not None else None
        xe = xerr[order] if xerr is not None else None

        mode = LINE_UNC if LINE_UNC in ("none", "bars", "band") else "none"

        # shaded vertical band (behind the line) when asked for and we have a
        # vertical sigma to draw; a half-step below the line's z-order so the
        # line always sits on top of its own envelope.
        if mode == "band" and ye is not None:
            ax.fill_between(x, y - ye, y + ye, color=color, alpha=0.20,
                            linewidth=0, zorder=z - 0.5)

        # error-bar caps along the line only in "bars" mode
        bar_ye = ye if mode == "bars" else None
        bar_xe = xe if mode == "bars" else None
        ax.errorbar(
            x, y, yerr=bar_ye, xerr=bar_xe,
            fmt=marker, color=color,
            linewidth=1.8 * SCALE, capsize=4 * SCALE, elinewidth=1.2 * SCALE,
            capthick=1.2 * SCALE, zorder=z, label=label,
        )
        return

    ye = yerr if SHOW_YERR else None
    xe = xerr if SHOW_XERR else None
    _, caplines, _ = ax.errorbar(
        x, y, yerr=ye, xerr=xe,
        fmt=marker, color=color,
        markersize=6 * SCALE, capsize=4 * SCALE, elinewidth=1.2 * SCALE,
        markeredgewidth=0, zorder=z, label=label,
    )
    # markeredgewidth=0 (which keeps the point markers edgeless) ALSO zeroes
    # the cap thickness - matplotlib drives both from the same property - so
    # the caps render as invisible hairlines and each bar looks like a bare
    # "|".  Give the caps their own thickness back so they show the flat
    # top/bottom parts (the usual "T"-shaped error bar).
    for cap in caplines:
        cap.set_markeredgewidth(1.2 * SCALE)


def add_break_marks(ax_top, ax_bot, d=0.015, lw=1.0):
    """Draw the diagonal break marks between two vertically-stacked axes."""
    kw = dict(transform=ax_top.transAxes, color="k", clip_on=False, lw=lw)
    ax_top.plot((-d, +d), (-d, +d), **kw)
    ax_top.plot((1 - d, 1 + d), (-d, +d), **kw)
    kw.update(transform=ax_bot.transAxes)
    ax_bot.plot((-d, +d), (1 - d, 1 + d), **kw)
    ax_bot.plot((1 - d, 1 + d), (1 - d, 1 + d), **kw)


def exterminate_ticks(axes):
    """The tick & spine exterminator - MUST be called last.

    `axes` is the top-to-bottom list of stacked panels.  Removes the interior
    spines/ticks so the stack reads as one broken axis: only the very top panel
    keeps its top spine, only the bottom panel keeps its bottom spine + labels.
    """
    # y ticks point inward on both sides of every panel
    for ax in axes:
        ax.tick_params(axis="y", which="both", direction="in", left=True, right=True)

    bot = axes[-1]

    # hide the shared boundary between each stacked pair
    for ax in axes[:-1]:
        ax.spines["bottom"].set_visible(False)
    for ax in axes[1:]:
        ax.spines["top"].set_visible(False)

    # pressure (x) hash marks + labels live ONLY on the bottom panel's bottom
    # axis - no x ticks on any panel top (that is what put stray marks in the
    # gap between the top and middle panels).
    for ax in axes:
        ax.tick_params(axis="x", which="both", direction="in",
                       top=False, bottom=False, labelbottom=False)
    bot.tick_params(axis="x", which="both", direction="in",
                    bottom=True, labelbottom=True)


def output_path(name):
    """Absolute path in the repo-level figures/ folder for a saved figure."""
    here = os.path.dirname(os.path.abspath(__file__))     # apps/vplot
    figs = os.path.join(here, os.pardir, os.pardir, "figures")
    figs = os.path.abspath(figs)
    os.makedirs(figs, exist_ok=True)
    return os.path.join(figs, name)
