"""
Baosheng_PEO - Python port of Baosheng Li's PEO_2020 pulse-echo-overlap program.

This is a port of PEO_2020_Original.exe (VB6, CHiPR, project
TDS_5104_540_04082003-sweep.vbp), recovered from the program's P-code.  The
numerics follow the original step by step:

  * Data: "new format" CSV (a1,a2,a3,X,Y - the Tektronix TDS export) or a
    SUNY Uxpert X-Y .lst file, up to 262144 points.  dt = t(n-100) - t(n-101).
  * Convolve: the record is convolved (Numerical Recipes CONVLV semantics,
    FFT length 262144) with an unwindowed tone burst sin(2*pi*f*t) that
    lasts `cycles` periods.
    Cycles = 0 skips the convolution (PEO on the raw record).
  * Overlap window (opened by Convolve): a copy of the signal, advanced by
    the delay, is drawn over the original, with the delay buttons and the
    travel time right under it and the sum below.  Shift = 1 sample,
    Jump = 250 samples, Y Up / Y-Down = copy amplitude +/- 0.25.  A right-click
    on the overlay zooms to +/-1250 samples; two right-clicks on the sum
    panel set the gate (overlap region) used by Go Sweep and Auto_Time.
  * Go Sweep, mltFile Sweep, multiFile PEO and Auto_Time run the original
    batch routines and write the same files (VB "Write #" format).

Addition over the original: the Shift step is adjustable (the "Step" box, in
ns), down to a fraction of a sample, e.g. 0.02 ns on 0.2 ns data.  Fractional
delays are evaluated by cubic-spline interpolation of the signal.  With the
step at 1 sample (the default) the program behaves exactly like the original.
As in the original, Enter repeats the last button clicked in the overlap
window; a time typed into the travel-time box (us) is applied with Enter.

HPCAT sweep (in place of the Auto_Time button; the original Auto_Time batch is
under File): after the echoes are overlapped by hand, drag across the overlap
region, give From / To / Step (MHz) and Cycles.  At each frequency the record
is convolved and every maximum and minimum of the overlap (the original's RMS
of the sum, or cross-correlation) within +/-2.5 periods of the hand overlap is
found, refined to the Step box.  The optima are plotted against 1/f and
fitted as in SonicPy's arrow plot; the centre line extrapolated to 1/f = 0
gives the travel time without the bond-phase correction (the HPCAT practice
of extrapolating the frequency series to zero frequency).

Run:  py Baosheng_PEO.py
"""
import csv
import datetime
import json
import math
import os
import re
from decimal import Decimal, ROUND_HALF_UP

import numpy as np
import pandas as pd

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import (
    FigureCanvasTkAgg, NavigationToolbar2Tk,
)

from scipy.interpolate import CubicSpline

_REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     os.pardir))
DEFAULT_CSV = os.path.join(_REPO, "data", "K1246-600bar.csv")

# Settings remembered between launches (machine-local, not in git), stored
# next to this script like vplot's vplot_state.json.
_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "baosheng_peo_state.json")


def _load_state():
    """The remembered settings (a dict; empty if none or unreadable)."""
    try:
        with open(_STATE_FILE, "r", encoding="utf-8") as fh:
            st = json.load(fh)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(changes):
    """Merge `changes` into the remembered settings."""
    st = _load_state()
    st.update(changes)
    try:
        with open(_STATE_FILE, "w", encoding="utf-8") as fh:
            json.dump(st, fh, indent=1)
    except OSError:
        pass

N_FFT = 262144        # record buffer and FFT length of the original
M_RESP = 5001         # tone-burst (response) buffer length
VB_PI = 3.1415926     # the pi literal the original uses for the burst
JUMP_SAMPLES = 250    # Jump Left / Jump Right
RCLICK_HALF = 1250    # right-click zoom half-width (samples)
Y_STEP = 0.25         # Y Up / Y-Down copy amplitude step

FREQ_LIST = [20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80]
CYCLE_LIST = list(range(0, 19)) + [20, 22, 24, 25, 30, 40, 50, 75, 100]
FROM_LIST = [10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70]
TO_LIST = [20, 30, 40, 42, 45, 50, 55, 60, 62, 65, 70, 75]
STEP_KHZ_LIST = [25, 50, 100, 200, 500, 1000, 2000, 5000]


# ======================================================================
# VB6 text conventions (Write #, Str, Format, Val)
# ======================================================================
def vb_num(x, digits=15):
    """Number as VB's Write # / Str$ prints it (no leading space).

    `digits` is 15 for a Double and 7 for a Single.  Fixed notation is used
    while the value fits in `digits` significant digits; otherwise E notation
    with a two-digit exponent (e.g. 1.234567E-02).  A leading zero before
    the decimal point is dropped (.5, -.25).
    """
    x = float(x)
    if x == 0 or not math.isfinite(x):
        return "0" if x == 0 else str(x)
    s = f"{abs(x):.{digits - 1}e}"
    mant, exp = s.split("e")
    exp = int(exp)
    sig = mant.replace(".", "").rstrip("0") or "0"
    neg = "-" if x < 0 else ""
    if -(digits) < exp < digits and (exp >= 0 or len(sig) - exp - 1 <= digits):
        if exp >= 0:
            if len(sig) <= exp + 1:
                body = sig + "0" * (exp + 1 - len(sig))
            else:
                body = sig[:exp + 1] + "." + sig[exp + 1:]
        else:
            body = "." + "0" * (-exp - 1) + sig
        return neg + body
    m = sig[0] + ("." + sig[1:] if len(sig) > 1 else "")
    return f"{neg}{m}E{'-' if exp < 0 else '+'}{abs(exp):02d}"


def vb_str(x):
    """VB Str$(): leading space for non-negative numbers."""
    s = vb_num(x)
    return s if s.startswith("-") else " " + s


def vb_format_hash(x, decimals=2):
    """VB Format(x, "###.##"): no leading zero, '.' always shown."""
    d = Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-decimals),
                                          rounding=ROUND_HALF_UP)
    neg = d < 0
    d = abs(d)
    ip, _, fp = f"{d:f}".partition(".")
    fp = fp.rstrip("0")
    ip = "" if ip == "0" else ip
    return ("-" if neg else "") + ip + "." + fp


def vb_val(s):
    """VB Val(): leading numeric part of a string, 0 if none."""
    m = re.match(r"\s*([-+]?(\d+\.?\d*|\.\d+)([eEdD][-+]?\d+)?)",
                 (s or "").replace(" ", ""))
    if not m:
        return 0.0
    return float(m.group(1).replace("d", "e").replace("D", "e"))


class VBWriter:
    """Minimal VB `Open ... For Output` + `Write #` emulation.

    Item types: int -> Integer, float -> Double, np.float32 -> Single,
    str -> quoted String, None -> Empty.
    """

    def __init__(self, path):
        self.f = open(path, "w", newline="", encoding="latin-1",
                      errors="replace")

    @staticmethod
    def _fmt(v):
        if v is None:
            return ""
        if isinstance(v, str):
            return '"' + v + '"'
        if isinstance(v, (bool, np.bool_)):
            return "#TRUE#" if v else "#FALSE#"
        if isinstance(v, (int, np.integer)):
            return str(int(v))
        if isinstance(v, np.float32):
            return vb_num(v, 7)
        return vb_num(v, 15)

    def write(self, *items):
        self.f.write(",".join(self._fmt(v) for v in items) + "\r\n")

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ======================================================================
# data loading
# ======================================================================
class Record:
    """A loaded waveform with 1-based arrays like the original.

    t[i], raw[i] for i = 1..count (index 0 and i > count hold 0).  `npts`
    is count - 1, as the original sets it; the last sample is still part of
    the convolution input.
    """

    def __init__(self, path, x, y):
        count = len(x)
        if count > N_FFT:
            raise ValueError(f"{count} points; the original holds at most {N_FFT}.")
        if count < 102:
            raise ValueError("Need at least 102 samples (dt = t(n-100) - t(n-101)).")
        self.path = path
        self.count = count
        self.t = np.zeros(N_FFT + 1)
        self.raw = np.zeros(N_FFT + 1)
        self.t[1:count + 1] = x
        self.raw[1:count + 1] = y
        self.dt = float(self.t[count - 100] - self.t[count - 101])
        self.npts = count - 1
        if not self.dt > 0:
            raise ValueError("Could not get a positive sample interval from the time column.")


def _to_num(col):
    return pd.to_numeric(col.astype(str).str.strip(), errors="coerce").fillna(0.0).to_numpy()


def _input_fields(lines):
    """Split text lines into VB `Input #` fields (commas, newlines; numbers
    are also split on blanks)."""
    out = []
    for line in lines:
        line = line.rstrip("\r\n")
        if not line.strip():
            continue
        for part in _split_commas(line):
            p = part.strip()
            if p.startswith('"'):
                out.append(p.strip('"'))
            elif " " in p or "\t" in p:
                out.extend(p.split())
            else:
                out.append(p)
    return out


def _split_commas(line):
    parts, cur, q = [], [], False
    for ch in line:
        if ch == '"':
            q = not q
            cur.append(ch)
        elif ch == "," and not q:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _fields_to_float(vals):
    out = np.zeros(len(vals))
    for k, v in enumerate(vals):
        try:
            out[k] = float(v)
        except ValueError:
            out[k] = 0.0
    return out


def load_new_format(path):
    """File > OpenAPS: records of 5 fields a1,a2,a3,X,Y (time X, amplitude Y)."""
    try:
        df = pd.read_csv(path, header=None, usecols=[3, 4], dtype=str,
                         keep_default_na=False, skip_blank_lines=True)
        x, y = _to_num(df[3]), _to_num(df[4])
    except (pd.errors.ParserError, ValueError, KeyError):
        with open(path, "r", errors="replace") as f:
            fields = _input_fields(f)
        nrec = len(fields) // 5
        rec = np.array(fields[:nrec * 5], dtype=object).reshape(nrec, 5)
        x, y = _fields_to_float(rec[:, 3]), _fields_to_float(rec[:, 4])
    return Record(path, x, y)


def _natural_key(name):
    return [float(s) if s[0].isdigit() else s.lower()
            for s in re.findall(r"\d+(?:\.\d+)?|\D+", name)]


def file_sequence(path):
    """The files of path's folder that share its name with a different
    number, in numeric order (0bar_ux.csv, 20bar_ux.csv, ... 700bar_ux.csv).

    Of the numbers in the name, the one that varies across most files is
    used.  Without such a sequence: the folder's files with the same
    extension in natural order.
    """
    folder, name = os.path.split(os.path.abspath(path))
    files = [f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f))]
    best = []
    for g in re.finditer(r"\d+(?:\.\d+)?", name):
        pat = re.compile("^" + re.escape(name[:g.start()]) + r"(\d+(?:\.\d+)?)"
                         + re.escape(name[g.end():]) + "$", re.IGNORECASE)
        seq = sorted((float(m.group(1)), f) for f in files if (m := pat.match(f)))
        if len(seq) > len(best):
            best = seq
    if len(best) > 1:
        return [os.path.join(folder, f) for _, f in best]
    ext = os.path.splitext(name)[1].lower()
    return [os.path.join(folder, f) for f in
            sorted((f for f in files if os.path.splitext(f)[1].lower() == ext), key=_natural_key)]


def load_suny(path):
    """File > OpenSUNY: Uxpert X-Y export; 4 header lines, then X, Y pairs."""
    with open(path, "r", errors="replace") as f:
        lines = f.readlines()[4:]
    fields = _input_fields(lines)
    nrec = len(fields) // 2
    rec = np.array(fields[:nrec * 2], dtype=object).reshape(nrec, 2)
    return Record(path, _fields_to_float(rec[:, 0]), _fields_to_float(rec[:, 1]))


# ======================================================================
# tone burst and convolution
# ======================================================================
def tone_burst(f_mhz, cycles, dt, delay=0.0, inclusive=False):
    """Response array (1-based, length N_FFT+1) holding the tone burst.

    sin(2*pi*f*(i + delay)*dt) for i = 0 .. nburst-1, then zeros up to
    M_RESP samples; nburst = Int(cycles / (f*dt)) + 1.  `inclusive` is the
    variant the Auto_Time batch uses (one more sample: i <= delay + nburst).
    """
    nburst = math.floor(cycles / ((f_mhz * 1000000) * dt)) + 1
    i = np.arange(0, M_RESP, dtype=np.float64)
    keep = (i <= delay + nburst) if inclusive else (i < nburst)
    arg = (((((2 * VB_PI) * f_mhz) * 1000000) * (i + delay)) * dt)
    resp = np.zeros(N_FFT + 1)
    resp[1:M_RESP + 1] = np.where(keep, np.sin(arg), 0.0)
    return resp


