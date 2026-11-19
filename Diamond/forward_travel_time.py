"""
forward_travel_time.py
----------------------
Forward model: predicted two-way ultrasonic travel times in a cubic single
crystal under hydrostatic pressure, from the ambient Cij and their pressure
derivatives and the specimen's starting length.

Chain (the same 3rd-order Eulerian finite-strain model as diamond_eos.py):
  1. K0  = (C11 + 2 C12)/3,   K0' = (C11' + 2 C12')/3      (exact for cubic)
  2. P -> f by inverting 3rd-order Birch-Murnaghan          (f <= 0 compressed)
  3. Cij(f) = (1-2f)^3.5 (c0 - ca f) + n P,  ca = 3 K0 (c' - n) - 7 c0,
     n = 3 for C11 and 1 for C12, C44                      (diamond_eos.cij_of_f)
  4. rho = rho0 (1-2f)^1.5,   L = L0 (rho0/rho)^(1/3)       (cubic: isotropic shrink)
  5. Christoffel equation along the propagation direction -> rho v^2 per mode
  6. t = 2 L / v                                            (mm / (km/s) = us)

Defaults are McSkimin & Andreatch (1972) diamond, a [100] specimen at the two
lengths in Diamond_use_cleaned.xlsx (1.005 mm acoustic, 1.012 mm initial),
0-14 GPa in 0.5 GPa steps. McSkimin's constants are adiabatic; using K_S in the
EoS instead of K_T changes nothing visible for diamond at 300 K
(K_S/K_T = 1 + alpha*gamma*T = 1.0004).

Any cubic material works (vanadium, MgO, ...). For lower symmetry the
Christoffel matrix below would need the full tensor.

Examples
  py Diamond/forward_travel_time.py
  py Diamond/forward_travel_time.py --specimen 100:1.005 --specimen 110:1.235
  py Diamond/forward_travel_time.py --cij 230 120 46 --dcij 4.7 3.4 0.6 \
        --rho0 6.10 --specimen 100:2.0 --pmax 20 --name vanadium
  py Diamond/forward_travel_time.py --P 0 3.86 5.70 7.17   (your own pressures)
The table prints to the screen and is also written to an .xlsx (see --xlsx).
"""
from __future__ import annotations
import argparse
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import diamond_eos as de  # noqa: E402

MCSKIMIN = dict(name="McSkimin & Andreatch 1972",
                cij=(1079.0, 124.0, 578.0), dcij=(5.98, 3.06, 2.98), rho0=3.512)


# --------------------------------------------------------------------------- #
# Physics
# --------------------------------------------------------------------------- #
def pressure_to_f(P, k0, k0p):
    """Invert 3rd-order BM (project sign: f <= 0 under compression) by Newton."""
    P = np.atleast_1d(np.asarray(P, float))
    f = -P / (3.0 * k0)
    h = 1e-7
    for _ in range(60):
        g = de.bm3_pressure(f, k0, k0p) - P
        dg = (de.bm3_pressure(f + h, k0, k0p) - de.bm3_pressure(f - h, k0, k0p)) / (2 * h)
        step = g / dg
        f = f - step
        if np.max(np.abs(step)) < 1e-15:
            break
    return f


def christoffel(C11, C12, C44, n):
    """Eigen-solve Gamma_ik = C_ijkl n_j n_l for a cubic crystal.
    Returns (rho v^2 descending, polarisation vectors as columns)."""
    n = np.asarray(n, float)
    n = n / np.linalg.norm(n)
    C11, C12, C44 = map(np.atleast_1d, (C11, C12, C44))
    G = np.empty(C11.shape + (3, 3))
    for i in range(3):
        for k in range(3):
            G[..., i, k] = (C11 * n[i] ** 2 + C44 * (1 - n[i] ** 2) if i == k
                            else (C12 + C44) * n[i] * n[k])
    w, vec = np.linalg.eigh(G)
    return w[..., ::-1], vec[..., :, ::-1]


def forward(P, cij, dcij, rho0, L0, direction):
    """Everything for one specimen on a pressure grid (GPa, mm, km/s, us)."""
    c11, c12, c44 = cij
    d11, d12, d44 = dcij
    k0, k0p = (c11 + 2 * c12) / 3.0, (d11 + 2 * d12) / 3.0
    P = np.atleast_1d(np.asarray(P, float))
    f = pressure_to_f(P, k0, k0p)
    C11 = de.cij_of_f(f, c11, d11, 3, k0, k0p)
    C12 = de.cij_of_f(f, c12, d12, 1, k0, k0p)
    C44 = de.cij_of_f(f, c44, d44, 1, k0, k0p)
    rho = de.density_from_f(f, rho0)
    L = L0 * (rho0 / rho) ** (1.0 / 3.0)
    w, vec = christoffel(C11, C12, C44, direction)

    # mode names: P = largest rho v^2; shear modes merged when degenerate
    pol = vec[0]                                   # polarisations at the first P
    w0 = w[0]
    if abs(w0[1] - w0[2]) <= 1e-9 * w0[1]:
        modes = [("P", 0), ("S", 1)]
    else:
        modes = [("P", 0), ("S fast", 1), ("S slow", 2)]
    out = dict(P=P, f=f, VV0=rho0 / rho, rho=rho, L=L, C11=C11, C12=C12, C44=C44,
               K=(C11 + 2 * C12) / 3.0, k0=k0, k0p=k0p, modes=[], v={}, t={}, pol={})
    for name, j in modes:
        v = np.sqrt(w[:, j] / rho)
        out["modes"].append(name)
        out["v"][name] = v
        out["t"][name] = 2.0 * L / v
        out["pol"][name] = _pretty_vec(pol[:, j])
    return out


