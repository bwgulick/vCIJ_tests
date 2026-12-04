"""
peo_amplitude.py - echo amplitudes across frequency for a PEO / HPCAT sweep.

Uses the same records, gate and tone-burst convolution as Baosheng_PEO's HPCAT
sweep (it imports the GUI's loader and Baosheng_PEO.convolve_record), so the
amplitudes belong to exactly the signal the travel times came from.

At every frequency the record is convolved with the burst and, in the gate:
  A1    envelope peak of the first (reference) echo: the gate n1..n2
  A2    envelope peak of the second echo: the gate moved by the hand delay
        (the peak of |analytic signal|.  When the burst is at least as long
        as the echo this equals the echo's spectral amplitude |E(f)|; on a
        synthetic 30 ns echo it agrees to 1-2% at 35-55 MHz.  The RMS in the
        gate, also written to the CSV, is biased by the burst length: a
        fixed-cycle burst is longer at low f and fills more of the gate, up
        to ~40% across 28-70 MHz.)
  A2/A1 in dB (includes the reflection/transmission at the interfaces, so it
        is not the attenuation by itself)
  NCC   normalised cross-correlation of the two echoes at the HPCAT
        centre-line time (+1 in phase, -1 out of phase).  |NCC| near 1 means
        the two echoes have the same shape at that frequency (a clean
        overlap); a dip marks frequencies where something else is mixed in.

Gate tracking: the burst is causal, so the convolved echo trails the raw echo
by about half the burst length, cycles / (2 f), which changes with frequency.
The gate was drawn on the trace convolved at the hand-overlap frequency, so at
each other frequency it is moved by the change in half-burst length to stay on
the echo (4 cycles: +31 ns at 28 MHz relative to 50 MHz).

As a check that does not depend on the burst, the FFT spectra of the raw
(unconvolved) echoes are taken in the same two windows (Tukey taper).  A
100 ns window resolves the spectrum to only ~10 MHz, so these curves are
smooth versions of the passband.

Input
  saved HPCAT sweep CSVs (they hold the source record, gate, cycles, hand
  overlap and centre line), or a folder of them:
      py apps/peo_amplitude.py "C:/.../HPCAT_way/120bar_ux_HPCAT_36-60MHz_2.csv"
      py apps/peo_amplitude.py "C:/.../HPCAT_way"
  or a raw record with the gate read off the GUI (us, on the convolved trace):
      py apps/peo_amplitude.py --raw 120bar_ux.csv --gate 17.1296 17.234
             --delay 0.1164 --f-hand 50 --cycles 4 --from 28 --to 70 --step 0.2
  --from/--to/--step also override the frequencies of a CSV sweep, e.g. to look
  at the amplitudes over a wider band than the travel times were fitted on.
  --raw-dir DIR looks for the source records in DIR when they have moved.

Records and sweep CSVs are only read.  Output (default figures/peo_amplitude/
in the repo, not in git; --out DIR to change):
  <name>_amplitude.csv / .png    one per sweep
  amplitude_summary.csv / .png   with several sweeps: the peak frequency of each
                                 echo and the normalised A2 curves overlaid
"""
from __future__ import annotations

import argparse
import csv
import glob
import math
import os
import re
import sys

import numpy as np
from scipy.signal import hilbert
from scipy.signal.windows import tukey

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, os.pardir))
sys.path.insert(0, HERE)
import Baosheng_PEO as peo  # noqa: E402  (loader and convolution of the GUI)

from matplotlib.figure import Figure  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

DEFAULT_OUT = os.path.join(REPO, "figures", "peo_amplitude")

# reference palette (dataviz skill): categorical slots and the blue ramp
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK2, GRID, AXIS = "#0b0b0b", "#52514e", "#e1e0d9", "#c3c2b7"
RAMP = ["#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#104281", "#0d366b"]
SEQ = LinearSegmentedColormap.from_list("blue_seq", RAMP)


# --------------------------------------------------------------------------- #
# Input
# --------------------------------------------------------------------------- #
def _after(row, key, cast=float):
    return cast(row[row.index(key) + 1])