def convlv(data, respns, m=M_RESP, n=N_FFT):
    """CONVLV of the original (Numerical Recipes), isign = 1.

    data, respns: 1-based arrays.  The response is put in wrap-around order
    as NR does (its last (m-1)/2 samples become negative times) and the
    circular convolution of length n is returned as a 1-based array.  The
    original runs the NR FFTs with Single-precision twiddle factors; a
    double-precision FFT reproduces its output to about 1e-7 (the original's
    own rounding level), so numpy's FFT is used here.
    """
    r = respns.copy()
    k = np.arange(1, int((m - 1) / 2) + 1)
    r[n + 1 - k] = r[m + 1 - k]
    lo, hi = int((m + 3) / 2), n - int((m - 1) / 2)
    if hi >= lo:
        r[lo:hi + 1] = 0.0
    out = np.zeros(n + 1)
    out[1:] = np.fft.irfft(np.fft.rfft(data[1:n + 1]) * np.fft.rfft(r[1:n + 1]), n)
    return out


def convolve_record(rec, f_mhz, cycles, delay=0.0, inclusive=False):
    """Tone-burst convolution of a record; 1-based float64 array (N_FFT+1)."""
    return convlv(rec.raw, tone_burst(f_mhz, cycles, rec.dt, delay, inclusive))


def as_single(a):
    """CSng() of a 1-based array (index 0 stays 0 = Empty)."""
    s = a.astype(np.float32)
    s[0] = 0
    return s


# ======================================================================
# signal access with integer or fractional delay
# ======================================================================
class Signal:
    """1-based array with indexing at integer or fractional positions.

    Integer positions read the stored samples exactly, as the original does.
    Fractional positions (the finer-step addition) use a cubic spline.
    Outside 0..N_FFT the value is 0.
    """

    def __init__(self, a, single):
        self.a = a
        self.single = single
        self._cs = None

    def at(self, pos):
        pos = np.asarray(pos, dtype=np.float64)
        ip = np.rint(pos)
        if np.all(np.abs(pos - ip) < 1e-9):
            idx = ip.astype(np.int64)
            out = np.zeros(idx.shape, dtype=self.a.dtype)
            ok = (idx >= 0) & (idx < self.a.size)
            out[ok] = self.a[idx[ok]]
            return out
        if self._cs is None:
            self._cs = CubicSpline(np.arange(self.a.size), self.a.astype(np.float64))
        ok = (pos >= 0) & (pos <= self.a.size - 1)
        out = np.zeros(pos.shape)
        out[ok] = self._cs(pos[ok])
        return out.astype(np.float32) if self.single else out


def is_integer(x):
    return abs(x - round(x)) < 1e-9


def _seg_rms_terms(x0, x1, denom, single):
    """Sqr((x0^2 + x1^2 + x0*x1) / denom) per segment.

    With `single` the products and sums are Single, as for the original's
    Single-valued signal array; the division and the root are Double.
    """
    if single:
        x0 = np.asarray(x0, np.float32)
        x1 = np.asarray(x1, np.float32)
        q = ((x0 * x0 + x1 * x1) + x0 * x1).astype(np.float64)
    else:
        x0 = np.asarray(x0, np.float64)
        x1 = np.asarray(x1, np.float64)
        q = (x0 * x0 + x1 * x1) + x0 * x1
    return np.sqrt(q / denom)


def _seq_sum(terms):
    """Sum in loop order (the original accumulates term by term)."""
    if len(terms) == 0:
        return 0.0
    return float(np.cumsum(terms)[-1])


def gated_rms(sig, n1, n2, d):
    """Sum over i = n1 .. n2-1 of the segment RMS of sig(i+d), sig(i+1+d)."""
    i = np.arange(n1, n2, dtype=np.float64)
    if i.size == 0:
        return 0.0
    return _seq_sum(_seg_rms_terms(sig.at(i + d), sig.at(i + 1 + d),
                                   3 * (n2 - n1), sig.single))


def sum_rms(sig, ans_d, n1, n2, d):
    """proc5: gated RMS of sig(i+d) + ans_d(i) (the interference sum)."""
    i = np.arange(n1, n2, dtype=np.float64)
    if i.size == 0:
        return 0.0
    tmp = sig.at(i + d).astype(np.float64) + ans_d.at(i)
    tmp1 = np.append(tmp[1:], 0.0)
    return _seq_sum(_seg_rms_terms(tmp, tmp1, 3 * (n2 - n1), False))


def _p2p(vals):
    """rms_amp of the original: max + |min| of the values (init -1000/1000)."""
    if len(vals) == 0:
        return np.float32(0)
    mx = max(np.float32(-1000), np.float32(np.max(vals)))
    mn = min(np.float32(1000), np.float32(np.min(vals)))
    return np.float32(mx + np.float32(abs(mn)))


def sweep_step(rec, f_mhz, cycles, n1, n2, d):
    """One frequency of Go Sweep.  Returns (sig32, B8, D4, F0, C10, E128, F144)."""
    sig = Signal(as_single(convolve_record(rec, f_mhz, cycles, 0.0)), single=True)
    b8 = gated_rms(sig, n1, n2, d)
    c10 = gated_rms(sig, n1, n2, 0)
    ans_d = Signal(convolve_record(rec, f_mhz, cycles, d), single=False)
    d4 = gated_rms(ans_d, n1, n2, 0)
    e128 = gated_rms(ans_d, n1, n2, d)
    f0 = sum_rms(sig, ans_d, n1, n2, d)
    return sig, b8, d4, f0, c10, e128, f0


def multi_sweep_step(rec, f_mhz, cycles, n1, n2, d):
    """One frequency of mltFile Sweep.  Returns (sig32, BC, D8, F4)."""
    sig = Signal(as_single(convolve_record(rec, f_mhz, cycles, 0.0)), single=True)
    bc = gated_rms(sig, n1, n2, 0)
    ans_d = Signal(convolve_record(rec, f_mhz, cycles, d), single=False)
    d8 = gated_rms(ans_d, n1, n2, d)
    f4 = sum_rms(sig, ans_d, n1, n2, d)
    return sig, bc, d8, f4


def auto_time_scan(sig, n1, n2, d, w, step=1.0):
    """Auto_Time search around delay d (+/- w samples).

    For each trial shift s: corr = sum sig(i)*sig(i+s) over the gate (Single
    arithmetic), and cos = (C^2 - A^2 - B^2) / (2AB) from the original's
    rms_amp values.  Returns rows (s, corr, cos) and the s of minimum corr.
    """
    i = np.arange(n1, n2, dtype=np.float64)
    L = int(round(n2 - n1))
    x = sig.at(i)
    base_vals = sig.a[1:L] if L > 1 else np.zeros(0, np.float32)
    A = _p2p(base_vals)          # rms_amp(sig, 0)
    B = _p2p(base_vals)          # rms_amp(sig, s) ignores s in the original
    rows = []
    best_s, best_c = None, np.float32(1000)
    nsteps = int(math.floor((2 * w) / step + 1e-9))
    for k in range(nsteps + 1):
        s = (d - w) + k * step
        if is_integer(step) and is_integer(d):
            s = int(round(s))
        y = sig.at(i + s)
        prod = (x * y).astype(np.float32)
        corr = np.float32(np.cumsum(prod, dtype=np.float32)[-1]) if prod.size else np.float32(0)
        tmp = (x + y).astype(np.float32)
        C = _p2p(tmp[:L - 1]) if L > 1 else np.float32(0)
        den = float(np.float32(np.float32(2 * A) * B))
        num = (float(C) ** 2 - float(A) ** 2) - float(B) ** 2
        cosv = num / den if den != 0 else float("nan")
        rows.append((s, corr, cosv))
        if corr < best_c:
            best_c, best_s = corr, s
    return rows, best_s


# ======================================================================
# HPCAT sweep (addition): overlap optima at each frequency, fitted
# against 1/f and extrapolated to 1/f = 0 as in SonicPy's arrow plot
# (ua/models/ArrowPlotModel.py), which removes the bond-phase correction
# ======================================================================
MEASURES = {"rms": "RMS of the sum (Baosheng)", "corr": "cross-correlation (SonicPy)"}


def overlap_curve(sig, n1, n2, shifts, measure="rms"):
    """Overlap of the gated signal with the copy shifted by each of `shifts`.

    "rms" is the original's proc5 RMS of the sum sig(i) + sig(i+s), largest
    when the echoes are in phase; "corr" is sum sig(i)*sig(i+s).
    """
    if measure == "rms":
        return np.array([sum_rms(sig, sig, n1, n2, s) for s in shifts])
    x = sig.at(np.arange(n1, n2, dtype=np.float64)).astype(np.float64)
    i = np.arange(n1, n2, dtype=np.float64)
    return np.array([float(np.dot(x, sig.at(i + s))) for s in shifts])


def _refine_optimum(sig, n1, n2, s0, step, measure, sign):
    """Fractional shift of the optimum near sample shift s0.

    Evaluates the measure every `step` samples over +/-1 sample (a 3-point
    parabola when step >= 1) and interpolates the best point.
    """
    if step >= 1:
        pts = np.array([s0 - 1, s0, s0 + 1], dtype=np.float64)
    else:
        m = int(math.ceil(1 / step))
        pts = s0 + step * np.arange(-m, m + 1)
    v = sign * overlap_curve(sig, n1, n2, pts, measure)
    j = min(max(int(np.argmax(v)), 1), len(pts) - 2)
    y0, y1, y2 = v[j - 1:j + 2]
    den = y0 - 2 * y1 + y2
    off = 0.5 * (y0 - y2) / den if den < 0 else 0.0
    return float(pts[j] + off * (pts[1] - pts[0]))


def hpcat_scan(rec, f_mhz, cycles, n1, n2, d, step=1.0, measure="rms", periods=2.5):
    """One frequency of the HPCAT sweep.

    Convolves the record at f, evaluates the overlap for whole-sample shifts
    within +/-`periods` periods of the delay d, and refines every maximum and
    minimum to `step` samples.  Returns (shift times us, curve,
    {"max": times us, "min": times us}).
    """
    sig = Signal(convolve_record(rec, f_mhz, cycles, 0.0), single=False)
    w = int(math.ceil(periods / (f_mhz * 1e6 * rec.dt)))
    c = int(round(d))
    shifts = np.arange(c - w, c + w + 1, dtype=np.float64)
    vals = overlap_curve(sig, n1, n2, shifts, measure)
    us = rec.dt * 1e6
    opt = {}
    for kind, sign in (("max", 1), ("min", -1)):
        v = sign * vals
        idx = [j for j in range(1, len(v) - 1) if v[j] > v[j - 1] and v[j] >= v[j + 1]]
        opt[kind] = np.array([_refine_optimum(sig, n1, n2, shifts[j], step, measure, sign)
                              for j in idx]) * us
    return shifts * us, vals, opt


class ArrowFit:
    """Optimum times against 1/f, as in SonicPy's arrow plot.

    At each frequency the optima are sorted in time.  The centre line starts
    at the optimum nearest the hand overlap (at the frequency nearest the one
    it was made at) and follows the nearest optimum outwards in frequency.
    Line k takes the k-th optimum beside the centre.  Every line is fitted
    t = t0 + slope/f.  The travel time is the intercept of the centre line;
    SonicPy's mean of the intercepts of lines -2..2 is kept as a check.  The
    outer lines are less reliable: the burst filter's envelope pulls their
    optima toward the centre (on synthetic echoes their slopes come out near
    +/-0.7 instead of +/-1 us*MHz).
    """

    LINES = (-2, -1, 0, 1, 2)

    def __init__(self, freqs, optima, t_hand, f_hand):
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.optima = optima               # {"max": [array per f], "min": [...]}
        self.t_hand, self.f_hand = t_hand, f_hand
        self.center = {k: self._track(k) for k in ("max", "min")}
        self.offset = {"max": 0, "min": 0}

    def _track(self, kind):
        opts = self.optima[kind]
        idx = [None] * len(opts)
        start = int(np.argmin(np.abs(self.freqs - self.f_hand)))
        for rng in (range(start, len(opts)), range(start, -1, -1)):
            t = self.t_hand
            for j in rng:
                if len(opts[j]):
                    idx[j] = int(np.argmin(np.abs(opts[j] - t)))
                    t = opts[j][idx[j]]
        return idx

    def hand_kind(self):
        """"max" or "min", whichever optimum lies nearer the hand overlap."""
        j = int(np.argmin(np.abs(self.freqs - self.f_hand)))
        near = {k: np.min(np.abs(self.optima[k][j] - self.t_hand)) if len(self.optima[k][j])
                else np.inf for k in ("max", "min")}
        return "max" if near["max"] <= near["min"] else "min"

    def line(self, kind, k=0):
        x, y, f = [], [], []
        off = self.offset[kind]
        for fr, o, c in zip(self.freqs, self.optima[kind], self.center[kind]):
            if c is not None and 0 <= c + off + k < len(o):
                x.append(1 / fr)
                y.append(o[c + off + k])
                f.append(fr)
        return np.array(x), np.array(y), np.array(f)

    def fit(self, kind, k=0):
        """(slope us*MHz, intercept us, intercept std. error us) of line k,
        or None with fewer than 3 points."""
        x, y, _ = self.line(kind, k)
        if len(x) < 3:
            return None
        if len(x) > 3:
            (slope, t0), cov = np.polyfit(x, y, 1, cov=True)
            err = math.sqrt(max(cov[1, 1], 0.0))
        else:
            slope, t0 = np.polyfit(x, y, 1)
            err = float("nan")
        return float(slope), float(t0), float(err)

    def flattest(self, kind):
        """Move the centre to the flattest of lines -1, 0, +1 (SonicPy auto)."""
        best = None
        for k in (-1, 0, 1):
            ft = self.fit(kind, k)
            if ft is not None and (best is None or abs(ft[0]) < best[0]):
                best = (abs(ft[0]), k)
        if best is not None:
            self.offset[kind] += best[1]
        return 0 if best is None else best[1]

    def lines_mean(self, kind):
        """SonicPy's result: (mean, std, count) of the intercepts of lines
        -2..2, in us, or None."""
        t0s = [ft[1] for ft in (self.fit(kind, k) for k in self.LINES) if ft is not None]
        if not t0s:
            return None
        return float(np.mean(t0s)), float(np.std(t0s)), len(t0s)


