# Fig. 4(c) — C44 extrapolation to the shear instability: build spec

Goal: a PRB single-column panel showing measured C44 (0–12.5 GPa) plus the 4th-order
finite-strain and Taylor extrapolations of C44 to ~85 GPa, with the Antonangeli IXS
points and the BCC→RH transition band. Both fits project C44 → 0 near 75–77 GPa.

All numbers below come from the `No Vp 100 4O` sheet of `V_Cij_current_Oct.xlsx`
(verified against the fit). Brian has the measured C44(P) already; use his if it differs.

---
## 1. Fit parameters

**EOS (3rd-order Birch–Murnaghan), used for the f↔P mapping:**
- K_T0 = 158.5714 GPa
- K'_T0 = 4.126385

**4th-order finite-strain C44 (sheet cells BD45 / BD50 / BD51):**
- C44_0 = 46.731133 GPa
- a     = -646.861433
- b     = -4412.856720

**Taylor quadratic (physics-standard parametrization), fit to measured C44(P):**
- C44_0 = 47.004 GPa
- C44'  = 0.2438  (GPa/GPa)
- C44'' = -0.02304  (GPa^-1)

---
## 2. Formulas

Eulerian strain convention used here (negative under compression):
    f such that  P(f) = -3*K_T0*(1-2f)^2.5 * (1 + 1.5*(4-K'_T0)*f) * f

4th-order FS curve (returns C44 in GPa, given f and the P from the line above):
    C44_4O(f) = (1-2f)^3.5 * (C44_0 - a*f + 0.5*b*f^2) + P(f)

Taylor curve (function of pressure directly):
    C44_Taylor(P) = C44_0 + C44'*P + 0.5*C44''*P^2

To draw the 4th-order curve vs pressure: sweep f from 0 to about -0.14,
compute P(f) and C44_4O(f), keep points with P <= 85 GPa, plot C44 vs P.

**Computed zero-crossings:** 4th-order FS = 77.0 GPa, Taylor = 75.3 GPa.
**C44 at 60 GPa (4th-order):** ~20 GPa (~40% of ambient).

---
## 3. Data to plot

Measured C44 (this work), P (GPa) : C44 (GPa) — (replace with Brian's canonical array if preferred):
0.00:47.306, 1.64:47.348, 2.50:47.431, 3.44:47.633, 4.43:47.725, 5.12:47.787,
5.77:48.035, 6.59:48.108, 7.27:48.091, 7.83:48.293, 8.52:48.313, 9.13:48.287,
9.56:48.438, 10.12:48.601, 10.63:48.412, 10.93:48.283, 11.15:48.224, 11.54:48.332,
12.05:48.258, 12.31:48.050, 12.48:48.102

Antonangeli et al. [16] IXS C44, P (GPa) : C44 (GPa):
0:41.3, 11:39.4, 26:41.8, 34:37.1, 39:45.6, 45:53.3

---
## 4. Plot spec (match the other panels)

- Size 3.375 x 2.7 in (PRB single column), savefig dpi=600, bbox_inches='tight', pad_inches=0.02; also export PDF (vector).
- Fonts (points): axes labels 9, ticks 8, legend 7, panel label 10 bold.
- x: Pressure (GPa), 0–85, major 20 / minor 10. y: C44 (GPa), -8 to 55, major 10 / minor 5.
- Ticks: direction='in', top=True, right=True.
- Curves: 4th-order FS solid orange (#e8820c, lw 1.6); Taylor dashed dark red (#b1121f, lw 1.3, dashes (5,3)).
- Measured: blue circles (#1f6fb4), ms ~3, white edge.
- Antonangeli: pink/magenta triangles (#c75d9b), ms ~4.5, white edge.
- Transition band: axvspan(30, 60) light grey (#e6e6e6), zorder 0.
- Zero line: axhline(0) grey dashed.
- Zero-crossing markers: small down-triangles at (75.3, 0) and (77.0, 0), dark grey.
- Annotate "C44 → 0, ~75–77 GPa" near the crossings.
- Legend lower-left, frameon=False. Panel label "(c)" top-right.

Note: Antonangeli's ambient C44 (41.3) is ~6 GPa below ours and below most literature
(42–47), so their whole set sits low; their 34 GPa dip then recovery (39, 45 GPa) is the
transition intervening — the point of showing them. Caption should say so.

---
## 5. Reference script (adapt to Brian's plotting style)

```python
import numpy as np, matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator

KT0, Kp = 158.5714, 4.126385
C0_4, a4, b4 = 46.731133, -646.861433, -4412.856720
cT0, cTp, cTpp = 47.004, 0.2438, -0.02304

Pf   = lambda f: -3*KT0*((1-2*f)**2.5)*(1+1.5*(4-Kp)*f)*f
c4O  = lambda f, P: (1-2*f)**3.5*(C0_4 - a4*f + 0.5*b4*f**2) + P
f  = np.linspace(0, -0.14, 600000); P4 = Pf(f); C4 = c4O(f, P4)
m  = P4 <= 85; P4, C4 = P4[m], C4[m]
Pt = np.linspace(0, 85, 500); Ct = cT0 + cTp*Pt + 0.5*cTpp*Pt**2

Pm = np.array([0,1.64,2.5,3.44,4.43,5.12,5.77,6.59,7.27,7.83,8.52,9.13,9.56,
               10.12,10.63,10.93,11.15,11.54,12.05,12.31,12.48])
Cm = np.array([47.306,47.348,47.431,47.633,47.725,47.787,48.035,48.108,48.091,
               48.293,48.313,48.287,48.438,48.601,48.412,48.283,48.224,48.332,
               48.258,48.05,48.102])
Pa = np.array([0,11,26,34,39,45]); Ca = np.array([41.3,39.4,41.8,37.1,45.6,53.3])

plt.rcParams.update({"font.size":8,"axes.labelsize":9,"xtick.labelsize":8,
    "ytick.labelsize":8,"legend.fontsize":7,"axes.linewidth":0.8})
fig, ax = plt.subplots(figsize=(3.375, 2.7))
ax.axvspan(30, 60, color="0.9", zorder=0, lw=0)
ax.axhline(0, color="0.5", lw=0.8, ls=(0,(4,3)))
ax.plot(P4, C4, color="#e8820c", lw=1.6, label="4th-order FS")
ax.plot(Pt, Ct, color="#b1121f", lw=1.3, ls="--", dashes=(5,3), label=r"Taylor ($C_{44}''$)")
ax.plot(Pm, Cm, "o", ms=3, color="#1f6fb4", mec="white", mew=0.3, label="This work")
ax.plot(Pa, Ca, "^", ms=4.5, color="#c75d9b", mec="white", mew=0.3, label="Antonangeli [16]")
ax.plot([75.3,77.0],[0,0],"v",ms=4,color="0.25",clip_on=False)
ax.annotate(r"$C_{44}\to0$"+"\n~75–77 GPa", xy=(76,0), xytext=(73,14), fontsize=7, ha="center")
ax.set_xlim(0,85); ax.set_ylim(-8,55)
ax.set_xlabel("Pressure (GPa)"); ax.set_ylabel(r"$C_{44}$ (GPa)")
ax.xaxis.set_major_locator(MultipleLocator(20)); ax.xaxis.set_minor_locator(MultipleLocator(10))
ax.yaxis.set_major_locator(MultipleLocator(10)); ax.yaxis.set_minor_locator(MultipleLocator(5))
ax.tick_params(which="both", direction="in", top=True, right=True)
ax.legend(loc="lower left", frameon=False, handlelength=1.8)
ax.text(0.97, 0.95, "(c)", transform=ax.transAxes, fontweight="bold", fontsize=10, va="top", ha="right")
fig.tight_layout(pad=0.3)
fig.savefig("C44_extrapolation.pdf", bbox_inches="tight", pad_inches=0.02)
fig.savefig("C44_extrapolation.png", dpi=600, bbox_inches="tight", pad_inches=0.02)
```