def read_hpcat_csv(path):
    """The setup of a sweep saved by Baosheng_PEO's HPCAT window."""
    meta, rows, header = {}, [], None
    with open(path, newline="") as fh:
        for r in csv.reader(fh):
            if not r:
                continue
            if r[0].startswith("#"):
                meta[r[0][1:].strip()] = r[1:]
            elif r[0] == "freq_MHz":
                header = r
            elif header is not None:
                rows.append(r)
    if header is None or "source" not in meta or "gate_us" not in meta:
        raise ValueError(f"{path}: not an HPCAT sweep CSV")
    c0 = header.index("line+0_us")
    hand = meta["hand_overlap_us"]
    return dict(
        label=os.path.splitext(os.path.basename(path))[0],
        csv=path,
        source=meta["source"][0],
        n1=_after(meta["gate_us"], "n1"),
        n2=_after(meta["gate_us"], "n2"),
        cycles=float(meta["cycles"][0]),
        t_hand=float(hand[0]),
        f_hand=_after(hand, "at_MHz"),
        kind=_after(hand, "optima", str),
        tau0=float(meta["tau0_us"][0]) if "tau0_us" in meta else float("nan"),
        freqs=np.array([float(r[0]) for r in rows]),
        line0=np.array([float(r[c0]) if c0 < len(r) and r[c0] != "" else np.nan
                        for r in rows]),
    )


def load_record(path):
    """The GUI's loaders: .csv is the TDS 'new format', anything else SUNY."""
    if os.path.splitext(path)[1].lower() == ".csv":
        return peo.load_new_format(path)
    return peo.load_suny(path)


def find_source(path, raw_dir):
    if raw_dir:
        alt = os.path.join(raw_dir, os.path.basename(path.replace("\\", "/")))
        if os.path.isfile(alt):
            return alt
    if os.path.isfile(path):
        return path
    raise FileNotFoundError(f"source record not found: {path}"
                            + ("" if raw_dir else "  (use --raw-dir)"))


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
def n_burst(f_mhz, cycles, dt):
    """Samples in the tone burst, as Baosheng_PEO.tone_burst."""
    return math.floor(cycles / (f_mhz * 1e6 * dt)) + 1


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def _shifted(sig, i, s):
    """sig at positions i + s (s may be fractional; linear interpolation is
    plenty at 70+ samples per period)."""
    lo, hi = int(math.floor(i[0] + s)) - 1, int(math.ceil(i[-1] + s)) + 2
    j = np.arange(lo, hi)
    return np.interp(i + s, j, sig[j])


def peak(f, a):
    """Frequency of the maximum (parabolic between grid points) and the
    -6 dB edges (half amplitude), NaN where the curve doesn't cross."""
    k = int(np.nanargmax(a))
    fp = f[k]
    if 0 < k < len(a) - 1 and np.all(np.diff(f[k - 1:k + 2]) > 0):
        y0, y1, y2 = a[k - 1:k + 2]
        den = y0 - 2 * y1 + y2
        if den < 0:
            fp = f[k] + 0.5 * (y0 - y2) / den * (f[k + 1] - f[k])
    half = 0.5 * a[k]

    def edge(step):
        j = k + step
        while 0 <= j < len(a):
            if a[j] < half:                     # crossed between j - step and j
                jp = j - step
                return float(f[j] + (half - a[j]) * (f[jp] - f[j]) / (a[jp] - a[j]))
            j += step
        return float("nan")

    return float(fp), edge(-1), edge(+1)