# ======================================================================
# GUI
# ======================================================================
RED = "#ff1914"      # RGB(255, 25, 20): the original trace
DARK = "#191914"     # RGB(25, 25, 20): the copy and the sum
GATE = "#ff1414"


class ParamDialog(tk.Toplevel):
    """parForm "Automatic Processing Parameters" (modeless, as in the original)."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Automatic Processing Parameters")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        frm = ttk.Frame(self, padding=8)
        frm.pack()
        ttk.Label(frm, text="Set Parameters", font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=4, pady=(0, 6))
        self.v_from = tk.StringVar(value="20")
        self.v_to = tk.StringVar(value="70")
        self.v_step = tk.StringVar(value="10")
        self.v_cyc = tk.StringVar(value="5")
        ttk.Label(frm, text="From (Mhz)").grid(row=1, column=0, sticky="e")
        ttk.Entry(frm, textvariable=self.v_from, width=7).grid(row=1, column=1)
        ttk.Label(frm, text="To").grid(row=1, column=2, sticky="e")
        ttk.Entry(frm, textvariable=self.v_to, width=7).grid(row=1, column=3)
        ttk.Label(frm, text="Step Size (MHz)").grid(row=2, column=0, sticky="e")
        ttk.Entry(frm, textvariable=self.v_step, width=7).grid(row=2, column=1)
        ttk.Label(frm, text="Cycles/Periods").grid(row=2, column=2, sticky="e")
        ttk.Entry(frm, textvariable=self.v_cyc, width=7).grid(row=2, column=3)
        ttk.Button(frm, text="OK", command=self.ok).grid(row=3, column=1, pady=(8, 0))
        ttk.Button(frm, text="Cancel", command=self.withdraw).grid(row=3, column=3, pady=(8, 0))

    def ok(self):
        a = self.app
        a.g_cycles = vb_val(self.v_cyc.get())
        a.par_step = vb_val(self.v_step.get())
        a.par_from = vb_val(self.v_from.get())
        a.par_to = vb_val(self.v_to.get())
        self.withdraw()


class HPCATDialog(tk.Toplevel):
    """Parameters of the HPCAT sweep (modal).  `result` is None on Cancel."""

    def __init__(self, app):
        super().__init__(app.ov)
        self.app = app
        self.result = None
        self.title("HPCAT sweep")
        self.resizable(False, False)
        self.transient(app.ov)
        frm = ttk.Frame(self, padding=10)
        frm.pack()
        rows = (("From (MHz)", app.hp_from), ("To (MHz)", app.hp_to),
                ("Step (MHz)", app.hp_step), ("Cycles", app.hp_cycles))
        entries = []
        for r, (lab, var) in enumerate(rows):
            ttk.Label(frm, text=lab).grid(row=r, column=0, sticky="e", pady=1)
            e = ttk.Entry(frm, textvariable=var, width=8)
            e.grid(row=r, column=1, sticky="w", padx=(6, 0), pady=1)
            entries.append(e)
        ttk.Label(frm, text="Overlap measure").grid(row=4, column=0, sticky="e", pady=1)
        self.cb = ttk.Combobox(frm, values=list(MEASURES.values()), state="readonly", width=28)
        self.cb.set(MEASURES[app.hp_measure])
        self.cb.grid(row=4, column=1, sticky="w", padx=(6, 0), pady=1)
        dtu = app._dt_us()
        n1, n2 = app.gate
        ttk.Label(frm, foreground="gray", justify="left", text=(
            f"Gate {n1 * dtu:.4f} - {n2 * dtu:.4f} us\n"
            f"Hand overlap {abs(app.delay) * dtu * 1000:.3f} ns at {app.sig_label[0]:g} MHz, "
            + {"min": "copy inverted: out of phase (minima)",
               "max": "copy upright: in phase (maxima)",
               None: "copy at 0: phase from the nearer optimum"}[app._hand_kind()] + "\n"
            f"Optima refined to the Step box: {app.step_samples() * dtu * 1000:g} ns")).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        b = ttk.Frame(frm)
        b.grid(row=6, column=0, columnspan=2, pady=(8, 0))
        ttk.Button(b, text="Run", command=self.ok).pack(side=tk.LEFT, padx=4)
        ttk.Button(b, text="Cancel", command=self.destroy).pack(side=tk.LEFT, padx=4)
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<KP_Enter>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        entries[0].focus_set()
        entries[0].select_range(0, tk.END)

    def ok(self):
        a = self.app
        try:
            fr, to, st, cyc = (float(v.get()) for v in (a.hp_from, a.hp_to, a.hp_step, a.hp_cycles))
        except ValueError:
            messagebox.showerror("HPCAT sweep", "From, To, Step and Cycles must be numbers.", parent=self)
            return
        if fr <= 0 or to < fr or st <= 0 or cyc <= 0:
            messagebox.showerror("HPCAT sweep", "Need 0 < From <= To, Step > 0 and Cycles > 0.", parent=self)
            return
        meas = next(k for k, v in MEASURES.items() if v == self.cb.get())
        self.result = (fr, to, st, cyc, meas)
        self.destroy()


class HPCATWindow(tk.Toplevel):
    """Result of an HPCAT sweep.

    Left: SonicPy's arrow plot - the overlap optima against 1/f, the centre
    line in red, the fitted lines extrapolated to 1/f = 0.  Right: the
    centre line's travel time against frequency.  Clicking an optimum on the
    left moves the centre line onto it at that frequency.  Clicking a point
    on the right picks it: its frequency and travel time (the same number as
    the saved CSV's line+0 column) are shown and copied, and the Left/Right
    arrow keys step the pick to the neighbouring frequencies.  The Range
    boxes give the minimum and maximum centre-line travel time between two
    frequencies: marked on both plots, shown, copied and saved in the CSV.
    """

    def __init__(self, app, af, info):
        super().__init__(app)
        self.app, self.af, self.info = app, af, info
        self.title(f"HPCAT sweep - {os.path.basename(info['file'])} - "
                   f"{info['from']:g}-{info['to']:g} MHz, step {info['step']:g}, "
                   f"{info['cycles']:g} cycles")
        self.geometry("1150x640")
        self.kind = tk.StringVar(value=info["kind"] or af.hand_kind())

        bar = ttk.Frame(self, padding=4)
        bar.pack(side=tk.TOP, fill=tk.X)
        ttk.Radiobutton(bar, text="maxima (in phase)", value="max", variable=self.kind,
                        command=self.draw).pack(side=tk.LEFT)
        ttk.Radiobutton(bar, text="minima (inverted)", value="min", variable=self.kind,
                        command=self.draw).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text="< Line", width=8, command=lambda: self.move(-1)).pack(
            side=tk.LEFT, padx=(16, 0))
        ttk.Button(bar, text="Line >", width=8, command=lambda: self.move(+1)).pack(side=tk.LEFT)
        ttk.Button(bar, text="Flattest", width=9, command=self.flattest).pack(side=tk.LEFT)
        ttk.Button(bar, text="Save results...", command=self.save).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Apply to overlap", command=self.apply).pack(side=tk.RIGHT, padx=4)
        ttk.Button(bar, text="Copy τ₀ + error", command=self.copy).pack(side=tk.RIGHT, padx=(12, 4))
        self.unit = tk.StringVar(value=app.copy_unit)
        ttk.Combobox(bar, textvariable=self.unit, values=("us", "ns"), state="readonly",
                     width=4).pack(side=tk.RIGHT)
        self.copied = ttk.Label(bar, foreground="#006000")
        self.copied.pack(side=tk.RIGHT, padx=6)
        # keys typed into the Range boxes are left to the boxes
        self.bind("<Control-c>", lambda e: None if self._in_entry(e) else self.copy())
        self.pick = None                 # frequency of the picked centre-line point
        self.bind("<Left>", lambda e: None if self._in_entry(e) else self.step_pick(-1))
        self.bind("<Right>", lambda e: None if self._in_entry(e) else self.step_pick(+1))

        bar2 = ttk.Frame(self, padding=(4, 0, 4, 2))
        bar2.pack(side=tk.TOP, fill=tk.X)
        self.rng = None                  # (lo, hi) MHz of the min/max range
        self.r_from = tk.StringVar(value=f"{info['from']:g}")
        self.r_to = tk.StringVar(value=f"{info['to']:g}")
        ttk.Label(bar2, text="Range").pack(side=tk.LEFT)
        for i, var in enumerate((self.r_from, self.r_to)):
            if i:
                ttk.Label(bar2, text="to").pack(side=tk.LEFT, padx=3)
            e = ttk.Entry(bar2, textvariable=var, width=7)
            e.pack(side=tk.LEFT)
            e.bind("<Return>", lambda ev: self.find_range())
            e.bind("<KP_Enter>", lambda ev: self.find_range())
        ttk.Label(bar2, text="MHz").pack(side=tk.LEFT, padx=(3, 0))
        ttk.Button(bar2, text="Min / Max", command=self.find_range).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar2, text="Copy min + max", command=self.copy_range).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Button(bar2, text="Clear", width=6, command=self.clear_range).pack(side=tk.LEFT)
        self.rng_lbl = ttk.Label(bar2)
        self.rng_lbl.pack(side=tk.LEFT, padx=8)

        self.lbl =ttk.Label(self, font=("Segoe UI", 12, "bold"), padding=(8, 2))
        self.lbl.pack(side=tk.TOP, fill=tk.X)
        self.lbl2 = ttk.Label(self, padding=(8, 0))
        self.lbl2.pack(side=tk.TOP, fill=tk.X)

        fig = Figure(figsize=(11, 5), tight_layout=True)
        self.ax1 = fig.add_subplot(121)
        self.ax2 = fig.add_subplot(122)
        self.cv = FigureCanvasTkAgg(fig, master=self)
        NavigationToolbar2Tk(self.cv, self).update()
        self.cv.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.cv.mpl_connect("button_press_event", self.on_click)
        self.draw()

    def move(self, dk):
        self.af.offset[self.kind.get()] += dk
        self.draw()

    def flattest(self):
        self.af.flattest(self.kind.get())
        self.draw()

    def on_click(self, ev):
        """Left-click an optimum in the arrow plot: the centre line takes it
        at that frequency.  Left-click the right plot: pick that point."""
        if ev.button != 1 or ev.xdata is None:
            return
        if self.cv.toolbar is not None and self.cv.toolbar.mode:
            return
        if ev.inaxes is self.ax2:
            _, y0, f0 = self.af.line(self.kind.get(), 0)
            if len(f0):
                px = self.ax2.transData.transform(np.column_stack([f0, y0 * 1000]))
                j = int(np.argmin(np.hypot(px[:, 0] - ev.x, px[:, 1] - ev.y)))
                self.pick = float(f0[j])
                self.draw()
                self.copy_pick()
            return
        if ev.inaxes is not self.ax1:
            return
        af, kind = self.af, self.kind.get()
        best = None
        for j, (f, o) in enumerate(zip(af.freqs, af.optima[kind])):
            for i, tt in enumerate(o):
                px, py = self.ax1.transData.transform((1 / f, tt * 1000))
                dd = math.hypot(px - ev.x, py - ev.y)
                if best is None or dd < best[0]:
                    best = (dd, j, i)
        if best is not None and best[0] < 12:
            af.center[kind][best[1]] = best[2] - af.offset[kind]
            self.draw()

    def draw(self):
        af, kind = self.af, self.kind.get()
        ax, ax2 = self.ax1, self.ax2
        ax.clear()
        ax2.clear()
        xs = np.concatenate([np.full(len(o), 1 / f) for f, o in zip(af.freqs, af.optima[kind])])
        ys = np.concatenate([o for o in af.optima[kind]]) * 1000
        ax.plot(xs, ys, "o", ms=4, color="#b8b8b8", label="all optima")
        xmax = float(np.max(1 / af.freqs))
        xl = np.array([-0.05 * xmax, xmax])
        for k in af.LINES:
            ft = af.fit(kind, k)
            if ft is not None:
                ax.plot(xl, (ft[1] + ft[0] * xl) * 1000, "-", color="C0" if k == 0 else "#8fa8bf",
                        lw=1.6 if k == 0 else 0.8, zorder=1)
        x0, y0, f0 = af.line(kind, 0)
        ax.plot(x0, y0 * 1000, "o", ms=6, color="C3", label="centre line", zorder=3)
        cf = af.fit(kind, 0)
        if cf is not None:
            ax.plot([0], [cf[1] * 1000], "*", ms=14, color="C3", zorder=4, label="1/f = 0")
        ax.axvline(0, color="k", lw=0.6)
        ax.set_xlabel("1/f (1/MHz)")
        ax.set_ylabel("travel time (ns)")
        ax.set_title("Inverse frequency analysis")
        ax.legend(loc="best", fontsize=8)

        ax2.plot(f0, y0 * 1000, "o-", color="C3", ms=5, label="centre line")
        if cf is not None:
            ax2.axhline(cf[1] * 1000, ls="--", color="C0", label=f"1/f -> 0: {cf[1] * 1000:.3f} ns")
        ax2.axhline(af.t_hand * 1000, ls=":", color="gray", label="hand overlap")
        mm = self._range_minmax()
        if self.rng is not None:
            lo, hi = self.rng
            fa, fb = float(np.min(af.freqs)), float(np.max(af.freqs))
            if hi >= fa and lo <= fb:                # shade only inside the sweep
                ax2.axvspan(max(lo, fa), min(hi, fb), color="C2", alpha=0.10, zorder=0)
        if mm is not None:
            (fmin, tmin), (fmax, tmax), _ = mm
            for (fq, tq, mk, lab) in ((fmin, tmin, "v", "range min"), (fmax, tmax, "^", "range max")):
                ax2.plot([fq], [tq * 1000], mk, ms=11, color="C2", mec="k", zorder=4, label=lab)
                ax.plot([1 / fq], [tq * 1000], mk, ms=11, color="C2", mec="k", zorder=4)
        pk = self._picked()
        if pk is not None:
            fp, tp = pk
            ring = dict(ms=13, mfc="none", mec="k", mew=1.6, zorder=5)
            ax2.plot([fp], [tp * 1000], "o", **ring)
            ax.plot([1 / fp], [tp * 1000], "o", **ring)
            (xa, xb), (ya, yb) = ax2.get_xlim(), ax2.get_ylim()
            right = (fp - xa) > 0.7 * (xb - xa)            # keep the label inside the axes
            high = (tp * 1000 - ya) > 0.6 * (yb - ya)
            ax2.annotate(f"{fp:g} MHz\n{tp * 1000:.3f} ns", (fp, tp * 1000),
                         xytext=(-14 if right else 14, -36 if high else 14),
                         ha="right" if right else "left",
                         textcoords="offset points", fontsize=9,
                         bbox=dict(boxstyle="round", fc="white", ec="0.6"), zorder=6)
        ax2.set_xlabel("frequency (MHz)")
        ax2.set_ylabel("travel time (ns)")
        ax2.set_title("Centre line vs frequency")
        ax2.legend(loc="best", fontsize=8)
        self.cv.draw_idle()

        if self.rng is None:
            self.rng_lbl.config(text="")
        elif mm is None:
            self.rng_lbl.config(text=f"no centre-line points in {self.rng[0]:g}-{self.rng[1]:g} MHz",
                                foreground="#b00000")
        else:
            (fmin, tmin), (fmax, tmax), n = mm
            self.rng_lbl.config(
                text=f"min {tmin * 1000:.3f} ns at {fmin:g} MHz   max {tmax * 1000:.3f} ns at "
                     f"{fmax:g} MHz   spread {(tmax - tmin) * 1000:.3f} ns   ({n} frequencies)",
                foreground="#006040")

        if cf is None:
            self.lbl.config(text="Fewer than 3 frequencies on the centre line - no fit.")
            self.lbl2.config(text="")
            return
        self.lbl.config(text=f"τ₀ = {cf[1] * 1000:.3f} ± {cf[2] * 1000:.3f} ns"
                             f"   ({cf[1]:.6f} us)   centre line extrapolated to 1/f = 0")
        lm = af.lines_mean(kind)
        sm = (f"SonicPy mean of lines -2..2: {lm[0] * 1000:.3f} ({lm[1] * 1000:.3f}) ns over "
              f"{lm[2]} lines" if lm else "")
        self.lbl2.config(text=f"centre slope {cf[0]:+.4f} us·MHz, {len(x0)} frequencies, "
                              f"line {af.offset[kind]:+d} from the hand overlap   |   {sm}")

    @staticmethod
    def _in_entry(ev):
        return isinstance(ev.widget, (tk.Entry, ttk.Entry))

    def _range_minmax(self):
        """((f, t) of the minimum, (f, t) of the maximum, count) of the centre
        line's travel times within the Range, in MHz and us, or None."""
        if self.rng is None:
            return None
        _, y0, f0 = self.af.line(self.kind.get(), 0)
        lo, hi = self.rng
        m = (f0 >= lo - 1e-9) & (f0 <= hi + 1e-9)
        if not m.any():
            return None
        f, y = f0[m], y0[m]
        i, j = int(np.argmin(y)), int(np.argmax(y))
        return (float(f[i]), float(y[i])), (float(f[j]), float(y[j])), int(m.sum())

    def find_range(self):
        """Min / Max button: mark and copy the extremes within the Range."""
        try:
            lo, hi = sorted(float(v.get()) for v in (self.r_from, self.r_to))
        except ValueError:
            self.rng_lbl.config(text="Range From and To must be numbers", foreground="#b00000")
            return
        self.rng = (lo, hi)
        self.draw()
        self.copy_range()

    def copy_range(self):
        """Put "min <tab> max" of the Range on the clipboard in the chosen
        unit: one paste into Excel fills two neighbouring cells."""
        try:
            boxes = tuple(sorted(float(v.get()) for v in (self.r_from, self.r_to)))
        except ValueError:
            boxes = None
        if self.rng is None or boxes != self.rng:
            self.find_range()            # boxes changed since Min / Max: redo, then copy
            return
        mm = self._range_minmax()
        if mm is None:
            self.copied.config(text="nothing to copy", foreground="#b00000")
            return
        (_, tmin), (_, tmax), _ = mm
        unit = self.unit.get()
        text = (f"{tmin * 1000:.3f}\t{tmax * 1000:.3f}" if unit == "ns"
                else f"{tmin:.6f}\t{tmax:.6f}")
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.copied.config(text="copied min, max " + text.replace("\t", ", ") + " " + unit,
                           foreground="#006040")
        if unit != self.app.copy_unit:
            self.app.copy_unit = unit
            _save_state({"copy_unit": unit})

    def clear_range(self):
        self.rng = None
        self.draw()

    def _picked(self):
        """(frequency MHz, travel time us) of the picked point on the current
        centre line, or None."""
        if self.pick is None:
            return None
        _, y0, f0 = self.af.line(self.kind.get(), 0)
        hit = np.flatnonzero(np.isclose(f0, self.pick))
        return (float(f0[hit[0]]), float(y0[hit[0]])) if hit.size else None

    def step_pick(self, dk):
        """Left/Right arrow: move the pick to the neighbouring frequency."""
        _, _, f0 = self.af.line(self.kind.get(), 0)
        if self.pick is None or not len(f0):
            return
        j = int(np.argmin(np.abs(f0 - self.pick)))
        self.pick = float(f0[min(max(j + dk, 0), len(f0) - 1)])
        self.draw()
        self.copy_pick()

    def copy_pick(self):
        """Copy the picked point's travel time and show it in the bar."""
        pk = self._picked()
        if pk is None:
            return
        fp, tp = pk
        unit = self.unit.get()
        text = f"{tp * 1000:.3f}" if unit == "ns" else f"{tp:.6f}"
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.copied.config(text=f"{fp:g} MHz: {tp:.6f} us = {tp * 1000:.3f} ns  (copied {text} {unit})",
                           foreground="#004080")

    def copy(self):
        """Put "tau0 <tab> error" on the clipboard: one paste into Excel fills
        two neighbouring cells."""
        cf = self.af.fit(self.kind.get(), 0)
        if cf is None:
            self.copied.config(text="nothing to copy", foreground="#b00000")
            return
        unit = self.unit.get()
        if unit == "ns":
            text = f"{cf[1] * 1000:.3f}\t{cf[2] * 1000:.3f}"
        else:
            text = f"{cf[1]:.6f}\t{cf[2]:.6f}"
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.copied.config(text="copied " + text.replace("\t", "  ± ") + " " + unit,
                           foreground="#006000")
        if unit != self.app.copy_unit:
            self.app.copy_unit = unit
            _save_state({"copy_unit": unit})

    def apply(self):
        """Set the overlap window's delay to the extrapolated travel time."""
        cf = self.af.fit(self.kind.get(), 0)
        if cf is not None and self.app.sig is not None:
            self.app._set_delay_us(self.info["sign"] * cf[1])
            self.app._show_overlap()

    def save(self):
        af, kind, info = self.af, self.kind.get(), self.info
        stem = os.path.splitext(os.path.basename(info["file"]))[0]
        rdir = self.app.results_dir
        p = filedialog.asksaveasfilename(
            parent=self, title="Save HPCAT sweep", defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialdir=rdir if rdir and os.path.isdir(rdir) else self.app.curdir,
            initialfile=f"{stem}_HPCAT_{info['from']:g}-{info['to']:g}MHz.csv")
        if not p:
            return
        if self.app._is_loaded_file(p):
            messagebox.showerror("Save", "That is the loaded waveform; choose another name.", parent=self)
            return
        self.app.results_dir = os.path.dirname(p)
        _save_state({"results_dir": self.app.results_dir})
        cf, lm = af.fit(kind, 0), af.lines_mean(kind)
        lines = {k: dict(zip(af.line(kind, k)[2], af.line(kind, k)[1])) for k in af.LINES}
        with open(p, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["# source", info["file"]])
            w.writerow(["# gate_us", info["n1"] * info["dt_us"], info["n2"] * info["dt_us"],
                        "n1", info["n1"], "n2", info["n2"]])
            w.writerow(["# cycles", info["cycles"], "measure", MEASURES[info["measure"]],
                        "refine_step_ns", info["step_ns"]])
            w.writerow(["# hand_overlap_us", af.t_hand, "at_MHz", af.f_hand,
                        "optima", kind, "line_offset", af.offset[kind]])
            if cf is not None:
                w.writerow(["# tau0_us", cf[1], "stderr_us", cf[2], "slope_us_MHz", cf[0]])
            if lm is not None:
                w.writerow(["# sonicpy_mean_lines_us", lm[0], "std_us", lm[1], "n_lines", lm[2]])
            mm = self._range_minmax()
            if mm is not None:
                (fmin, tmin), (fmax, tmax), n = mm
                w.writerow(["# range_MHz", self.rng[0], self.rng[1], "min_us", tmin, "at_MHz", fmin,
                            "max_us", tmax, "at_MHz", fmax, "n_freqs", n])
            w.writerow(["freq_MHz", "inv_freq_per_MHz"] + [f"line{k:+d}_us" for k in af.LINES])
            for f in af.freqs:
                w.writerow([f, 1 / f] + [lines[k].get(f, "") for k in af.LINES])
        self.app._set_status("Wrote " + p)


class PEOApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Baosheng_PEO - PEO_2020 port")
        self.geometry("1100x520")

        # ---- state (names of the original's globals in comments) --------
        self.rec = None              # loaded record
        self.sig = None              # working signal g_1a8 (Signal, Single)
        self.sig_label = None        # (MHz, cycles) of the convolution, None = raw
        self.all_max = 0.0           # g_100 / g_110: whole-record max / min
        self.all_min = 0.0
        self.v0 = 0                  # g_0a0 / g_080: visible sample range
        self.v1 = 0
        self.ymax = 1.0              # g_090 / g_0b0: overlay y scale
        self.ymin = -1.0
        self.zoomk = 1               # g_200
        self.p_range = (None, None)  # g_150 / g_160: set by zoom and Reset
        self.delay = 0.0             # g_170 (samples)
        self.copy_scale = np.float32(1)   # g_288
        self.gate = [0.0, 0.0]       # g_190 / g_1a0
        self.gate_clicks = 0         # g_1e0
        self.gate_pts = []
        self.g_cycles = 0.0          # g_0d0 (shared by Convolve, sweep, batch)
        self.par_from = 0.0          # g_120 / g_130 / g_140 (parForm)
        self.par_to = 0.0
        self.par_step = 0.0
        self.last_file = None        # g_2a0
        self.curdir = os.getcwd()    # CurDir (follows the file dialogs)
        self.loader = load_new_format     # reader of the loaded file (for file stepping)
        st = _load_state()
        self.results_dir = st.get("results_dir")      # last HPCAT results folder
        self.copy_unit = st.get("copy_unit", "us")    # unit of the HPCAT Copy button
        self.sweep_result = None
        self.busy = False
        self.last_btn = None         # overlap-window button that Enter repeats

        self.freq = tk.StringVar(value="60")
        self.cycles = tk.StringVar(value="5")
        self.cycles.trace_add("write", lambda *a: self._cycles_changed())
        self.sw_from = tk.StringVar(value="20")
        self.sw_to = tk.StringVar(value="40")
        self.sw_step = tk.StringVar(value="100")
        self.wave = tk.StringVar(value="")            # g_29c: "P" / "S"
        self.sweep_file = tk.StringVar(value="tempdata.dat")
        self.step_ns = tk.DoubleVar(value=0.2)        # finer-step addition
        self.jump_smp = tk.IntVar(value=JUMP_SAMPLES)
        self.time_var = tk.StringVar(value="")        # travel-time box (us)
        self.hp_from = tk.StringVar(value="30")       # HPCAT sweep parameters
        self.hp_to = tk.StringVar(value="60")
        self.hp_step = tk.StringVar(value="2")
        self.hp_cycles = tk.StringVar(value="5")
        self.hp_measure = "rms"
        self._sel_done = None                         # region selection in progress
        self._sel_x0 = None
        self._sel_first = None
        self._sel_art = []

        self.pardlg = ParamDialog(self)
        self.pardlg.withdraw()

        self._build_menu()
        self._build_main()
        self._build_overlap()

        for win in (self, self.ov):
            for key, fn in (("<Left>", self.shift_left), ("<Right>", self.shift_right),
                            ("<Prior>", self.jump_left), ("<Next>", self.jump_right),
                            ("<Up>", self.y_up), ("<Down>", self.y_down)):
                win.bind(key, lambda e, fn=fn: None if self._typing(e) else fn())
        self.ov.bind("<Return>", self._repeat_last)
        self.ov.bind("<KP_Enter>", self._repeat_last)

        if os.path.exists(DEFAULT_CSV):
            self.after(100, lambda: self._open_record(DEFAULT_CSV, load_new_format))

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_menu(self):
        mb = tk.Menu(self)
        mf = tk.Menu(mb, tearoff=False)
        mf.add_command(label="Open (a1,a2,a3,X,Y)...", command=self.menu_open_aps)
        mf.add_command(label="Open SUNY (.lst)...", command=self.menu_open_suny)
        mf.add_separator()
        mf.add_command(label="multiFile PEO...", command=self.menu_multi_peo)
        mf.add_command(label="mltFile Sweep...", command=self.menu_multi_sweep)
        mf.add_command(label="Auto_Time (original batch)...", command=self.auto_time)
        mf.add_command(label="Change Parameters...", command=self.pardlg.deiconify)
        mf.add_separator()
        mf.add_command(label="Previous file in sequence", command=lambda: self.step_file(-1))
        mf.add_command(label="Next file in sequence", command=lambda: self.step_file(+1))
        mf.add_separator()
        mf.add_command(label="Exit", command=self.destroy)
        mb.add_cascade(label="File", menu=mf)
        self.config(menu=mb)

    def _build_main(self):
        """frmMain: Convolve and Sweep controls over the raw record."""
        bar = ttk.Frame(self, padding=4)
        bar.pack(side=tk.TOP, fill=tk.X)

        f = ttk.LabelFrame(bar, text="Convolve", padding=4)
        f.pack(side=tk.LEFT, fill=tk.Y, padx=2)
        ttk.Label(f, text="Frequency").grid(row=0, column=0, sticky="e")
        ttk.Combobox(f, textvariable=self.freq, values=FREQ_LIST, width=5).grid(row=0, column=1)
        ttk.Label(f, text="Cycles").grid(row=1, column=0, sticky="e")
        ttk.Combobox(f, textvariable=self.cycles, values=CYCLE_LIST, width=5).grid(row=1, column=1)
        ttk.Button(f, text="Convolve", command=self.convolve).grid(
            row=0, column=2, rowspan=2, sticky="nsew", padx=(6, 0))
        ttk.Button(f, text="Save convolved...", command=self.save_convolved).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        ttk.Button(f, text="Overlap window", command=self._show_overlap).grid(
            row=2, column=2, sticky="ew", padx=(6, 0), pady=(2, 0))

        f = ttk.LabelFrame(bar, text="Sweep", padding=4)
        f.pack(side=tk.LEFT, fill=tk.Y, padx=2)
        ttk.Label(f, text="From (MHz)").grid(row=0, column=0, sticky="e")
        ttk.Combobox(f, textvariable=self.sw_from, values=FROM_LIST, width=5).grid(row=0, column=1)
        ttk.Label(f, text="To").grid(row=0, column=2, sticky="e")
        ttk.Combobox(f, textvariable=self.sw_to, values=TO_LIST, width=5).grid(row=0, column=3)
        ttk.Label(f, text="Step (KHz)").grid(row=1, column=0, sticky="e")
        ttk.Combobox(f, textvariable=self.sw_step, values=STEP_KHZ_LIST, width=5).grid(row=1, column=1)
        ttk.Radiobutton(f, text="S Wave", value="S", variable=self.wave).grid(row=1, column=2)
        ttk.Radiobutton(f, text="P wave", value="P", variable=self.wave).grid(row=1, column=3)
        ttk.Label(f, text="Save Sweep File As").grid(row=2, column=0, columnspan=2, sticky="e")
        ttk.Entry(f, textvariable=self.sweep_file, width=14).grid(row=2, column=2, columnspan=2)
        ttk.Button(f, text="Go Sweep", command=self.go_sweep).grid(
            row=0, column=4, rowspan=3, sticky="nsew", padx=(6, 0))

        self.status = ttk.Label(self, text="", anchor="w", padding=(8, 0))
        self.status.pack(side=tk.TOP, fill=tk.X)

        # frmMain picture: raw record / sweep result
        self.fig_raw = Figure(figsize=(11, 3), tight_layout=True)
        self.ax_raw = self.fig_raw.add_subplot(111)
        self.cv_raw = FigureCanvasTkAgg(self.fig_raw, master=self)
        self.cv_raw.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        (self.ln_raw,) = self.ax_raw.plot([], [], color=RED, lw=0.6)
        self.ax_raw.set_ylabel("record")

    def _build_overlap(self):
        """sineForm: overlay on top, the delay buttons right under it, sum below.

        The travel time sits in the middle of the button strip, between the
        Left and Right buttons, so it stays in view next to the traces.
        Enter repeats the last button clicked here, as the original's focused
        button did.
        """
        ov = self.ov = tk.Toplevel(self)
        ov.title("Overlap")
        ov.geometry("1000x780")
        ov.protocol("WM_DELETE_WINDOW", ov.withdraw)
        ov.withdraw()
        ov.columnconfigure(0, weight=1)
        ov.rowconfigure(0, weight=3)
        ov.rowconfigure(3, weight=2)

        def canvas(row, h):
            fig = Figure(figsize=(10, h), tight_layout=True)
            ax = fig.add_subplot(111)
            cv = FigureCanvasTkAgg(fig, master=ov)
            cv.get_tk_widget().grid(row=row, column=0, sticky="nsew")
            return fig, ax, cv

        # overlay
        self.fig_top, self.ax_top, self.cv_top = canvas(0, 4.0)
        (self.ln_orig,) = self.ax_top.plot([], [], color=RED, lw=0.8, label="original")
        (self.ln_copy,) = self.ax_top.plot([], [], color=DARK, lw=0.8, label="copy")
        self.ax_top.legend(loc="upper right", fontsize=8)

        # button strip, laid out as the original's two rows
        ctl = ttk.Frame(ov, padding=(6, 4, 6, 0))
        ctl.grid(row=1, column=0, sticky="ew")
        for c in range(8):
            ctl.columnconfigure(c, weight=2 if c == 3 else 1, uniform="strip")

        def btn(text, fn, r, c):
            self._btn(ctl, text, fn).grid(row=r, column=c, sticky="ew", padx=1, pady=1)

        btn("Y-Down", self.y_down, 0, 0)
        btn("Jump Left", self.jump_left, 0, 1)
        btn("Shift Left", self.shift_left, 0, 2)
        te = self.time_entry = ttk.Entry(ctl, textvariable=self.time_var,
                                         font=("Consolas", 12), justify="center")
        te.grid(row=0, column=3, sticky="ew", padx=4)
        te.bind("<Return>", self._time_typed)
        te.bind("<KP_Enter>", self._time_typed)
        te.bind("<Escape>", lambda e: (ov.focus_set(), self._update_readout()))
        te.bind("<FocusOut>", lambda e: self._update_readout())
        btn("Shift Right", self.shift_right, 0, 4)
        btn("Jump Right", self.jump_right, 0, 5)
        btn("Y Up", self.y_up, 0, 6)
        btn("dt", self.enter_delay, 0, 7)
        nav = ttk.Frame(ctl)
        nav.grid(row=1, column=0, sticky="ew", padx=1, pady=1)
        nav.columnconfigure(0, weight=1, uniform="nav")
        nav.columnconfigure(1, weight=1, uniform="nav")
        self._btn(nav, "◀ file", lambda: self.step_file(-1)).grid(row=0, column=0, sticky="ew")
        self._btn(nav, "file ▶", lambda: self.step_file(+1)).grid(row=0, column=1, sticky="ew")
        btn("HPCAT sweep", self.hpcat_sweep, 1, 1)
        ttk.Label(ctl, text="Mouse Position").grid(row=1, column=2, sticky="e", padx=4)
        self.mouse = ttk.Label(ctl, text="", font=("Consolas", 10), anchor="center",
                               relief="sunken")
        self.mouse.grid(row=1, column=3, sticky="ew", padx=4)
        btn("Zoom In", self.zoom_in, 1, 4)
        btn("Zoom Out", self.zoom_out, 1, 5)
        btn("Reset", self.reset, 1, 6)
        btn("Export", self.export, 1, 7)

        # the additions: shift step, jump size, readout, xlsx export
        extra = ttk.Frame(ov, padding=(8, 2))
        extra.grid(row=2, column=0, sticky="ew")
        ttk.Label(extra, text="Step (ns)").pack(side=tk.LEFT)
        e = ttk.Entry(extra, textvariable=self.step_ns, width=8)
        e.pack(side=tk.LEFT, padx=(4, 2))
        e.bind("<Return>", lambda ev: (self._update_readout(), "break")[1])
        e.bind("<FocusOut>", lambda ev: self._update_readout())
        ttk.Button(extra, text="1 sample", width=9, command=self.step_one_sample).pack(side=tk.LEFT)
        self.lbl_step = ttk.Label(extra, text="", width=14)
        self.lbl_step.pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(extra, text="Jump (samples)").pack(side=tk.LEFT)
        ttk.Entry(extra, textvariable=self.jump_smp, width=7).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Button(extra, text="Export xlsx", command=self.export_view).pack(side=tk.LEFT)
        self.info = ttk.Label(extra, text="", font=("Segoe UI", 10, "bold"), anchor="e")
        self.info.pack(side=tk.RIGHT)

        # sum (swpPic)
        self.fig_bot, self.ax_bot, self.cv_bot = canvas(3, 2.6)
        (self.ln_sum,) = self.ax_bot.plot([], [], color=DARK, lw=0.8)
        self.ax_bot.set_xlabel("time (us) = sample index x dt")
        self.gate_art = []

        self.ov_status = ttk.Label(ov, text="", anchor="w", padding=(8, 0))
        self.ov_status.grid(row=4, column=0, sticky="ew")

        self.cv_top.mpl_connect("button_press_event", self.on_top_click)
        self.cv_top.mpl_connect("motion_notify_event", self.on_top_move)
        self.cv_bot.mpl_connect("button_press_event", self.on_bot_click)
        for cv in (self.cv_top, self.cv_bot):
            for ev in ("button_press_event", "motion_notify_event", "button_release_event"):
                cv.mpl_connect(ev, self._sel_event)
        ov.bind("<Escape>", lambda e: self._sel_cancel())

    def _btn(self, parent, text, fn):
        """A button whose click is remembered for Enter (and keeps the focus)."""
        b = ttk.Button(parent, text=text)
        b.config(command=lambda: self._press(b, fn))
        return b

    def _press(self, b, fn):
        self.last_btn = b
        b.focus_set()
        fn()

    def _repeat_last(self, event):
        if self._typing(event):
            return
        if self._sel_done is not None:
            self._sel_keep()
            return "break"
        if self.last_btn is None:
            return
        self.last_btn.invoke()
        return "break"

    def _show_overlap(self):
        rec, lab = self.rec, self.sig_label
        name = os.path.basename(rec.path) if rec else ""
        what = f"{lab[0]:g} MHz x {lab[1]:g} cycles" if lab else "raw"
        self.ov.title(f"Overlap - {name} - {what}" if rec else "Overlap")
        self.ov.deiconify()
        self.ov.lift()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _typing(self, event):
        w = self.focus_get()
        return isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox))

    def _cycles_changed(self):
        self.g_cycles = vb_val(self.cycles.get())     # cCombo2_Change

    def _dt_us(self):
        return self.rec.dt * 1e6

    def step_samples(self):
        """Shift step in samples (exactly 1 when the box holds one sample)."""
        if self.rec is None:
            return 1.0
        try:
            ns = float(self.step_ns.get())
        except (tk.TclError, ValueError):
            return 1.0
        s = ns / (self.rec.dt * 1e9)
        if s <= 0:
            return 1.0
        return float(round(s)) if is_integer(s) else s

    def step_one_sample(self):
        if self.rec is not None:
            self.step_ns.set(round(self.rec.dt * 1e9, 9))
        self._update_readout()

    def _set_status(self, text):
        self.status.config(text=text)
        self.ov_status.config(text=text, foreground="")
        self.update_idletasks()

    def _ask_open(self, title, types):
        p = filedialog.askopenfilename(title=title, filetypes=types, initialdir=self.curdir)
        if p:
            self.curdir = os.path.dirname(p)
        return p

    def _ask_save(self, title, initial=""):
        p = filedialog.asksaveasfilename(title=title, initialdir=self.curdir,
                                         initialfile=initial, confirmoverwrite=False)
        if p:
            self.curdir = os.path.dirname(p)
        return p

    def _need_record(self):
        if self.rec is None:
            messagebox.showinfo("PEO", "Open a data file first.")
            return False
        return True

    def _need_signal(self):
        if self.sig is None:
            messagebox.showinfo("PEO", "Convolve first (Cycles = 0 uses the raw record).")
            return False
        return True

    def _begin(self):
        self.busy = True
        self.config(cursor="watch")
        self.ov.config(cursor="watch")
        self.update_idletasks()

    def _end(self):
        self.busy = False
        self.config(cursor="")
        self.ov.config(cursor="")
        self._set_status("")

    # ------------------------------------------------------------------
    # file menu
    # ------------------------------------------------------------------
    def menu_open_aps(self):
        p = self._ask_open("Open Single Data Files (New Data Format-a1,a2,a3,X,Y)",
                           [("All Files", "*.*")])
        if p:
            self._open_record(p, load_new_format)

    def menu_open_suny(self):
        p = self._ask_open("Open Single SUNY Data Files( Exported from Uxpert X-Y format)",
                           [("All Files", "*.*")])
        if p:
            self._open_record(p, load_suny)

    def _open_record(self, path, loader):
        if self.last_file and os.path.normcase(path) == os.path.normcase(self.last_file):
            self._set_status("That file is already loaded (the original ignores re-opening it).")
            return
        self._begin()
        try:
            self._set_status(f"Loading {os.path.basename(path)} ...")
            rec = loader(path)
        except Exception as exc:
            self._end()
            messagebox.showerror("Load error", str(exc))
            return
        self.rec = rec
        self.loader = loader
        self.sig = None
        self.delay = 0.0
        self.last_file = path
        self.curdir = os.path.dirname(path)
        self.title(f"Baosheng_PEO - {path}")
        self.step_ns.set(round(rec.dt * 1e9, 9))
        self.gate = [0.0, 0.0]
        self.gate_clicks = 0
        self._clear_gate()
        self.sweep_result = None
        self._draw_raw()
        self._clear_peo()
        self._end()
        self._update_readout()

    def step_file(self, k):
        """Previous / next file of the loaded file's numbered sequence.

        Loads it, convolves at the same frequency and cycles, and keeps the
        view (zoom window), delay, copy flip, step and gate, so only the
        overlap needs touching up.
        """
        if self.busy or not self._need_record():
            return
        seq = file_sequence(self.rec.path)
        cur = [os.path.normcase(os.path.abspath(p)) for p in seq]
        here = os.path.normcase(os.path.abspath(self.rec.path))
        j = cur.index(here) + k if here in cur else -1
        if not 0 <= j < len(seq):
            self._prompt(f"No {'next' if k > 0 else 'previous'} file after "
                         f"{os.path.basename(self.rec.path)} in this folder.")
            return
        path = seq[j]
        old = self.rec
        self._begin()
        try:
            self._set_status(f"Loading {os.path.basename(path)} ...")
            rec = self.loader(path)
        except Exception as exc:
            self._end()
            self._prompt(f"Could not load {os.path.basename(path)}: {exc}")
            return
        r = old.dt / rec.dt          # sample counts are rescaled if dt changed
        keep_v0, keep_v1, keep_zoom = self.v0, self.v1, self.zoomk
        self.rec = rec
        self.last_file = path
        self.curdir = os.path.dirname(path)
        self.title(f"Baosheng_PEO - {path}")
        lab = self.sig_label
        if lab is not None:
            self._set_status(f"Convolving {os.path.basename(path)} at {lab[0]:g} MHz x "
                             f"{lab[1]:g} cycles ...")
            ans = convolve_record(rec, lab[0], lab[1], 0.0)
        else:
            ans = rec.raw
        self._show_convolved(ans)
        self.sig = Signal(as_single(ans), single=True)
        if abs(r - 1) > 1e-6:
            self.delay = self.delay * r
            self.gate = [float(math.floor(g * r)) for g in self.gate]
            keep_v0, keep_v1 = int(keep_v0 * r), int(keep_v1 * r)
        self.v0, self.v1, self.zoomk = max(0, keep_v0), min(rec.npts, keep_v1), keep_zoom
        self._rescale_visible()
        self.sweep_result = None
        self._draw_raw()
        self._end()
        if self.gate[1] - self.gate[0] >= 10:
            self._shade_gate()
        self.redraw()
        self._show_overlap()
        self._set_status(f"{os.path.basename(path)}  ({j + 1} of {len(seq)})")

    # ------------------------------------------------------------------
    # convolve
    # ------------------------------------------------------------------
    def convolve(self):
        """Convolve in memory.

        The original forced a Save dialog here, and that save once overwrote
        a raw waveform.  Use "Save convolved..." to write the file instead.
        """
        if not self._need_record():
            return
        self.copy_scale = np.float32(1)
        cyc = vb_val(self.cycles.get())
        f = vb_val(self.freq.get())
        self.g_cycles = cyc
        rec = self.rec
        self._begin()
        if f != 0 and cyc != 0:
            self._set_status(f"Convolving with {f:g} MHz x {cyc:g} cycles ...")
            ans = convolve_record(rec, f, cyc, 0.0)
            self._show_convolved(ans)
            self.sig = Signal(as_single(ans), single=True)
            self.sig_label = (f, cyc)
        else:
            self._show_convolved(rec.raw)
            self.sig = Signal(as_single(rec.raw), single=True)
            self.sig_label = None
        self._end()
        self.redraw()
        self._show_overlap()

    def _is_loaded_file(self, path):
        return bool(self.rec) and os.path.normcase(os.path.abspath(path)) == \
            os.path.normcase(os.path.abspath(self.rec.path))

    def save_convolved(self):
        """Write the convolved record as the original did: 0,0,0,time,amp."""
        if not self._need_signal():
            return
        if self.sig_label is None:
            messagebox.showinfo("Save convolved", "Cycles = 0: the signal is the raw record.")
            return
        rec = self.rec
        f, cyc = self.sig_label
        stem = os.path.splitext(os.path.basename(rec.path))[0]
        out = filedialog.asksaveasfilename(
            title="Save convolved waveform", initialdir=self.curdir,
            initialfile=f"{stem}-{vb_format_hash(f)}MHz-{vb_format_hash(cyc)}cyc.dat",
            defaultextension=".dat", filetypes=[("Data files", "*.dat"), ("All files", "*.*")])
        if not out:
            return
        if self._is_loaded_file(out):
            messagebox.showerror("Save convolved", "That is the loaded waveform; choose another name.")
            return
        self.curdir = os.path.dirname(out)
        sig = self.sig.a
        self._begin()
        try:
            with VBWriter(out) as w:
                for i in range(1, rec.npts):
                    w.write(0, 0, 0, float(rec.t[i]), sig[i])
        finally:
            self._end()
        self._set_status("Wrote " + out)

    def _show_convolved(self, a):
        """proc32: whole-record view and y range of the new signal."""
        rec = self.rec
        seg = a[1:rec.npts + 1]
        self.ymax = float(max(np.float32(-1000), np.max(seg)))
        self.ymin = float(min(1e7, np.min(seg)))
        self.all_max, self.all_min = self.ymax, self.ymin
        self.v0, self.v1 = 0, rec.npts
        self.zoomk = 1

    # ------------------------------------------------------------------
    # delay / amplitude / view buttons
    # ------------------------------------------------------------------
    def _move(self, dd):
        if self.busy or not self._need_signal():
            return
        self.delay = self.delay + dd
        if is_integer(self.delay):
            self.delay = float(round(self.delay))
        self.redraw()

    def shift_left(self):
        self._move(+self.step_samples())

    def shift_right(self):
        self._move(-self.step_samples())

    def jump_left(self):
        self._move(+int(self.jump_smp.get()))

    def jump_right(self):
        self._move(-int(self.jump_smp.get()))

    def y_up(self):
        if self.sig is not None:
            self.copy_scale = np.float32(self.copy_scale + Y_STEP)
            self.redraw()

    def y_down(self):
        if self.sig is not None:
            self.copy_scale = np.float32(self.copy_scale - Y_STEP)
            self.redraw()

    def enter_delay(self):
        """dt button: InputBox "Enter Estimated time" (us)."""
        if not self._need_signal():
            return
        s = simpledialog.askstring("Travel Time Delay", "Enter Estimated time", parent=self.ov)
        self._set_delay_us(vb_val(s or ""))

    def _set_delay_us(self, us):
        """Delay = Int(t / dt), counted in shift steps."""
        st = self.step_samples()
        self.delay = float(math.floor(us / self._dt_us() / st + 1e-9) * st)
        if is_integer(self.delay):
            self.delay = float(round(self.delay))
        self.redraw()

    def _time_typed(self, event=None):
        """Enter in the travel-time box: jump to the typed time (us)."""
        try:
            us = float(self.time_var.get())
        except ValueError:
            us = None
        self.ov.focus_set()
        if us is not None and self.sig is not None:
            self._set_delay_us(us)
        else:
            self._update_readout()
        return "break"

    def _rescale_visible(self):
        """display_it4: y range from the visible original."""
        self.p_range = (self.v0, self.v1)
        seg = self.sig.a[self.v0:self.v1 + 1]
        if seg.size:
            self.ymax = float(max(0.0, float(np.max(seg))))
            self.ymin = float(min(100000.0, float(np.min(seg))))

    def zoom_in(self):
        if not self._need_signal():
            return
        k = self.zoomk + 1
        v1, v0 = self.v1 - k * 5, self.v0 + k * 5
        if v1 <= v0:
            messagebox.showinfo("Zoom", " Too fine to display")
            return
        self.zoomk, self.v0, self.v1 = k, v0, v1
        self._rescale_visible()
        self.redraw()

    def zoom_out(self):
        if not self._need_signal():
            return
        k = self.zoomk
        self.v1 = min(N_FFT, self.v1 + k * 25)
        self.v0 = max(0, self.v0 - k * 25)
        self._rescale_visible()
        self.redraw()

    def reset(self):
        if not self._need_signal():
            return
        self._clear_gate(keep_values=True)
        self.v0, self.v1 = 0, self.rec.npts
        self.p_range = (0, self.rec.npts)
        self.delay = 0.0
        self.ymax, self.ymin = self.all_max, self.all_min
        self.copy_scale = np.float32(1)
        self.zoomk = 1
        self.redraw()

    # ------------------------------------------------------------------
    # mouse
    # ------------------------------------------------------------------
    def _index_at(self, xdata):
        return math.floor(xdata / self._dt_us())

    def on_top_click(self, ev):
        if ev.button != 3 or ev.xdata is None or self.sig is None:
            return
        c = self._index_at(ev.xdata)
        self.zoomk = 1
        self.v1 = min(N_FFT, c + RCLICK_HALF)
        self.v0 = max(0, c - RCLICK_HALF)
        self._rescale_visible()
        self.redraw()

    def on_top_move(self, ev):
        if ev.xdata is None or ev.ydata is None:
            self.mouse.config(text="")
            return
        self.mouse.config(text=f"{ev.xdata:.5f}   {ev.ydata:.4f}")

    def on_bot_click(self, ev):
        """Two right-clicks on the sum panel set the gate (overlap region)."""
        if ev.button != 3 or ev.xdata is None or self.sig is None:
            return
        n = float(self._index_at(ev.xdata))
        if self.gate_clicks == 0:
            self._clear_gate()
        self.gate_clicks += 1
        if self.gate_clicks == 1:
            self.gate[0] = n
            self.gate_pts = [(ev.xdata, ev.ydata)]
            self.gate_art.append(self.ax_bot.plot([ev.xdata], [ev.ydata], "o",
                                                  mfc="none", color=GATE)[0])
        else:
            self.gate[1] = n
            (x1, y1), (x2, y2) = self.gate_pts[0], (ev.xdata, ev.ydata)
            self.gate_art.append(self.ax_bot.plot([ev.xdata], [ev.ydata], "o",
                                                  mfc="none", color=GATE)[0])
            self.gate_art.append(self.ax_bot.plot([x1, x2, x2, x1, x1], [y1, y1, y2, y2, y1],
                                                  color="black", lw=0.8)[0])
            self.gate_clicks = 0
        self.cv_bot.draw_idle()
        self._update_readout()

    def _clear_gate(self, keep_values=True):
        for a in self.gate_art:
            a.remove()
        self.gate_art = []
        self.gate_pts = []
        self.gate_clicks = 0
        if not keep_values:
            self.gate = [0.0, 0.0]

    # ------------------------------------------------------------------
    # drawing
    # ------------------------------------------------------------------
    def _draw_raw(self):
        rec = self.rec
        i = np.arange(1, rec.npts + 1, 2)
        self.ln_raw.set_data(i * self._dt_us(), rec.raw[i])
        self.ax_raw.set_ylabel("record")
        self.ax_raw.set_xlabel("")
        self.ax_raw.relim()
        self.ax_raw.autoscale()
        self.cv_raw.draw_idle()

    def _clear_peo(self):
        for ln in (self.ln_orig, self.ln_copy, self.ln_sum):
            ln.set_data([], [])
        self.cv_top.draw_idle()
        self.cv_bot.draw_idle()

    def redraw(self):
        if self.sig is None:
            self._update_readout()
            return
        dtu = self._dt_us()
        i = np.arange(self.v0, self.v1 + 1)
        stride = max(1, i.size // 60000)
        i = i[::stride]
        x = i * dtu
        orig = self.sig.a[i]
        sh = self.sig.at(i + self.delay)
        self.ln_orig.set_data(x, orig)
        self.ln_copy.set_data(x, self.copy_scale * sh)
        self.ln_sum.set_data(x, (np.asarray(sh, np.float32) + orig).astype(np.float32))
        lo, hi = x[0], x[-1] if x[-1] > x[0] else x[0] + dtu
        self.ax_top.set_xlim(lo, hi)
        self.ax_bot.set_xlim(lo, hi)
        ymax, ymin = self.ymax, self.ymin
        if ymax <= ymin:
            ymax = ymin + 1e-6
        self.ax_top.set_ylim(ymin, ymax)
        top2 = 2 * self.ymax
        self.ax_bot.set_ylim(ymin, top2 if top2 > ymin else ymin + 1e-6)
        self.cv_top.draw_idle()
        self.cv_bot.draw_idle()
        self._update_readout()

    def _update_readout(self):
        st = self.step_samples()
        if self.rec is None:
            self.lbl_step.config(text="")
            self.time_var.set("")
            self.info.config(text="")
            return
        self.lbl_step.config(text=f"= {st:g} sample" + ("" if st == 1 else "s"))
        t_us = self.delay * self.rec.dt * 1e6
        try:
            editing = self.focus_get() is self.time_entry
        except KeyError:
            editing = False
        if not editing:
            self.time_var.set(f"{t_us:.6f}")
        g = self.gate
        gate = (f"gate {g[0] * self._dt_us():.4f}-{g[1] * self._dt_us():.4f} us"
                if (g[0] or g[1]) else "gate: right-click sum plot twice")
        self.info.config(
            text=f"{t_us * 1000:.3f} ns ({self.delay:g} smp)   copy x"
                 f"{float(self.copy_scale):.2f}   {gate}")

    # ------------------------------------------------------------------
    # export (sineForm Export button) and the figure export addition
    # ------------------------------------------------------------------
    def export(self):
        """sineForm Export: the visible samples as 0,0,index,time,amp."""
        if not self._need_signal():
            return
        out = self._ask_save("Export File Names")
        if not out:
            return
        if self._is_loaded_file(out):
            messagebox.showerror("Export", "That is the loaded waveform; choose another name.")
            return
        rec, sig = self.rec, self.sig.a
        with VBWriter(out) as w:
            for i in range(self.v0, self.v1 + 1):
                if i == 0:
                    w.write(0, 0, i, None, None)
                else:
                    w.write(0, 0, i, float(rec.t[i]), sig[i])
        self._set_status(f"Exported samples {self.v0}-{self.v1} to {out}")

    def export_view(self):
        """Write the visible window to Excel for re-plotting (WaveformPlotter).

        Sheet "waveform": time_us (record time), raw_amplitude, the
        convolved signal (filtered_amplitude_<f>MHz_<n>cyc) and the shifted
        copy; sheet "info": the settings.
        """
        if not self._need_signal():
            return
        rec = self.rec
        stem = os.path.splitext(os.path.basename(rec.path))[0]
        lab = self.sig_label
        tag = f"{lab[0]:g}MHz" if lab else "raw"
        p = filedialog.asksaveasfilename(
            title="Export visible waveform to Excel", defaultextension=".xlsx",
            filetypes=[("Excel workbook", "*.xlsx")], initialdir=self.curdir,
            initialfile=f"{stem}_{tag}_view.xlsx")
        if not p:
            return
        i = np.arange(max(self.v0, 1), min(self.v1, rec.count) + 1)
        cols = {"time_us": rec.t[i] * 1e6, "raw_amplitude": rec.raw[i]}
        if lab:
            cols[f"filtered_amplitude_{lab[0]:g}MHz_{lab[1]:g}cyc"] = self.sig.a[i].astype(np.float64)
        cols["copy_shifted"] = (self.copy_scale * self.sig.at(i + self.delay)).astype(np.float64)
        wave_df = pd.DataFrame(cols)
        info_df = pd.DataFrame({
            "field": ["source_file", "convolved", "center_freq_MHz", "cycles",
                      "window_start_us", "window_end_us", "n_samples",
                      "sample_interval_us", "delay_samples", "travel_time_us",
                      "copy_scale"],
            "value": [os.path.basename(rec.path), "yes" if lab else "no",
                      lab[0] if lab else float("nan"), lab[1] if lab else float("nan"),
                      float(rec.t[i[0]] * 1e6), float(rec.t[i[-1]] * 1e6), int(i.size),
                      self._dt_us(), self.delay, self.delay * self._dt_us(),
                      float(self.copy_scale)],
        })
        try:
            with pd.ExcelWriter(p, engine="openpyxl") as xl:
                wave_df.to_excel(xl, sheet_name="waveform", index=False)
                info_df.to_excel(xl, sheet_name="info", index=False)
        except Exception as exc:
            messagebox.showerror("Export view", str(exc))
            return
        self._set_status(f"Wrote {len(wave_df)} samples to {p}")

    # ------------------------------------------------------------------
    # HPCAT sweep (addition; replaces the Auto_Time button)
    # ------------------------------------------------------------------
    def hpcat_sweep(self):
        """Travel time at each frequency, extrapolated to 1/f = 0.

        Needs a convolved signal and the second echo overlapped by hand.
        Asks for the overlap region, then the frequencies, and opens the
        result window.
        """
        if self.busy or not self._need_signal():
            return
        if self.sig_label is None:
            self._prompt("HPCAT sweep: convolve at a frequency first (Cycles > 0).")
            return
        if self.delay == 0:
            self._prompt("HPCAT sweep: overlap the two echoes by hand first (Shift / Jump); "
                         "the sweep starts from that overlap.")
            return
        self._select_region(self._hpcat_ask)

    def _hand_kind(self):
        """Optima matching the hand overlap: a copy flipped with Y-Down was
        matched out of phase (minima of the overlap), an upright copy in
        phase (maxima).  None when the copy is scaled to 0."""
        if self.copy_scale < 0:
            return "min"
        return "max" if self.copy_scale > 0 else None

    def _hpcat_ask(self):
        self.hp_cycles.set(f"{self.sig_label[1]:g}")
        dlg = HPCATDialog(self)
        self.wait_window(dlg)
        if dlg.result is not None:
            self._hpcat_run(*dlg.result)

    def _hpcat_run(self, fr, to, step, cyc, measure):
        self.hp_measure = measure
        nf = int(math.floor((to - fr) / step + 1e-9)) + 1
        freqs = [round(fr + k * step, 9) for k in range(nf)]
        n1, n2 = self.gate
        d = self.delay
        sign = 1 if d > 0 else -1
        if d < 0:
            # copy moved right (negative delay): the region marks the later
            # echo, so move it onto the earlier one and measure forward
            n1, n2 = float(math.floor(n1 + d)), float(math.floor(n2 + d))
            d = -d
        st = self.step_samples()
        opt = {"max": [], "min": []}
        self._begin()
        try:
            for k, f in enumerate(freqs, start=1):
                self._set_status(f"HPCAT sweep {k}/{nf}: {f:g} MHz ...")
                self.update()
                _, _, o = hpcat_scan(self.rec, f, cyc, n1, n2, d, st, measure)
                for key in opt:
                    opt[key].append(o[key])
        except Exception as exc:
            messagebox.showerror("HPCAT sweep", str(exc), parent=self.ov)
            return
        finally:
            self._end()
        af = ArrowFit(freqs, opt, d * self._dt_us(), self.sig_label[0])
        info = {"file": self.rec.path, "from": fr, "to": to, "step": step, "cycles": cyc,
                "measure": measure, "n1": n1, "n2": n2, "dt_us": self._dt_us(), "sign": sign,
                "kind": self._hand_kind(),
                "step_ns": st * self._dt_us() * 1000}
        HPCATWindow(self, af, info)
        self._set_status(f"HPCAT sweep: {nf} frequencies")

    def _select_region(self, done):
        """Let the user drag across (or click the two ends of) a region on
        either plot of the overlap window; then set the gate and call done().
        With a gate already set, Enter keeps it."""
        self._sel_done = done
        self._sel_x0 = None
        self._sel_first = None
        self._sel_clear_art()
        self._show_overlap()
        if self.gate[1] - self.gate[0] >= 10:
            self._shade_gate()
            self._prompt("Press Enter to keep the shaded region, or drag across a new one "
                         "(or click its start and end).   Esc cancels.")
        else:
            self._clear_gate()
            self._prompt("Drag across the overlap region on either plot, or click its start "
                         "and then its end.   Esc cancels.")

    def _shade_gate(self):
        self._clear_gate()
        lo, hi = (g * self._dt_us() for g in self.gate)
        for ax in (self.ax_top, self.ax_bot):
            self.gate_art.append(ax.axvspan(lo, hi, color=GATE, alpha=0.10, lw=0))
        self.cv_top.draw_idle()
        self.cv_bot.draw_idle()

    def _sel_keep(self):
        """Enter during region selection: keep the current gate."""
        if self.gate[1] - self.gate[0] < 10:
            return
        done = self._sel_done
        self._sel_done = None
        self._sel_x0 = self._sel_first = None
        self._sel_clear_art()
        self._prompt("")
        done()

    def _prompt(self, text):
        self.ov_status.config(text=text, foreground="#b00000" if text else "")
        if text:
            self.bell()

    def _sel_clear_art(self):
        for a in self._sel_art:
            a.remove()
        self._sel_art = []
        self.cv_top.draw_idle()
        self.cv_bot.draw_idle()

    def _sel_show(self, a, b):
        self._sel_clear_art()
        for ax in (self.ax_top, self.ax_bot):
            if a == b:
                self._sel_art.append(ax.axvline(a, color=GATE, lw=1))
            else:
                self._sel_art.append(ax.axvspan(min(a, b), max(a, b), color=GATE, alpha=0.15, lw=0))

    def _sel_event(self, ev):
        if self._sel_done is None or ev.xdata is None or ev.inaxes not in (self.ax_top, self.ax_bot):
            return
        if ev.name == "button_press_event" and ev.button == 1:
            self._sel_x0 = (ev.xdata, ev.x)
        elif ev.name == "motion_notify_event" and self._sel_x0 is not None:
            self._sel_show(self._sel_x0[0], ev.xdata)
        elif ev.name == "button_release_event" and ev.button == 1 and self._sel_x0 is not None:
            (x0, px0), self._sel_x0 = self._sel_x0, None
            if abs(ev.x - px0) > 4:
                self._sel_finish(x0, ev.xdata)
            elif self._sel_first is None:
                self._sel_first = ev.xdata
                self._sel_show(ev.xdata, ev.xdata)
                self._prompt("Now click the end of the region.   Esc cancels.")
            else:
                self._sel_finish(self._sel_first, ev.xdata)

    def _sel_cancel(self):
        if self._sel_done is not None:
            self._sel_done = None
            self._sel_x0 = self._sel_first = None
            self._sel_clear_art()
            self._prompt("")

    def _sel_finish(self, a, b):
        lo, hi = sorted((a, b))
        done = self._sel_done
        self._sel_done = None
        self._sel_first = None
        self._sel_clear_art()
        self._prompt("")
        n1 = float(math.floor(lo / self._dt_us()))
        n2 = float(math.floor(hi / self._dt_us()))
        if n2 - n1 < 10:
            self._sel_done = done
            self._prompt("That region is too narrow - drag across the overlap region again.   "
                         "Esc cancels.")
            return
        self.gate = [n1, n2]
        self._shade_gate()
        self._update_readout()
        done()

    # ------------------------------------------------------------------
    # Go Sweep (single record, gate from the sum panel)
    # ------------------------------------------------------------------
    def _gate_n(self):
        """Gate start / end samples: Int(n1), CSng(Int(n2))."""
        n1 = float(math.floor(self.gate[0]))
        n2 = float(np.float32(math.floor(self.gate[1])))
        return n1, n2

    def _freq_steps(self, fr, to, step):
        """For f = fr To to Step step, with f = Format(f, "###.##") at the
        end of each pass, as the original's loop does."""
        f = fr
        while (f <= to) if step > 0 else (f >= to):
            yield f
            f = vb_val(vb_format_hash(f)) + step

    def go_sweep(self):
        if not self._need_record():
            return
        n1, n2 = self._gate_n()
        if n1 == 0 and n2 == 0:
            messagebox.showinfo("Go Sweep", " Please select overlap region first")
            return
        rec = self.rec
        name = self.sweep_file.get()
        path = name if os.path.isabs(name) else os.path.join(self.curdir, name)
        if self._is_loaded_file(path):
            messagebox.showerror("Go Sweep", "The sweep file name is the loaded waveform; change it.")
            return
        fr = vb_val(self.sw_from.get())
        to = vb_val(self.sw_to.get())
        stepk = vb_val(self.sw_step.get())
        self.g_cycles = vb_val(self.cycles.get())
        cyc = self.g_cycles
        if stepk == 0:
            messagebox.showerror("Go Sweep", "Step must not be 0.")
            return
        d = self.delay
        self._begin()
        t_start = _vb_timer()
        res = []
        try:
            with VBWriter(path) as w:
                w.write("X1=", self.p_range[0], "X2=", self.p_range[1], "n1= ", n1,
                        "n2=", np.float32(n2), "Delay:", _vb_numval(d))
                w.write(" Gated from ", n1 * rec.dt * 1000000, "to ", n2 * rec.dt * 1000000)
                w.write("From (MHz)", fr, "To ", to, "Step ", stepk / 1000)
                w.write(" Gated from ", n1 * rec.dt, "to ", n2 * rec.dt)
                steps = list(self._freq_steps(fr, to, stepk / 1000))
                for k, f in enumerate(steps, start=1):
                    self._set_status(f"Sweep {k}/{len(steps)}: {f:.3f} MHz ...")
                    self.update()
                    sig, b8, d4, f0, c10, e128, f144 = sweep_step(rec, f, cyc, n1, n2, d)
                    self.sig = sig
                    res.append((fr + (k - 1) * stepk / 1000, f0))
                    w.write(vb_format_hash(f), b8, d4, f0, c10, e128, f144)
                w.write(" Starting from:", t_start, " End at ", _vb_timer())
        finally:
            self._end()
        self.sweep_result = np.array(res)
        self._draw_sweep()
        self._show_convolved(self.sig.a.astype(np.float64))
        self.redraw()
        self._show_overlap()
        self._set_status(f"Sweep written to {path}")

    def _draw_sweep(self):
        r = self.sweep_result
        if r is None or not len(r):
            return
        self.ln_raw.set_data(r[:, 0], r[:, 1])
        self.ax_raw.set_ylabel("sum amplitude")
        self.ax_raw.set_xlabel("frequency (MHz)")
        self.ax_raw.relim()
        self.ax_raw.autoscale()
        self.cv_raw.draw_idle()

    # ------------------------------------------------------------------
    # batch routines
    # ------------------------------------------------------------------
    def _batch_params(self):
        """Parameters of the batch routines (parForm, or the defaults)."""
        if self.g_cycles == 0 and self.par_to == 0:
            self.g_cycles, self.par_to, self.par_from, self.par_step = 5.0, 70.0, 30.0, 10.0
        if self.par_step == 0:
            messagebox.showerror("Parameters", "Set the parameters first (File > Change Parameters).")
            return None
        fs = []
        f = self.par_from
        while (f <= self.par_to) if self.par_step > 0 else (f >= self.par_to):
            fs.append(f)
            f = f + self.par_step
        return fs, self.g_cycles

    def menu_multi_peo(self):
        """multiFile PEO: convolve every file of a list at the parForm frequencies."""
        lst = self._ask_open("Open File Containing Multi-File Names (New Format Data)",
                             [("All Files (*.lst)", "*.lst"), ("All Files", "*.*")])
        if not lst or (self.last_file and os.path.normcase(lst) == os.path.normcase(self.last_file)):
            return
        self.last_file = lst
        self.pardlg.deiconify()
        bp = self._batch_params()
        if bp is None:
            return
        fs, cyc = bp
        base = os.path.dirname(lst)
        names = [v for v in _input_fields(open(lst, errors="replace")) if v != ""]
        self._begin()
        try:
            for name in names:
                rec = load_new_format(os.path.join(base, name))
                self.rec = rec
                for f in fs:
                    self._set_status(f"multiFile PEO: {name} {f:g} MHz")
                    self.update()
                    sig = as_single(convolve_record(rec, f, cyc, 0.0))
                    with VBWriter(os.path.join(base, f"{name}-{vb_str(f)}-{vb_str(cyc)}")) as w:
                        for i in range(1, rec.npts):
                            w.write(0, 0, 0, float(rec.t[i]), sig[i])
                self.sig = Signal(as_single(rec.raw), single=True)
        except Exception as exc:
            messagebox.showerror("multiFile PEO", str(exc))
        finally:
            self._end()
        if self.rec is not None:
            self._draw_raw()
            self._show_convolved(self.rec.raw)
            self.redraw()

    def menu_multi_sweep(self):
        """mltFile Sweep: list lines are  name, gate start, gate end, delay (us)."""
        if self.wave.get() == "":
            messagebox.showinfo("mltFile Sweep", " You have to select P or S wave")
            return
        lst = self._ask_open("Open File Containing Multi-File Names (New Format Data)",
                             [("All Files (*.txt)", "*.txt"), ("All Files", "*.*")])
        if not lst or (self.last_file and os.path.normcase(lst) == os.path.normcase(self.last_file)):
            return
        base = os.path.dirname(lst)
        fr = vb_val(self.sw_from.get())
        to = vb_val(self.sw_to.get())
        stepk = vb_val(self.sw_step.get())
        self.g_cycles = vb_val(self.cycles.get())
        cyc = self.g_cycles
        if stepk == 0:
            messagebox.showerror("mltFile Sweep", "Step must not be 0.")
            return
        fields = _input_fields(open(lst, errors="replace"))
        rows = [fields[k:k + 4] for k in range(0, len(fields) - 3, 4)]
        self._begin()
        try:
            for name, gs, ge, dl in rows:
                if len(name) == 0:
                    break
                rec = load_new_format(os.path.join(base, name + ".csv"))
                self.rec = rec
                dtu = rec.dt * 1000000
                n1 = float(math.floor(vb_val(gs) / dtu))
                n2 = float(math.floor(vb_val(ge) / dtu))
                d = float(math.floor(vb_val(dl) / dtu))
                self.delay = d
                out = os.path.join(base, f"{name}-{self.wave.get()}-{vb_str(fr)}-{vb_str(to)}.swp")
                t_start = _vb_timer()
                with VBWriter(out) as w:
                    w.write("X1=", self.p_range[0], "X2=", self.p_range[1], "n1= ", n1,
                            "n2=", n2, "Delay:", _vb_numval(d))
                    w.write(" Gated from ", n1 * rec.dt * 1000000, "to ", n2 * rec.dt * 1000000)
                    w.write("From (MHz)", fr, "To ", to, "Step ", stepk / 1000)
                    steps = list(self._freq_steps(fr, to, stepk / 1000))
                    for k, f in enumerate(steps, start=1):
                        self._set_status(f"mltFile Sweep: {name} {k}/{len(steps)} ({f:.3f} MHz)")
                        self.update()
                        sig, bc, d8, f4 = multi_sweep_step(rec, f, cyc, n1, n2, d)
                        self.sig = sig
                        w.write(vb_format_hash(f), bc, d8, f4)
                    w.write(" Starting from:", t_start, " End at ", _vb_timer())
        except Exception as exc:
            messagebox.showerror("mltFile Sweep", str(exc))
        finally:
            self._end()
        self.last_file = lst
        self.wave.set("")
        if self.rec is not None and self.sig is not None:
            self._draw_raw()
            self._show_convolved(self.sig.a.astype(np.float64))
            self.redraw()

    def auto_time(self):
        """Auto_Time: batch travel-time search over a list of files.

        Uses the gate and the current delay.  Writes <list>.cor (every trial
        shift: time, correlation, cos) and <list>.dat (best time per file and
        frequency: the shift of minimum correlation).
        """
        lst = self._ask_open("Open File Containing Multi-File Names (New Format Data)",
                             [("All Files", "*.*")])
        if not lst or (self.last_file and os.path.normcase(lst) == os.path.normcase(self.last_file)):
            return
        n1, n2 = self._gate_n()
        bp = self._batch_params()
        if bp is None:
            return
        fs, cyc = bp
        base = os.path.dirname(lst)
        d = self.delay
        st = self.step_samples()
        fields = _input_fields(open(lst, errors="replace"))
        rows = [fields[k:k + 3] for k in range(0, len(fields) - 2, 3)]
        self._begin()
        try:
            with VBWriter(lst + ".cor") as wc, VBWriter(lst + ".dat") as wd:
                for name, _, _ in rows:
                    if len(name) == 0:
                        break
                    rec = load_new_format(os.path.join(base, name + ".csv"))
                    self.rec = rec
                    for f in fs:
                        self._set_status(f"Auto_Time: {name} {f:g} MHz")
                        self.update()
                        w = math.floor(0.75 / ((f * rec.dt) * 1000000.0))
                        label = f"{name}-{vb_str(f)}-{vb_str(cyc)}"
                        sig = Signal(as_single(convolve_record(rec, f, cyc, 0.0, inclusive=True)),
                                     single=True)
                        self.sig = sig
                        wc.write(label, f)
                        scan, best = auto_time_scan(sig, n1, n2, d, w, st)
                        best_t = None
                        for s, corr, cosv in scan:
                            tus = (s * rec.dt) * 1000000.0
                            wc.write(tus, corr, cosv)
                            if s == best:
                                best_t = tus
                        wd.write(label, best_t)
        except Exception as exc:
            messagebox.showerror("Auto_Time", str(exc))
        finally:
            self._end()
        self._set_status(f"Auto_Time wrote {lst}.cor and {lst}.dat")
        if self.rec is not None and self.sig is not None:
            self._draw_raw()
            self._show_convolved(self.sig.a.astype(np.float64))
            self.redraw()


def _vb_timer():
    """VB Timer: seconds since midnight (millisecond resolution)."""
    n = datetime.datetime.now()
    return round(n.hour * 3600 + n.minute * 60 + n.second + n.microsecond / 1e6, 3)


def _vb_numval(x):
    """A delay as VB stores it: an Integer when whole, else a Double."""
    return int(round(x)) if is_integer(x) else float(x)


if __name__ == "__main__":
    PEOApp().mainloop()