def _pretty_vec(u):
    u = np.asarray(u, float)
    u = u / np.max(np.abs(u))
    nz = u[np.abs(u) > 1e-6]
    if nz.size and nz[0] < 0:
        u = -u
    u[np.abs(u) < 1e-6] = 0.0
    return "[" + " ".join(f"{x:g}" for x in np.round(u, 3)) + "]"


# --------------------------------------------------------------------------- #
# Measured data (optional overlay) -- the [100] 1.005 mm and [110] 1.235 mm runs
# --------------------------------------------------------------------------- #
def measured_for(direction, L0):
    """Return {mode: (P, t_us)} from Diamond_use_cleaned.xlsx when this specimen
    is one of the measured ones, else {}."""
    d = tuple(int(x) for x in direction)
    try:
        import openpyxl
        wb = openpyxl.load_workbook(de.WORKBOOK, data_only=True)
    except Exception:
        return {}
    inp = wb["Inputs"]
    if d == (1, 0, 0) and abs(L0 - float(inp["B5"].value)) < 1e-9:
        ws = wb["C12 analysis"]
        rows = range(2, 11)
        P = np.array([ws[f"A{r}"].value for r in rows], float)
        return {"P": (P, np.array([ws[f"B{r}"].value for r in rows], float)),
                "S": (P, np.array([ws[f"C{r}"].value for r in rows], float))}
    if d == (1, 1, 0) and abs(L0 - float(inp["B6"].value)) < 1e-9:
        rows = range(20, 30)
        return {"P": (np.array([inp[f"A{r}"].value for r in rows], float),
                      np.array([inp[f"B{r}"].value for r in rows], float))}
    return {}


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def parse_specimen(s):
    """'100:1.005' or '1,1,0:1.235' -> ((1,1,0), 1.235)."""
    d, L = s.split(":")
    vec = [float(x) for x in d.split(",")] if "," in d else [float(c) for c in d]
    if len(vec) != 3 or not any(vec):
        raise argparse.ArgumentTypeError(f"bad direction in {s!r}")
    return tuple(vec), float(L)


def dir_label(direction):
    return "[" + "".join(f"{int(x)}" if float(x).is_integer() else f"{x:g}," for x in direction) + "]"


def print_table(r, label):
    print(f"\n{label}   K0 = {r['k0']:.1f} GPa, K0' = {r['k0p']:.3f}")
    print("  polarisation: " + ", ".join(f"{m} {r['pol'][m]}" for m in r["modes"]))
    hdr = f"{'P GPa':>7} {'V/V0':>7} {'L mm':>8} {'C11':>7} {'C12':>7} {'C44':>7}"
    for m in r["modes"]:
        hdr += f" {('v ' + m):>9} {('t ' + m + ' us'):>13}"
    print(hdr)
    for i in range(r["P"].size):
        row = (f"{r['P'][i]:7.2f} {r['VV0'][i]:7.4f} {r['L'][i]:8.5f} {r['C11'][i]:7.1f} "
               f"{r['C12'][i]:7.1f} {r['C44'][i]:7.1f}")
        for m in r["modes"]:
            row += f" {r['v'][m][i]:9.4f} {r['t'][m][i]:13.6f}"
        print(row)


def print_compare(r, meas, args):
    """Measured minus forward at the measured pressures (ns)."""
    print("  measured (workbook) minus forward, ns:")
    for m, (Pm, tm) in meas.items():
        name = m if m in r["t"] else ("S fast" if m == "S" and "S fast" in r["t"] else None)
        if name is None:
            continue
        rf = forward(Pm, args.cij, args.dcij, args.rho0, r["L"][0], r["dir"])
        diff = (tm - rf["t"][name]) * 1000
        print(f"    t {m:2s}: " + "  ".join(f"{p:5.2f}:{d:+6.2f}" for p, d in zip(Pm, diff)))