def analyse(rec, setup):
    """Amplitudes at every frequency of the sweep.  setup: n1, n2 (samples,
    gate on the first echo), delay (samples), cycles, f_hand, freqs, line0."""
    dt, cyc = rec.dt, setup["cycles"]
    n1, n2, d = int(setup["n1"]), int(setup["n2"]), setup["delay"]
    di = int(round(d))
    nb_hand = n_burst(setup["f_hand"], cyc, dt)
    freqs = np.asarray(setup["freqs"], float)
    line0 = setup.get("line0")
    a1, a2, r1, r2, ncc, shift = (np.full(freqs.size, np.nan) for _ in range(6))
    pad = 500
    for k, f in enumerate(freqs):
        sig = peo.convolve_record(rec, f, cyc)
        g = int(round((n_burst(f, cyc, dt) - nb_hand) / 2))
        i = np.arange(n1 + g, n2 + g)
        x, y = sig[i], sig[i + di]
        lo = max(i[0] - pad, 1)
        env = np.abs(hilbert(sig[lo:i[-1] + di + pad]))
        a1[k], a2[k] = env[i - lo].max(), env[i + di - lo].max()
        r1[k], r2[k], shift[k] = _rms(x), _rms(y), g * dt * 1e9
        s = d
        if line0 is not None and k < len(line0) and np.isfinite(line0[k]):
            s = line0[k] / (dt * 1e6)
        ys = _shifted(sig, i.astype(float), s)
        ncc[k] = float(np.dot(x, ys) / math.sqrt(np.dot(x, x) * np.dot(ys, ys)))

    # raw spectra in the same windows, moved back by the hand burst's half length
    h = int(round(nb_hand / 2))
    i = np.arange(n1 - h, n2 - h)
    w = tukey(i.size, 0.25)
    nfft = 1 << 16
    spec_f = np.fft.rfftfreq(nfft, dt) / 1e6
    e1, e2 = rec.raw[i], rec.raw[i + di]
    s1 = np.abs(np.fft.rfft((e1 - e1.mean()) * w, nfft))
    s2 = np.abs(np.fft.rfft((e2 - e2.mean()) * w, nfft))
    return dict(freqs=freqs, a1=a1, a2=a2, rms1=r1, rms2=r2, ncc=ncc, gate_shift_ns=shift,
                spec_f=spec_f, s1=s1, s2=s2, raw_win=(i[0], i[-1], di),
                ratio_db=20 * np.log10(a2 / a1),
                raw1=np.interp(freqs, spec_f, s1), raw2=np.interp(freqs, spec_f, s2))


def _edge_note(fp, sm):
    """' (range edge)' when a peak sits on the first or last frequency
    searched: the true maximum is outside."""
    lo, hi = sm["peak_search_from"], sm["peak_search_to"]
    return " (range edge)" if np.isclose(fp, lo) or np.isclose(fp, hi) else ""


def burst_fits_above(setup):
    """Lowest frequency (MHz) at which the burst, cycles / f, is shorter than
    the echo spacing.  Below it the convolved echoes run into each other, so
    the amplitudes (and the overlap) there are not clean."""
    return setup["cycles"] / setup["t_hand"]


def summarise(r, setup):
    f = r["freqs"]
    ok = f >= burst_fits_above(setup)
    if ok.sum() < 3:
        ok = np.ones(f.size, bool)
    pa1, pa2 = peak(f[ok], r["a1"][ok]), peak(f[ok], r["a2"][ok])
    band = (r["spec_f"] > 5) & (r["spec_f"] < 150)
    sf = r["spec_f"][band]
    pr1, pr2 = peak(sf, r["s1"][band]), peak(sf, r["s2"][band])
    kh = int(np.argmin(np.abs(f - setup["f_hand"])))
    return dict(label=setup["label"], f_from=f.min(), f_to=f.max(), cycles=setup["cycles"],
                f_hand=setup["f_hand"], kind=setup.get("kind", ""),
                burst_fits_above_MHz=burst_fits_above(setup),
                peak_search_from=f[ok].min(), peak_search_to=f[ok].max(),
                fpeak_A1=pa1[0], fpeak_A2=pa2[0], A2_6dB_lo=pa2[1], A2_6dB_hi=pa2[2],
                fpeak_raw1=pr1[0], fpeak_raw2=pr2[0],
                ratio_dB_at_hand=r["ratio_db"][kh], absNCC_at_hand=abs(r["ncc"][kh]),
                tau0_us=setup.get("tau0", float("nan")), source=setup["source"])


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def _style(ax, title, pad=6):
    ax.set_title(title, loc="left", fontsize=10, color=INK, pad=pad)
    ax.grid(True, color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=8)


def _hand_line(ax, f_hand):
    ax.axvline(f_hand, color=INK2, lw=0.8, ls=":")


