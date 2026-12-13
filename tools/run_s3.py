"""Stage 3: the final benchmark kit. Runs every experiment of the final paper on one machine and writes the raw CSV files,
a summary for the hub and a short table on screen.

    python tools/run_s3.py --out results-s3/<YourName>                  (after build.ps1 / build.sh)
    python tools/run_s3.py --out results-s3/<YourName> --quick          (about 1 minute, for a test)
    python tools/run_s3.py --out results-s3/Azure-D4ps --price-per-hour 0.154 --label "Azure D4ps_v5"   (cloud VM: cost per run)

Experiments (Stage 3 handout: sequential vs parallel, input sizes, cores, correctness, cost, two CPU architectures):
  1. Strong scaling: sequential build and the reduction version on 1, 2, 4, 8 threads, N = 1000, 2000, 4000, 8000.
  2. Weak scaling: the reduction version with the work per thread kept constant, N = 1000 x sqrt(threads).
  3. Synchronisation (Assignment 2 on this machine): critical, atomic, lock, reduction, updating the shared total
     once per body (N = 2000) and once per pair (N = 1000), plus the unprotected version to show the race.
  4. False sharing: per-thread sums side by side ('slots') against the same sums on separate cache lines ('padded').
  5. Loop schedules: static, static,1, dynamic,16, guided on the full loop and on the triangular (Newton) loop.
Every parallel result is compared with the sequential result of the same N and steps (relative tolerance 1e-9,
chosen before measuring in Assignment 2); the unprotected version is expected to fail.
"""
import argparse
import csv
import io
import json
import math
import os
import pathlib
import platform
import statistics
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent.parent
EXE = ".exe" if os.name == "nt" else ""
BUILD = HERE / "build"   # replaced by --bin
TOL = 1e-9
KIT = "s3-2026-12-09"    # kit version, saved in the data (the experiments are the same as in the 5 Dec kit)
NORM = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64", "arm64": "arm64", "x86_64": "x86_64"}


def binary_arch(path):
    """Architecture the program was built for, read from its header (PE, ELF or Mach-O): the code that actually ran."""
    try:
        with open(path, "rb") as f:
            b = f.read(4096)
    except OSError:
        return ""
    if b[:2] == b"MZ" and len(b) > 0x40:
        pe = int.from_bytes(b[0x3C:0x40], "little")
        return {0x8664: "x86_64", 0xAA64: "arm64", 0x14C: "x86"}.get(int.from_bytes(b[pe + 4:pe + 6], "little"), "other")
    if b[:4] == b"\x7fELF":
        return {62: "x86_64", 183: "arm64", 3: "x86", 40: "arm"}.get(int.from_bytes(b[18:20], "little" if b[5] == 1 else "big"), "other")
    if int.from_bytes(b[:4], "little") in (0xFEEDFACF, 0xFEEDFACE):
        return {0x01000007: "x86_64", 0x0100000C: "arm64"}.get(int.from_bytes(b[4:8], "little"), "other")
    return "universal" if b[:4] == b"\xca\xfe\xba\xbe" else ""


