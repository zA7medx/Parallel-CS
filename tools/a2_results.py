"""Assignment 2: turns the raw files of tools/run_a2.py into summary tables (JSON + CSV) and figures (PNG).

    python tools/a2_results.py --in <folder written by run_a2.py> --out <figures folder>

Times of the shared-total experiments are given for the full run length (steps of the main runs); versions that were
run with fewer steps because they are very slow (critical / lock / atomic with grain pair) are scaled per step.
"""
import argparse
import collections
import csv
import datetime
import json
import pathlib
import statistics

plt = None   # matplotlib is imported only when figures are drawn, so run_a2.py can use summarise() without it

NAVY, TANGERINE, AQUA, MUTED = "#1B2559", "#FF6B1A", "#0FB5BA", "#6B7280"
PURPLE, PINK, GREEN = "#7B61FF", "#E0457B", "#2E8B57"
COL = {"reduction": AQUA, "atomic": TANGERINE, "critical": NAVY, "lock": PURPLE, "unsafe": PINK,
       "full_omp": GREEN}
NAME = {"seq": "Sequential baseline", "unsafe": "Unsafe", "critical": "Critical", "atomic": "Atomic",
        "lock": "Lock", "reduction": "Reduction", "full_seq": "Sequential, full loop (project)",
        "n3_seq": "Sequential, third law", "full_omp": "OpenMP, full loop (project, no race)"}


def style():
    global plt
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as _plt
    plt = _plt
    plt.rcParams.update({"font.family": "Segoe UI", "font.size": 10, "axes.edgecolor": MUTED, "axes.labelcolor": "#1E2638",
                         "xtick.color": "#1E2638", "ytick.color": "#1E2638", "axes.spines.top": False,
                         "axes.spines.right": False, "axes.grid": True, "grid.color": "#E3E7F2", "grid.linewidth": 0.8,
                         "legend.frameon": False, "figure.dpi": 200})


def med(xs):
    return statistics.median(xs)


def summarise(inp):
    """Medians, speed-ups and correctness from the raw files of run_a2.py (used for the figures and by the hub)."""
    inp = pathlib.Path(inp)
    meta = json.loads((inp / "meta.json").read_text())
    steps = meta["steps"]

    # ---------- race 1 ----------
    g = collections.defaultdict(list)
    for r in csv.DictReader(open(inp / "race1_pot.csv")):
        g[(r["variant"], r["grain"], int(r["threads"]))].append(r)
    t_seq = med(float(r["seconds_per_step"]) for r in g[("seq", "body", 1)]) * steps
    race1 = []
    for (v, gr, t), rs in g.items():
        tt = med(float(r["seconds_per_step"]) for r in rs) * steps
        race1.append({"variant": v, "grain": gr, "threads": t, "seconds": tt, "speedup": t_seq / tt,
                      "runs": len(rs), "steps_run": int(rs[0]["steps"]),
                      "correct_runs": sum(r["correct"] == "True" for r in rs),
                      "max_rel_error": max(float(r["rel_error"]) for r in rs)})
    order = ["seq", "unsafe", "critical", "atomic", "lock", "reduction"]
    race1.sort(key=lambda x: (order.index(x["variant"]), x["grain"] != "body", x["threads"]))

    # ---------- unsafe repeat test ----------
    rep = collections.defaultdict(list)
    for r in csv.DictReader(open(inp / "race1_unsafe_repeats.csv")):
        rep[(r["grain"], int(r["threads"]))].append(r)
    ref_pe = statistics.median(float(r["pe"]) for r in g[("seq", "body", 1)])
    repeats = []
    for (gr, t), rs in sorted(rep.items(), key=lambda kv: (kv[0][0] != "pair", kv[0][1])):
        pes = [float(r["pe"]) for r in rs]
        repeats.append({"grain": gr, "threads": t, "runs": len(rs), "distinct": len(set(f"{x:.10e}" for x in pes)),
                        "wrong": sum(float(r["rel_error"]) > meta["tolerance"] for r in rs),
                        "min_pe": min(pes), "max_pe": max(pes), "max_rel_error": max(float(r["rel_error"]) for r in rs),
                        "pes": pes})

    # ---------- races 2 and 3 ----------
    lab = collections.defaultdict(list)
    for r in csv.DictReader(open(inp / "race2_3_lab.csv")):
        lab[(r["race"], r["version"], int(r["threads"]))].append(r)
    labsum = {"newton3": [], "counter": []}
    base = {"newton3": med(float(r["seconds"]) for r in lab[("newton3", "full_seq", 1)]),
            "counter": med(float(r["seconds"]) for r in lab[("counter", "seq", 1)])}
    for (race, v, t), rs in lab.items():
        s = med(float(r["seconds"]) for r in rs)
        labsum[race].append({"version": v, "threads": t, "seconds": s, "speedup": base[race] / s, "runs": len(rs),
                             "correct_runs": sum(r["correct"] == "yes" for r in rs),
                             "max_rel_error": max(float(r["rel_error"]) for r in rs),
                             "results": [float(r["result"]) for r in rs], "reference": float(rs[0]["reference"])})
    o2 = ["full_seq", "n3_seq", "full_omp", "unsafe", "critical", "atomic", "reduction"]
    o3 = ["seq", "unsafe", "critical", "lock", "atomic", "reduction"]
    labsum["newton3"].sort(key=lambda x: (o2.index(x["version"]), x["threads"]))
    labsum["counter"].sort(key=lambda x: (o3.index(x["version"]), x["threads"]))

    return meta, t_seq, ref_pe, race1, repeats, labsum