def _burst_shade(ax, setup, f, label=False):
    """Hatch the frequencies where the burst is longer than the echo spacing."""
    fl = burst_fits_above(setup)
    lo = ax.get_xlim()[0]
    if fl > lo:
        ax.axvspan(lo, fl, facecolor="none", edgecolor=AXIS, hatch="///", lw=0,
                   label="burst longer than echo spacing" if label else None)
        ax.set_xlim(left=lo)


def write_csv(path, r):
    cols = ["freq_MHz", "A1_envelope", "A2_envelope", "A2_over_A1_dB", "NCC_at_centre_line",
            "A1_rms_in_gate", "A2_rms_in_gate", "gate_shift_ns",
            "raw_spec_echo1", "raw_spec_echo2", "raw_ratio_dB"]
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for k in range(r["freqs"].size):
            w.writerow([r["freqs"][k], r["a1"][k], r["a2"][k], r["ratio_db"][k], r["ncc"][k],
                        r["rms1"][k], r["rms2"][k], r["gate_shift_ns"][k], r["raw1"][k], r["raw2"][k],
                        20 * math.log10(r["raw2"][k] / r["raw1"][k])])


def plot_sweep(path, rec, r, setup, sm):
    f = r["freqs"]
    us = rec.dt * 1e6
    fig = Figure(figsize=(12, 10.5), facecolor="#fcfcfb")
    gs = fig.add_gridspec(3, 2, height_ratios=[0.8, 1, 1], hspace=0.5, wspace=0.18,
                          left=0.06, right=0.97, top=0.92, bottom=0.06)
    fig.suptitle(f"{setup['label']}   ({os.path.basename(setup['source'])}, "
                 f"{setup['cycles']:g} cycles, hand overlap at {setup['f_hand']:g} MHz)",
                 x=0.06, ha="left", fontsize=11, color=INK)

    # windows on the raw record
    ax = fig.add_subplot(gs[0, :])
    i0, i1, di = r["raw_win"]
    lo, hi = i0 - (i1 - i0) // 2, i1 + di + (i1 - i0) // 2
    j = np.arange(max(lo, 1), min(hi, rec.count))
    ax.plot(j * us, rec.raw[j], color=INK2, lw=0.8)
    for a, b, c, name in ((i0, i1, BLUE, "echo 1 window"), (i0 + di, i1 + di, ORANGE, "echo 2 window")):
        ax.axvspan(a * us, b * us, color=c, alpha=0.15, lw=0, label=name)
    ax.set_xlabel("time (us, sample x dt as in the GUI)", fontsize=9, color=INK2)
    ax.legend(fontsize=8, frameon=False, loc="upper right")
    _style(ax, "Raw record: the gate on each echo (shown at the raw-echo position; "
               "the convolved gate trails it by half a burst)")

    # amplitudes
    ax = fig.add_subplot(gs[1, 0])
    # the envelope peak and the FFT are both |sum e(t) exp(-i w t)|, so one
    # scale serves all four curves
    sel = (r["spec_f"] >= max(0, f.min() - 20)) & (r["spec_f"] <= f.max() + 20)
    m = np.max(r["s2"][sel])
    ax.plot(f, r["a1"] / m, color=BLUE, lw=2, label="echo 1, tone burst envelope")
    ax.plot(f, r["a2"] / m, color=ORANGE, lw=2, label="echo 2, tone burst envelope")
    ax.plot(r["spec_f"][sel], r["s1"][sel] / m, color=BLUE, lw=1, ls="--",
            label="echo 1, raw FFT")
    ax.plot(r["spec_f"][sel], r["s2"][sel] / m, color=ORANGE, lw=1, ls="--",
            label="echo 2, raw FFT")
    ax.axvline(f.min(), color=AXIS, lw=0.8)
    ax.axvline(f.max(), color=AXIS, lw=0.8)
    for key, c in (("fpeak_A1", BLUE), ("fpeak_A2", ORANGE)):
        fp = sm[key]
        ax.plot([fp], [np.interp(fp, f, (r["a1"] if key == "fpeak_A1" else r["a2"]) / m)],
                "o", ms=8, mfc=c, mec="#fcfcfb", mew=2)
        ax.annotate(f"{fp:.1f} MHz{_edge_note(fp, sm)}", (fp, np.interp(fp, f, (r["a1"] if key == "fpeak_A1" else r["a2"]) / m)),
                    xytext=(6, 6), textcoords="offset points", fontsize=8, color=INK)
    _hand_line(ax, setup["f_hand"])
    ax.set_ylim(bottom=0)
    _burst_shade(ax, setup, f, label=True)
    ax.set_xlabel("frequency (MHz)", fontsize=9, color=INK2)
    ax.set_ylabel("relative amplitude (echo 2 FFT peak = 1)", fontsize=9, color=INK2)
    ax.legend(fontsize=7.5, frameon=False, ncol=3, loc="lower left", bbox_to_anchor=(0, 1.0),
              borderaxespad=0.2, handlelength=1.8, columnspacing=1.0)
    _style(ax, "Echo amplitude vs frequency (grey lines: sweep range)", pad=40)

    # ratio
    ax = fig.add_subplot(gs[1, 1])
    ax.plot(f, r["ratio_db"], color=BLUE, lw=2, label="tone burst A2/A1")
    ax.plot(f, 20 * np.log10(r["raw2"] / r["raw1"]), color=AQUA, lw=1.2, ls="--",
            label="raw FFT ratio")
    _hand_line(ax, setup["f_hand"])
    _burst_shade(ax, setup, f)
    ax.set_xlabel("frequency (MHz)", fontsize=9, color=INK2)
    ax.set_ylabel("echo 2 / echo 1 (dB)", fontsize=9, color=INK2)
    ax.legend(fontsize=8, frameon=False)
    _style(ax, "Amplitude ratio (interface losses + attenuation + diffraction)")

    # NCC
    ax = fig.add_subplot(gs[2, 0])
    ax.plot(f, np.abs(r["ncc"]), color=BLUE, lw=2)
    _hand_line(ax, setup["f_hand"])
    _burst_shade(ax, setup, f)
    ax.set_ylim(min(0.5, np.nanmin(np.abs(r["ncc"])) - 0.02), 1.0)
    ax.set_xlabel("frequency (MHz)", fontsize=9, color=INK2)
    ax.set_ylabel("|NCC|", fontsize=9, color=INK2)
    _style(ax, "Echo shape match at the centre-line time (1 = identical shape)")

    # centre line coloured by amplitude
    ax = fig.add_subplot(gs[2, 1])
    line0 = setup.get("line0")
    if line0 is not None and np.any(np.isfinite(line0)):
        ok = np.isfinite(line0)
        sc = ax.scatter(f[ok], line0[ok] * 1000, c=(r["a2"] / np.nanmax(r["a2"]))[ok],
                        cmap=SEQ, vmin=0, vmax=1, s=18, edgecolors="none")
        cb = fig.colorbar(sc, ax=ax, pad=0.01)
        cb.set_label("echo 2 relative amplitude", fontsize=8, color=INK2)
        cb.ax.tick_params(labelsize=7, colors=INK2)
        if np.isfinite(setup.get("tau0", np.nan)):
            ax.axhline(setup["tau0"] * 1000, color=INK2, lw=0.8, ls="--")
            ax.annotate(f"tau0 {setup['tau0'] * 1000:.3f} ns", (f.max(), setup["tau0"] * 1000),
                        xytext=(-4, 4), textcoords="offset points", ha="right",
                        fontsize=8, color=INK2)
        _hand_line(ax, setup["f_hand"])
        ax.set_xlabel("frequency (MHz)", fontsize=9, color=INK2)
        ax.set_ylabel("centre line (ns)", fontsize=9, color=INK2)
        _style(ax, "HPCAT centre line, coloured by echo 2 amplitude")
    else:
        ax.axis("off")
        ax.text(0.02, 0.5, "No centre line (raw-record mode):\nNCC is taken at the hand delay.",
                fontsize=9, color=INK2, va="center")
    fig.savefig(path, dpi=130, facecolor=fig.get_facecolor())


