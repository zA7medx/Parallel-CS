"""Assignment 2: runs every experiment and writes the raw CSV files and a summary JSON.

    python tools/run_a2.py --out results-a2/<YourName>          (after build.ps1 / build.sh)
    python tools/run_a2.py --out results-a2/<YourName> --quick  (about 1 minute, for a test)

Experiments (handout: sequential vs parallel, race demo, sync techniques, 1/2/4/8 cores):
  1. nbody-omp, shared total 'pot' (race 1): seq baseline, then unsafe / critical / atomic / lock with grain
     body and pair, and reduction, on 1, 2, 4, 8 threads. Every run is checked against the sequential run.
  2. race-lab: race 2 (Newton's third law, accelerations) and race 3 (close-encounter counter).
  3. A repeat test of the unsafe version: 10 runs, to show that the wrong total changes from run to run.
"""
import argparse
import csv
import io
import json
import os
import pathlib
import platform
import statistics
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent.parent
EXE = ".exe" if os.name == "nt" else ""
BUILD = HERE / "build"   # replaced by --bin
TOL = 1e-9   # chosen before measuring: reduction and atomic only reorder additions (error ~1e-14)


def run(args):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    return r.stdout


def nbody(variant, grain, threads, n, steps, repeats, seq=False):
    exe = BUILD / ("nbody-seq" + EXE if seq else "nbody-omp" + EXE)
    args = [exe, "--n", n, "--steps", steps, "--repeats", repeats, "--csv"]
    if not seq:
        args += ["--variant", variant, "--grain", grain, "--threads", threads]
    rows = list(csv.reader(io.StringIO(run(args))))
    return [{"variant": "seq" if seq else variant, "grain": grain, "threads": int(threads), "n": n, "steps": steps,
             "repeat": int(r[7]), "seconds": float(r[8]), "pe": float(r[9])} for r in rows if len(r) >= 11]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--threads", default="1,2,4,8")
    ap.add_argument("--bin", help="folder with nbody-seq, nbody-omp and race-lab (default: build/)")
    a = ap.parse_args()
    global BUILD
    if a.bin:
        BUILD = pathlib.Path(a.bin).resolve()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    threads = [int(t) for t in a.threads.split(",") if int(t) <= (os.cpu_count() or 1)]
    n, steps, reps = (1000, 5, 3) if a.quick else (2000, 20, 5)
    slow_steps, slow_reps = (2, 2) if a.quick else (4, 3)   # critical / lock with grain pair: N*N waits per step

    info = run([BUILD / ("nbody-omp" + EXE), "--info"])
    meta = {"machine": platform.node(), "platform": platform.platform(), "processor": platform.processor(),
            "logical_cpus": os.cpu_count(), "python": sys.version.split()[0], "build_info": info.strip(),
            "n": n, "steps": steps, "repeats": reps, "slow_steps": slow_steps, "slow_repeats": slow_reps,
            "threads": threads, "tolerance": TOL}
    try:   # exact CPU details on Windows, macOS and Linux (tools/cpuinfo.py)
        sys.path.insert(0, str(HERE / "tools"))
        import cpuinfo
        sysname = platform.system()
        d = cpuinfo.windows() if sysname == "Windows" else cpuinfo.mac() if sysname == "Darwin" else cpuinfo.linux()
        meta.update(cpu_name=str(d.get("cpu") or "").strip(), physical_cores=int(d.get("physical_cores") or 0),
                    logical_cpus=int(d.get("logical") or os.cpu_count() or 0), max_mhz=d.get("max_mhz") or "",
                    l2=d.get("l2") or "", l3=d.get("l3") or "", ram_gb=d.get("ram_gb") or "", arch=platform.machine(),
                    os_name=f"{platform.system()} {platform.release()}")
    except Exception as e:
        print("note: could not read the CPU details:", e)

    # ---- 1. race 1, the potential-energy total ----
    rows = []
    print("sequential baseline", flush=True)
    rows += nbody("seq", "body", 1, n, steps, reps, seq=True)
    ref_pe = statistics.median(r["pe"] for r in rows)
    configs = [("unsafe", "pair"), ("unsafe", "body"), ("critical", "body"), ("atomic", "body"), ("lock", "body"),
               ("atomic", "pair"), ("critical", "pair"), ("lock", "pair"), ("reduction", "body")]
    for v, g in configs:
        slow = g == "pair" and v in ("critical", "lock", "atomic")
        for t in threads:
            st, rp = (slow_steps, slow_reps) if slow else (steps, reps)
            print(f"{v:9s} {g:4s} threads {t}  ({st} steps x {rp})", flush=True)
            got = nbody(v, g, t, n, st, rp)
            rows += got
    # the slow versions ran fewer steps: compare them per step
    for r in rows:
        r["seconds_per_step"] = r["seconds"] / r["steps"]
    # PE of the last step is the same for every correct version with the same step count; references per step count
    refs = {}
    for st in {r["steps"] for r in rows}:
        refs[st] = ref_pe if st == steps else statistics.median(x["pe"] for x in nbody("seq", "body", 1, n, st, 1, seq=True))
    for r in rows:
        r["rel_error"] = abs(r["pe"] - refs[r["steps"]]) / abs(refs[r["steps"]])
        r["correct"] = r["rel_error"] <= TOL
    with open(out / "race1_pot.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)

    # ---- 3. repeat test of the unsafe version ----
    rep_rows = []
    for g in ("pair", "body"):
        for t in [x for x in threads if x > 1]:
            print(f"repeat test unsafe {g} threads {t}", flush=True)
            for r in nbody("unsafe", g, t, n, steps, 10):
                r["rel_error"] = abs(r["pe"] - ref_pe) / abs(ref_pe)
                rep_rows.append(r)
    with open(out / "race1_unsafe_repeats.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rep_rows[0].keys()))
        w.writeheader(); w.writerows(rep_rows)

    # ---- 2. race-lab ----
    print("race-lab (races 2 and 3)", flush=True)
    lab = run([BUILD / ("race-lab" + EXE), "--n", n, "--reps", reps, "--threads", ",".join(map(str, threads)), "--csv"])
    (out / "race2_3_lab.csv").write_text(lab)

    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    data = ""
    try:   # compact results for the hub figures (same calculations as tools/a2_results.py)
        sys.path.insert(0, str(HERE / "tools"))
        import a2_results
        data = json.dumps(a2_results.compact(out), separators=(",", ":"))
        (out / "hub-data.json").write_text(data, encoding="utf-8")
    except Exception as e:
        print("note: could not summarise the results for the hub:", e)
    summary = summary_text(meta, out.name, data)
    (out / "summary.txt").write_text(summary, encoding="utf-8")
    print("done:", out)
    print()
    print(summary)
    if copy_to_clipboard(summary):
        print("(copied: paste it with Ctrl+V / Cmd+V into the hub, Run kit > A2 kit result)")



def summary_text(meta, member, data=""):
    """The block the hub form reads: one 'Key: value' per line (keep the keys stable)."""
    cores = meta.get("physical_cores") or "?"
    return "\n".join([
        "===== A2 kit summary (copy from here) =====",
        f"Member: {member}",
        f"CPU: {meta.get('cpu_name') or meta.get('processor') or 'unknown'}",
        f"Cores / threads: {cores} / {meta.get('logical_cpus') or '?'}",
        f"Architecture: {meta.get('arch', '')}",
        f"Max clock MHz: {meta.get('max_mhz', '')}",
        f"Cache: L2 {meta.get('l2', '') or '?'}, L3 {meta.get('l3', '') or '?'}",
        f"RAM GB: {meta.get('ram_gb', '')}",
        f"OS: {meta.get('os_name') or meta.get('platform', '')}",
        f"Threads tested: {', '.join(map(str, meta.get('threads', [])))}",
        f"Data: {data}",
        "===== end =====",
    ]) + "\n"


def copy_to_clipboard(text):
    cmds = [["clip"]] if os.name == "nt" else [["pbcopy"]] if sys.platform == "darwin" else [["wl-copy"], ["xclip", "-selection", "clipboard"]]
    for c in cmds:
        try:
            enc = "utf-16-le" if os.name == "nt" else "utf-8"
            subprocess.run(c, input=text.encode(enc), check=True, timeout=10)
            return True
        except Exception:
            continue
    return False

if __name__ == "__main__":
    main()