def host_arch():
    """The processor's own architecture, also when Python or the programs run under emulation (Windows on Arm, Rosetta)."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.IsWow64Process2.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)]
            pm, nm = ctypes.c_ushort(), ctypes.c_ushort()
            if k.IsWow64Process2(k.GetCurrentProcess(), ctypes.byref(pm), ctypes.byref(nm)):
                return {0x8664: "x86_64", 0xAA64: "arm64", 0x14C: "x86"}.get(nm.value, "other")
        elif sys.platform == "darwin":
            r = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True)
            return "arm64" if r.stdout.strip() == "1" else "x86_64"
    except Exception:
        pass
    m = platform.machine().lower()
    return NORM.get(m, m)


def run(args, check=False):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if check and r.returncode not in (0, 1):
        raise SystemExit(f"failed: {' '.join(map(str, args))}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def nbody(variant, threads, n, steps, repeats, grain="body", schedule="static", chunk=0):
    """One configuration, every repeat as a row. variant 'seq' uses the sequential build."""
    seq = variant == "seq"
    args = [BUILD / (("nbody-seq" if seq else "nbody-omp") + EXE), "--n", n, "--steps", steps, "--repeats", repeats, "--csv"]
    if not seq:
        args += ["--variant", variant, "--grain", grain, "--threads", threads, "--schedule", schedule, "--chunk", chunk]
    rows = [r for r in csv.reader(io.StringIO(run(args))) if len(r) >= 11]
    if not rows:
        raise SystemExit(f"no output from: {' '.join(map(str, args))}")
    return [{"variant": variant, "grain": grain if not seq else "", "schedule": schedule if not seq else "", "chunk": chunk if not seq else "",
             "threads": int(threads) if not seq else 1, "n": int(n), "steps": int(steps), "repeat": int(r[7]),
             "seconds": float(r[8]), "pe": float(r[9]), "drift": float(r[10])} for r in rows]


def med(xs):
    xs = list(xs)
    return statistics.median(xs) if xs else float("nan")


def iqr(xs):
    xs = sorted(xs)
    if len(xs) < 4:
        return (xs[-1] - xs[0]) if xs else float("nan")
    q = statistics.quantiles(xs, n=4)
    return q[2] - q[0]


def machine_meta():
    meta = {"machine": platform.node(), "platform": platform.platform(), "processor": platform.processor(),
            "logical_cpus": os.cpu_count(), "python": sys.version.split()[0], "arch": platform.machine(),
            "os_name": f"{platform.system()} {platform.release()}"}
    try:   # exact CPU details on Windows, macOS and Linux (tools/cpuinfo.py)
        sys.path.insert(0, str(HERE / "tools"))
        import cpuinfo
        sysname = platform.system()
        d = cpuinfo.windows() if sysname == "Windows" else cpuinfo.mac() if sysname == "Darwin" else cpuinfo.linux()
        meta.update(cpu_name=str(d.get("cpu") or "").strip(), physical_cores=int(d.get("physical_cores") or 0),
                    logical_cpus=int(d.get("logical") or os.cpu_count() or 0), max_mhz=d.get("max_mhz") or "",
                    l2=d.get("l2") or "", l3=d.get("l3") or "", ram_gb=d.get("ram_gb") or "")
    except Exception as e:
        print("note: could not read the CPU details:", e)
    return meta


def main():
    if sys.version_info < (3, 8):
        raise SystemExit("Python 3.8 or newer is needed (python.org). This one is " + sys.version.split()[0] + ".")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--quick", action="store_true", help="tiny sizes, about 1 minute: only to test the kit")
    ap.add_argument("--threads", default="1,2,4,8")
    ap.add_argument("--bin", help="folder with nbody-seq, nbody-omp and s3-lab (default: build/)")
    ap.add_argument("--price-per-hour", type=float, default=0.0, help="cloud VM price in USD per hour (cost per run)")
    ap.add_argument("--label", default="", help="machine label, e.g. 'Azure D4ps_v5'")
    a = ap.parse_args()
    global BUILD
    if a.bin:
        BUILD = pathlib.Path(a.bin).resolve()
    for exe in ("nbody-seq", "nbody-omp", "s3-lab"):
        if not (BUILD / (exe + EXE)).exists():
            raise SystemExit(f"{BUILD / (exe + EXE)} is missing: build first (build.ps1 or build.sh)")
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    logical = os.cpu_count() or 1
    threads = [int(t) for t in a.threads.split(",") if 0 < int(t) <= logical] or [1]
    tmax = max(threads)
    if a.quick:
        sizes, steps, reps = [500, 1000], 3, 3
        weak_base, sync_n, pair_n, pair_steps, pair_reps, fs_n, sched_n, sched_evals = 500, 500, 300, 2, 2, 500, 800, 1
    else:
        sizes, steps, reps = [1000, 2000, 4000, 8000], 10, 7
        weak_base, sync_n, pair_n, pair_steps, pair_reps, fs_n, sched_n, sched_evals = 1000, 2000, 1000, 2, 3, 2000, 4000, 3

    t_start = time.time()
    meta = machine_meta()
    meta.update(build_info=run([BUILD / ("nbody-omp" + EXE), "--info"]).strip(), label=a.label, price_per_hour=a.price_per_hour,
                threads=threads, sizes=sizes, steps=steps, repeats=reps, tolerance=TOL, quick=a.quick,
                started=time.strftime("%Y-%m-%d %H:%M:%S"), kit=KIT,
                host_arch=host_arch(), binary_arch=binary_arch(BUILD / ("nbody-omp" + EXE)))
    print(f"Stage 3 kit on {meta.get('cpu_name') or meta['processor']} ({logical} logical CPUs), threads {threads}", flush=True)
    if meta["binary_arch"] and meta["host_arch"] and meta["binary_arch"] != meta["host_arch"]:
        print(f"note: this processor is {meta['host_arch']} and the programs are {meta['binary_arch']}, so they run under emulation. "
              "Run the kit anyway: the team labels these times as emulated.", flush=True)
    nbody("seq", 1, 2000 if not a.quick else 500, 5, 1)   # warm-up: lets the CPU reach its normal clock

    rows, refs = [], {}

    def ref_pe(n, st):   # sequential potential energy for (n, steps): the reference for the correctness check
        if (n, st) not in refs:
            refs[(n, st)] = nbody("seq", 1, n, st, 1)[0]["pe"]
        return refs[(n, st)]

    def add(exp, got, expect_ok=True):
        for r in got:
            r["experiment"] = exp
            r["rel_error"] = abs(r["pe"] - ref_pe(r["n"], r["steps"])) / abs(ref_pe(r["n"], r["steps"]))
            r["correct"] = r["rel_error"] <= TOL
            r["expected_correct"] = expect_ok
        rows.extend(got)
        return got

    # 1. strong scaling
    for n in sizes:
        print(f"1/5 strong scaling  N = {n}", flush=True)
        seq = nbody("seq", 1, n, steps, reps)
        refs[(n, steps)] = seq[0]["pe"]
        add("strong", seq)
        for t in threads:
            add("strong", nbody("reduction", t, n, steps, reps))
    # 2. weak scaling: same work per thread, N grows with sqrt(threads) because the work grows with N^2
    print("2/5 weak scaling", flush=True)
    for t in threads:
        n = int(round(weak_base * math.sqrt(t)))
        add("weak", nbody("reduction", t, n, steps, reps))
    # 3. synchronisation methods
    print("3/5 synchronisation methods (the per-pair lock is slow: please wait)", flush=True)
    for v in ("critical", "atomic", "lock", "reduction"):
        for t in threads:
            add("sync_body", nbody(v, t, sync_n, steps, reps, grain="body"))
    for v in ("reduction", "atomic", "critical", "lock"):
        for t in threads:
            add("sync_pair", nbody(v, t, pair_n, pair_steps, pair_reps, grain="pair"))
            print(f"    {v:9s} per pair, {t} threads done", flush=True)
    if tmax > 1:
        for g in ("pair", "body"):
            add("race_unsafe", nbody("unsafe", tmax, pair_n, pair_steps, 5, grain=g), expect_ok=False)
    # 4. false sharing
    print("4/5 false sharing", flush=True)
    for v in ("slots", "padded"):
        for t in threads:
            add("false_sharing", nbody(v, t, fs_n, steps, reps, grain="pair"))
    # positions and energy against the sequential run, once per size (the timed runs above check the energy only)
    checks = []
    for n in sizes:
        o = run([BUILD / ("nbody-omp" + EXE), "--variant", "reduction", "--threads", tmax, "--n", n, "--steps", steps, "--check", "--tol", TOL])
        line = next((x for x in o.splitlines() if x.startswith("check")), "check: no output")
        checks.append({"n": n, "threads": tmax, "line": line, "pass": line.rstrip().endswith("PASS")})
    # 5. loop schedules
    print("5/5 loop schedules (full and triangular loop)", flush=True)
    lab = run([BUILD / ("s3-lab" + EXE), "--n", sched_n, "--evals", sched_evals, "--reps", reps, "--threads", ",".join(map(str, threads)), "--csv"])
    (out / "s3_schedules.csv").write_text(lab)
    sched_rows = list(csv.DictReader(io.StringIO(lab)))

    fields = ["experiment", "variant", "grain", "schedule", "chunk", "threads", "n", "steps", "repeat", "seconds", "pe", "drift",
              "rel_error", "correct", "expected_correct"]
    with open(out / "s3_runs.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    (out / "s3_checks.json").write_text(json.dumps(checks, indent=1))
    meta["minutes"] = round((time.time() - t_start) / 60, 1)
    (out / "meta.json").write_text(json.dumps(meta, indent=2))

    data = compact(rows, sched_rows, checks, meta)
    (out / "hub-data.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    table = screen_table(data)
    summary = summary_text(meta, out.name, data)
    (out / "summary.txt").write_text(table + "\n\n" + summary, encoding="utf-8")
    print()
    print(table)
    print()
    print(summary)
    if copy_to_clipboard(summary):
        print("(copied: paste it with Ctrl+V / Cmd+V into the hub, tab A3 + S3 now, S3 kit result)")
    bad = [r for r in rows if r["expected_correct"] and not r["correct"]] + [c for c in checks if not c["pass"]]
    bad += [r for r in sched_rows if r.get("correct") != "yes"]
    if bad:
        print(f"\nWARNING: {len(bad)} results did not match the sequential result. Send this window to the leader.")
    return 0


def compact(rows, sched_rows, checks, meta):
    """Medians per configuration (seconds for the whole run), small enough for the hub (a few kB)."""
    def pick(exp, **kw):
        return [r for r in rows if r["experiment"] == exp and all(r[k] == v for k, v in kw.items())]

    def m(rs):
        return round(med(r["seconds"] for r in rs), 6) if rs else None

    def spread(rs):   # interquartile range over the median, in percent
        t = [r["seconds"] for r in rs]
        return round(100 * iqr(t) / med(t), 1) if len(t) > 1 and med(t) > 0 else None

    threads, sizes = meta["threads"], meta["sizes"]
    d = {"v": 1, "kit": meta.get("kit", ""), "steps": meta["steps"], "reps": meta["repeats"], "threads": threads,
         "cpu": meta.get("cpu_name") or meta.get("processor"), "arch": meta.get("arch"), "harch": meta.get("host_arch", ""),
         "barch": meta.get("binary_arch", ""), "label": meta.get("label", ""), "pph": meta.get("price_per_hour", 0)}
    d["seq"] = {str(n): m(pick("strong", variant="seq", n=n)) for n in sizes}
    d["red"] = {str(n): {str(t): m(pick("strong", variant="reduction", n=n, threads=t)) for t in threads} for n in sizes}
    d["spread"] = {str(n): {str(t): spread(pick("strong", variant="reduction", n=n, threads=t)) for t in threads} for n in sizes}
    d["weak"] = {str(r["threads"]): [r["n"], None] for r in pick("weak")}
    for t in d["weak"]:
        d["weak"][t][1] = m(pick("weak", threads=int(t)))
    sb, sp = pick("sync_body"), pick("sync_pair")
    d["sync"] = {"n_body": sb[0]["n"] if sb else None, "n_pair": sp[0]["n"] if sp else None, "steps_pair": sp[0]["steps"] if sp else None,
                 "body": {v: {str(t): m(pick("sync_body", variant=v, threads=t)) for t in threads} for v in ("critical", "atomic", "lock", "reduction")},
                 "pair": {v: {str(t): m(pick("sync_pair", variant=v, threads=t)) for t in threads} for v in ("reduction", "atomic", "critical", "lock")}}
    un = pick("race_unsafe")
    d["race"] = {g: {"wrong": sum(1 for r in un if r["grain"] == g and not r["correct"]), "runs": sum(1 for r in un if r["grain"] == g),
                     "max_err": max((r["rel_error"] for r in un if r["grain"] == g), default=0)} for g in ("pair", "body")}
    d["fs"] = {v: {str(t): m(pick("false_sharing", variant=v, threads=t)) for t in threads} for v in ("slots", "padded")}
    sc = {}
    for r in sched_rows:
        sc.setdefault(r["loop"], {}).setdefault(r["schedule"], {}).setdefault(r["threads"], []).append(r)
    d["sched"] = {"n": int(sched_rows[0]["n"]) if sched_rows else None, "evals": int(sched_rows[0]["evals"]) if sched_rows else None,
                  "seq": round(med(float(r["seconds"]) for r in sched_rows if r["loop"] == "seq"), 6) if sched_rows else None}
    for loop in ("full", "tri"):
        d["sched"][loop] = {s: {t: [round(med(float(r["seconds"]) for r in rs), 6), round(med(float(r["imbalance"]) for r in rs), 3)]
                                for t, rs in by_t.items()} for s, by_t in sc.get(loop, {}).items()}
    exp_ok = [r for r in rows if r["expected_correct"]]
    d["ok"] = all(r["correct"] for r in exp_ok) and all(c["pass"] for c in checks) and all(r.get("correct") == "yes" for r in sched_rows)
    d["checked"] = len(exp_ok) + len(checks) + len(sched_rows)
    d["max_err"] = max((r["rel_error"] for r in exp_ok), default=0)
    d["minutes"] = meta.get("minutes")
    return d


def fmt(x, nd=3):
    return "-" if x is None else f"{x:.{nd}f}"


def screen_table(d):
    th = d["threads"]
    lines = ["Strong scaling, reduction version (speed-up = sequential time / parallel time):",
             "  N      seq (s) " + "".join(f"  {t:>2} thr (s)  speed-up" for t in th)]
    for n, s in d["seq"].items():
        cells = ""
        for t in th:
            p = d["red"][n][str(t)]
            cells += f"  {fmt(p, 4):>10}  {fmt(s / p if s and p else None, 2):>8}"
        lines.append(f"  {n:<6} {fmt(s, 4):>8}{cells}")
    tmax = str(max(th))
    fs = d["fs"]
    if fs["slots"].get(tmax) and fs["padded"].get(tmax):
        lines.append(f"False sharing at {tmax} threads: side by side {fmt(fs['slots'][tmax], 4)} s, padded {fmt(fs['padded'][tmax], 4)} s "
                     f"({fs['slots'][tmax] / fs['padded'][tmax]:.1f} times slower when the sums share a cache line)")
    tri = d["sched"].get("tri", {})
    if tri.get("static", {}).get(tmax) and tri.get("dynamic16", {}).get(tmax):
        lines.append(f"Triangular loop at {tmax} threads: static {fmt(tri['static'][tmax][0], 4)} s (imbalance {tri['static'][tmax][1]:.2f}), "
                     f"dynamic,16 {fmt(tri['dynamic16'][tmax][0], 4)} s (imbalance {tri['dynamic16'][tmax][1]:.2f})")
    lines.append(f"Correctness: {'all ' + str(d['checked']) + ' results match the sequential result' if d['ok'] else 'SOME RESULTS DO NOT MATCH'} "
                 f"(largest relative error {d['max_err']:.1e}); the unprotected version was wrong in "
                 f"{d['race']['pair']['wrong']} of {d['race']['pair']['runs']} runs (per pair), as expected.")
    if d.get("pph"):
        n8 = max(d["seq"], key=int)
        best = min(v for v in d["red"][n8].values() if v)
        lines.append(f"Cost: N = {n8}, {d['steps']} steps, fastest run {best:.3f} s at {d['pph']} USD/hour = {best * d['pph'] / 3600:.6f} USD per run; "
                     f"the whole kit took {d['minutes']} min = {d['minutes'] / 60 * d['pph']:.4f} USD")
    return "\n".join(lines)


def summary_text(meta, member, data):
    """The block the hub form reads: one 'Key: value' per line (keep the keys stable)."""
    cores = meta.get("physical_cores") or "?"
    return "\n".join([
        "===== S3 kit summary (copy from here) =====",
        f"Member: {member}",
        f"CPU: {meta.get('cpu_name') or meta.get('processor') or 'unknown'}",
        f"Cores / threads: {cores} / {meta.get('logical_cpus') or '?'}",
        f"Architecture: {meta.get('arch', '')}",
        f"Processor / program architecture: {meta.get('host_arch', '') or '?'} / {meta.get('binary_arch', '') or '?'}"
        + (" (the programs ran under emulation)" if meta.get("host_arch") and meta.get("binary_arch")
           and meta["host_arch"] != meta["binary_arch"] else ""),
        f"Max clock MHz: {meta.get('max_mhz', '')}",
        f"Cache: L2 {meta.get('l2', '') or '?'}, L3 {meta.get('l3', '') or '?'}",
        f"RAM GB: {meta.get('ram_gb', '')}",
        f"OS: {meta.get('os_name') or meta.get('platform', '')}",
        f"Compiler: {next((x.split(':', 1)[1].strip() for x in meta.get('build_info', '').splitlines() if x.startswith('compiler')), '')}",
        f"Threads tested: {', '.join(map(str, meta.get('threads', [])))}",
        f"Minutes: {meta.get('minutes', '')}",
        f"All correct: {'yes' if data.get('ok') else 'NO'}",
        f"Data: {json.dumps(data, separators=(',', ':'))}",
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
    sys.exit(main())