def _short(setup):
    """'120bar_ux_HPCAT_36-60MHz_2' -> '120bar 36-60MHz_2, 4 cyc'."""
    lab = setup["label"].replace("_ux_HPCAT_", " ").replace("_HPCAT_", " ")
    return f"{lab}, {setup['cycles']:g} cyc"


def plot_summary(path, results):
    fig = Figure(figsize=(13, 6), facecolor="#fcfcfb")
    gs = fig.add_gridspec(1, 2, width_ratios=[1.3, 1], wspace=0.2,
                          left=0.06, right=0.98, top=0.88, bottom=0.25)
    ax = fig.add_subplot(gs[0, 0])
    n = len(results)
    for k, (setup, r, sm) in enumerate(results):
        c = SEQ(k / max(n - 1, 1))
        ax.plot(r["freqs"], r["a2"] / np.nanmax(r["a2"]), color=c, lw=1.4, label=_short(setup))
    ax.set_xlabel("frequency (MHz)", fontsize=9, color=INK2)
    ax.set_ylabel("echo 2 amplitude / its maximum", fontsize=9, color=INK2)
    ax.legend(fontsize=6.5, frameon=False, ncol=3 if n > 8 else 2, loc="upper left",
              bbox_to_anchor=(0, -0.12))
    _style(ax, "Echo 2 tone-burst amplitude, each sweep normalised (light to dark = file order)")

    ax = fig.add_subplot(gs[0, 1])
    x = np.arange(n)
    for key, c, name in (("fpeak_A2", ORANGE, "echo 2 peak (tone burst)"),
                         ("fpeak_raw2", AQUA, "echo 2 peak (raw FFT)")):
        y = np.array([sm[key] for _, _, sm in results])
        ax.plot(x, y, "-", color=c, lw=1.2, label=name)
        edge = np.array([key.startswith("fpeak_A") and bool(_edge_note(sm[key], sm))
                         for _, _, sm in results])
        ax.plot(x[~edge], y[~edge], "o", ms=6, color=c, mec="#fcfcfb", mew=1.5)
        ax.plot(x[edge], y[edge], "o", ms=6, mfc="#fcfcfb", mec=c, mew=1.5)
    ax.set_xticks(x)
    ax.set_xticklabels([_short(s) for s, _, _ in results], rotation=60, ha="right", fontsize=7)
    ax.set_ylabel("peak frequency (MHz)", fontsize=9, color=INK2)
    ax.legend(fontsize=8, frameon=False)
    _style(ax, "Peak frequency per sweep (hollow: at the edge of the range searched)")
    fig.suptitle("Amplitude summary", x=0.06, ha="left", fontsize=11, color=INK)
    fig.savefig(path, dpi=130, facecolor=fig.get_facecolor())