def write_xlsx(path, results, args):
    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Inputs"
    b = Font(bold=True)
    rows = [("Forward travel-time model", None),
            ("Source", args.name),
            ("C11, C12, C44 (GPa)", ", ".join(f"{x:g}" for x in args.cij)),
            ("dC11/dP, dC12/dP, dC44/dP", ", ".join(f"{x:g}" for x in args.dcij)),
            ("rho0 (g/cm3)", args.rho0),
            ("K0 (GPa) = (C11+2C12)/3", results[0][1]["k0"]),
            ("K0' = (C11'+2C12')/3", results[0][1]["k0p"]),
            (None, None),
            ("Model", "3rd-order Eulerian finite strain (diamond_eos.cij_of_f)"),
            ("", "P -> f by inverting 3rd-order Birch-Murnaghan, f<=0 compressed"),
            ("", "Cij = (1-2f)^3.5 (c0 - ca f) + nP,  ca = 3K0(c'-n) - 7c0,  n=3 C11, 1 C12/C44"),
            ("", "rho = rho0 (1-2f)^1.5,  L = L0 (V/V0)^(1/3)"),
            ("", "rho v^2 from the Christoffel equation along the specimen axis"),
            ("", "t = 2 L / v   (two-way, us)")]
    for i, (a, v) in enumerate(rows, 1):
        ws.cell(i, 1, a).font = b
        ws.cell(i, 2, v)
    ws.column_dimensions["A"].width = 30
    for label, r in results:
        sh = wb.create_sheet(label.replace("[", "").replace("]", "").replace(" ", "_")[:31])
        cols = ["P (GPa)", "f", "V/V0", "rho (g/cm3)", "L (mm)",
                "C11 (GPa)", "C12 (GPa)", "C44 (GPa)", "K (GPa)"]
        data = [r["P"], r["f"], r["VV0"], r["rho"], r["L"], r["C11"], r["C12"], r["C44"], r["K"]]
        for m in r["modes"]:
            cols += [f"v {m} (km/s)", f"t {m} 2-way (us)"]
            data += [r["v"][m], r["t"][m]]
        sh.cell(1, 1, label).font = b
        sh.cell(2, 1, "polarisation: " + ", ".join(f"{m} {r['pol'][m]}" for m in r["modes"]))
        for j, c in enumerate(cols, 1):
            sh.cell(4, j, c).font = b
            sh.column_dimensions[openpyxl.utils.get_column_letter(j)].width = max(11, len(c) + 2)
        for i in range(r["P"].size):
            for j, col in enumerate(data, 1):
                sh.cell(5 + i, j, float(col[i]))
        sh.freeze_panes = "B5"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    wb.save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cij", nargs=3, type=float, metavar=("C11", "C12", "C44"),
                    default=MCSKIMIN["cij"], help="ambient Cij, GPa (default McSkimin diamond)")
    ap.add_argument("--dcij", nargs=3, type=float, metavar=("C11'", "C12'", "C44'"),
                    default=MCSKIMIN["dcij"], help="dCij/dP (default McSkimin diamond)")
    ap.add_argument("--rho0", type=float, default=MCSKIMIN["rho0"], help="g/cm3 (default 3.512)")
    ap.add_argument("--name", default=None, help="label for the source of the constants")
    ap.add_argument("--specimen", action="append", type=parse_specimen, metavar="DIR:L0",
                    help="propagation direction and starting length in mm, e.g. 100:1.005 "
                         "or 1,1,0:1.235; repeat for several (default 100:1.005 and 100:1.012)")
    ap.add_argument("--pmax", type=float, default=14.0)
    ap.add_argument("--pstep", type=float, default=0.5)
    ap.add_argument("--P", nargs="+", type=float, help="explicit pressures (GPa) instead of the grid")
    ap.add_argument("--xlsx", default=None,
                    help="output workbook (default Diamond/figures/forward_travel_times_<name>.xlsx)")
    ap.add_argument("--no-compare", action="store_true",
                    help="skip the measured-minus-forward check against Diamond_use_cleaned.xlsx")
    args = ap.parse_args(argv)
    default_constants = (tuple(args.cij) == MCSKIMIN["cij"] and tuple(args.dcij) == MCSKIMIN["dcij"])
    if args.name is None:
        args.name = MCSKIMIN["name"] if default_constants else "user constants"
    specimens = args.specimen or [((1, 0, 0), 1.005), ((1, 0, 0), 1.012)]
    P = np.array(args.P) if args.P else np.arange(0.0, args.pmax + 1e-9, args.pstep)

    print(f"{args.name}: C11, C12, C44 = {args.cij} GPa;  dC/dP = {args.dcij};  rho0 = {args.rho0}")
    results = []
    for direction, L0 in specimens:
        r = forward(P, args.cij, args.dcij, args.rho0, L0, direction)
        r["dir"] = direction
        label = f"{dir_label(direction)} L0 {L0:g} mm"
        print_table(r, label)
        if not args.no_compare and default_constants:
            meas = measured_for(direction, L0)
            if meas:
                print_compare(r, meas, args)
        results.append((label, r))

    tag = "".join(ch if ch.isalnum() else "_" for ch in args.name.split()[0].lower())
    path = args.xlsx or os.path.join(HERE, "figures", f"forward_travel_times_{tag}.xlsx")
    write_xlsx(path, results, args)
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