def compact(inp):
    """Small JSON for the team hub (a few KB): the hub draws the same figures from it."""
    meta, t_seq, ref_pe, race1, repeats, labsum = summarise(inp)
    r = lambda x, n=5: float(f"{x:.{n}g}")
    return {"v": 1, "n": meta.get("n"), "steps": meta["steps"], "threads": meta["threads"], "t_seq": r(t_seq),
            "r1": [[x["variant"], x["grain"], x["threads"], r(x["seconds"]), x["correct_runs"], x["runs"]] for x in race1],
            "rep": [[x["grain"], x["threads"], [r(abs(p - ref_pe) / abs(ref_pe) * 100, 4) for p in x["pes"]]] for x in repeats],
            "lab": {k: [[x["version"], x["threads"], r(x["speedup"]), x["correct_runs"], x["runs"]] for x in v] for k, v in labsum.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    inp, out = pathlib.Path(a.inp), pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta, t_seq, ref_pe, race1, repeats, labsum = summarise(inp)
    steps = meta["steps"]
    style()

    figs = {}
    threads = meta["threads"]

    # Figure: speed-up of the race-1 versions (grain body + reduction)
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    ax.plot(threads, threads, ls="--", color=MUTED, lw=1, label="Ideal (S = p)")
    for v in ["reduction", "atomic", "critical", "lock", "unsafe"]:
        pts = sorted((x["threads"], x["speedup"]) for x in race1 if x["variant"] == v and x["grain"] == "body")
        if pts:
            ax.plot(*zip(*pts), marker="o", color=COL[v], lw=2, label=NAME[v] + (" (wrong result)" if v == "unsafe" else ""))
    ax.set_xlabel("Threads (cores)"); ax.set_ylabel("Speed-up  T_seq / T_p"); ax.set_xticks(threads)
    ax.legend(fontsize=8.5, loc="upper left")
    fig.tight_layout(); figs["speedup_body"] = str(out / "A2-Fig-Speedup-Body.png"); fig.savefig(figs["speedup_body"]); plt.close(fig)

    # Figure: time per version at every thread count, grain pair vs body (log scale)
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    for v in ["critical", "atomic", "lock"]:
        for gr, ls in (("body", "-"), ("pair", ":")):
            pts = sorted((x["threads"], x["seconds"]) for x in race1 if x["variant"] == v and x["grain"] == gr)
            if pts:
                ax.plot(*zip(*pts), marker="o", ls=ls, color=COL[v], lw=2, label=f"{NAME[v]}, grain {gr}")
    ax.axhline(t_seq, color=MUTED, lw=1, ls="--", label="Sequential")
    ax.set_yscale("log"); ax.set_xlabel("Threads (cores)"); ax.set_ylabel(f"Time for {steps} steps (s, log scale)")
    ax.set_xticks(threads); ax.legend(fontsize=8, ncol=2)
    fig.tight_layout(); figs["grain"] = str(out / "A2-Fig-Grain-Cost.png"); fig.savefig(figs["grain"]); plt.close(fig)

    # Figure: unsafe repeats (relative error per run)
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    for i, rr in enumerate(repeats):
        errs = [abs(p - ref_pe) / abs(ref_pe) * 100 for p in rr["pes"]]
        ax.scatter([i] * len(errs), errs, color=PINK if rr["grain"] == "pair" else TANGERINE, s=22, alpha=0.75, zorder=3)
    ax.set_xticks(range(len(repeats)))
    ax.set_xticklabels([f"{r['grain']}\n{r['threads']} thr" for r in repeats], fontsize=8.5)
    ax.set_ylabel("Error of the energy total (%)"); ax.set_title("Unsafe version: 10 runs per setting, same input", fontsize=10)
    fig.tight_layout(); figs["unsafe"] = str(out / "A2-Fig-Unsafe-Repeats.png"); fig.savefig(figs["unsafe"]); plt.close(fig)

    # Figure: races 2 and 3 speed-ups
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 3.4), sharey=False)
    for ax, race, vs, title in ((axs[0], "newton3", ["full_omp", "reduction", "atomic", "critical"], "Race 2: accelerations (third law)"),
                                (axs[1], "counter", ["reduction", "atomic", "critical", "lock"], "Race 3: close-pair counter")):
        ax.plot(threads, threads, ls="--", color=MUTED, lw=1, label="Ideal")
        for v in vs:
            pts = sorted((x["threads"], x["speedup"]) for x in labsum[race] if x["version"] == v)
            ax.plot(*zip(*pts), marker="o", color=COL[v], lw=2, label=NAME[v].replace(" (project, no race)", ""))
        ax.set_yscale("log"); ax.set_xticks(threads); ax.set_title(title, fontsize=9.5); ax.set_xlabel("Threads")
        ax.legend(fontsize=7.5, loc="best")
    axs[0].set_ylabel("Speed-up vs sequential (log)")
    fig.tight_layout(); figs["lab"] = str(out / "A2-Fig-Races-2-3.png"); fig.savefig(figs["lab"]); plt.close(fig)

    summary = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "meta": meta, "t_seq": t_seq, "ref_pe": ref_pe,
               "race1": race1, "repeats": repeats, "lab": labsum, "figures": figs}
    (out / "A2-results.json").write_text(json.dumps(summary, indent=2))
    with open(out / "A2-Results-Table.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Version", "Grain", "Cores", "Correct runs", "Time (s)", "Speed-up"])
        for x in race1:
            w.writerow([NAME[x["variant"]], x["grain"], x["threads"], f"{x['correct_runs']}/{x['runs']}", f"{x['seconds']:.4f}", f"{x['speedup']:.2f}"])
    print("wrote", out / "A2-results.json")


if __name__ == "__main__":
    main()