# --------------------------------------------------------------------------- #
def _sort_key(path):
    """Natural order that also copes with names starting with a letter
    (120bar ... 540bar, then u60bar, u90bar)."""
    parts = re.findall(r"\d+(?:\.\d+)?|\D+", os.path.basename(path).lower())
    return [(0, float(x), "") if x[0].isdigit() else (1, 0.0, x) for x in parts]


def gather_inputs(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += sorted(glob.glob(os.path.join(p, "*HPCAT*.csv")),
                          key=_sort_key)
        else:
            out.append(p)
    return out


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("sweeps", nargs="*", help="HPCAT sweep CSVs or folders of them")
    ap.add_argument("--raw", help="raw record instead of a sweep CSV")
    ap.add_argument("--gate", nargs=2, type=float, metavar=("T1", "T2"),
                    help="gate on the first echo, us (raw mode)")
    ap.add_argument("--delay", type=float, help="hand-overlap delay, us (raw mode)")
    ap.add_argument("--f-hand", type=float, help="frequency the gate was drawn at, MHz (raw mode)")
    ap.add_argument("--cycles", type=float, help="burst cycles (raw mode; overrides a CSV's)")
    ap.add_argument("--from", dest="f_from", type=float)
    ap.add_argument("--to", dest="f_to", type=float)
    ap.add_argument("--step", type=float)
    ap.add_argument("--raw-dir", help="folder to look in for the source records")
    ap.add_argument("--out", default=DEFAULT_OUT, help=f"output folder (default {DEFAULT_OUT})")
    args = ap.parse_args(argv)

    grid = None
    if args.f_from is not None or args.f_to is not None or args.step is not None:
        if None in (args.f_from, args.f_to, args.step) or args.step <= 0:
            ap.error("--from, --to and --step go together (step > 0)")
        nf = int(math.floor((args.f_to - args.f_from) / args.step + 1e-9)) + 1
        grid = np.round(args.f_from + args.step * np.arange(nf), 9)

    setups = []
    if args.raw:
        if args.gate is None or args.delay is None or args.f_hand is None or args.cycles is None \
                or grid is None:
            ap.error("--raw needs --gate, --delay, --f-hand, --cycles and --from/--to/--step")
        setups.append(dict(label=os.path.splitext(os.path.basename(args.raw))[0], csv=None,
                           source=args.raw, gate_us=args.gate, t_hand=args.delay,
                           f_hand=args.f_hand, cycles=args.cycles, kind="", freqs=grid,
                           line0=None, tau0=float("nan")))
    for p in gather_inputs(args.sweeps):
        try:
            setups.append(read_hpcat_csv(p))
        except (ValueError, KeyError, IndexError) as exc:
            print(f"skipped {p}: {exc}")
    if not setups:
        ap.error("give HPCAT sweep CSVs (or a folder) or --raw")

    os.makedirs(args.out, exist_ok=True)
    protected = [s["source"] for s in setups] + [s["csv"] for s in setups if s["csv"]]
    results, cache = [], {}
    for s in setups:
        try:
            src = find_source(s["source"], args.raw_dir)
        except FileNotFoundError as exc:
            print(f"skipped {s['label']}: {exc}")
            continue
        s["source"] = src
        if src not in cache:
            cache = {src: load_record(src)}          # keep one record in memory
        rec = cache[src]
        dt_us = rec.dt * 1e6
        if "gate_us" in s:
            s["n1"] = math.floor(s["gate_us"][0] / dt_us)
            s["n2"] = math.floor(s["gate_us"][1] / dt_us)
        if args.cycles is not None:
            s["cycles"] = args.cycles
        if grid is not None and s["csv"]:
            # new frequencies: keep the centre line where the grids coincide
            old = dict(zip(np.round(s["freqs"], 6), s["line0"]))
            s["line0"] = np.array([old.get(round(float(f), 6), np.nan) for f in grid])
            s["freqs"] = grid
            s["label"] += f"_amp{grid[0]:g}-{grid[-1]:g}MHz"
        s["delay"] = s["t_hand"] / dt_us
        print(f"{s['label']}: {len(s['freqs'])} frequencies {s['freqs'].min():g}-"
              f"{s['freqs'].max():g} MHz, {s['cycles']:g} cycles ...", flush=True)
        r = analyse(rec, s)
        sm = summarise(r, s)
        base = os.path.join(args.out, s["label"] + "_amplitude")
        for ext in (".csv", ".png"):
            if any(_same(base + ext, p) for p in protected):
                raise SystemExit(f"refusing to overwrite an input: {base + ext}")
        write_csv(base + ".csv", r)
        plot_sweep(base + ".png", rec, r, s, sm)
        print(f"   peak echo 1 {sm['fpeak_A1']:.2f} MHz{_edge_note(sm['fpeak_A1'], sm)}, "
              f"echo 2 {sm['fpeak_A2']:.2f} MHz{_edge_note(sm['fpeak_A2'], sm)} "
              f"(-6 dB {sm['A2_6dB_lo']:.1f}-{sm['A2_6dB_hi']:.1f}); raw FFT peaks "
              f"{sm['fpeak_raw1']:.1f} / {sm['fpeak_raw2']:.1f} MHz; at {s['f_hand']:g} MHz "
              f"A2/A1 {sm['ratio_dB_at_hand']:+.1f} dB, |NCC| {sm['absNCC_at_hand']:.4f}")
        print(f"   wrote {base}.csv/.png")
        results.append((s, r, sm))

    if len(results) > 1:
        path = os.path.join(args.out, "amplitude_summary")
        keys = list(results[0][2].keys())
        with open(path + ".csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(keys)
            for _, _, sm in results:
                w.writerow([sm[k] for k in keys])
        plot_summary(path + ".png", results)
        print(f"wrote {path}.csv/.png")


if __name__ == "__main__":
    main()
