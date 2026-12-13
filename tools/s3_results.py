"""Stage 3 results: the final paper's tables and figures from every machine's S3 kit run.

    python 03-Project-Code/nbody-cpp/tools/s3_results.py
    python tools/s3_results.py --in DIR [--in DIR ...] --hub-dir DIR --out DIR [--primary NAME]

Reads (defaults: the project's 15-Project-Stage3*/2-Benchmark-Results folder):
  raw/   what tools/run_s3.py wrote on each machine: one folder per run (or the .zip / .tar.gz the kit makes) with
         hub-data.json + meta.json, or only s3_runs.csv + s3_schedules.csv + meta.json (the medians are then rebuilt
         with run_s3.compact, the kit's own code, so they are the same numbers the kit would have printed)
  hub/   *.txt files holding the summary block a member pasted ("===== S3 kit summary" to "===== end =====", with
         its "Data:" line); 00-Team-Hub/_build/fetch_s3_inputs.py writes them
The newest run per member and machine is used and quick test runs (--quick) are left out; both are listed.
Writes into --out (files with the same names are replaced):
  S3-results.json   every machine: the kit's data verbatim plus member, label, CPU, architecture family, cores,
                    threads, OS, compiler, price per hour; the primary machine; derived tables (speed-up, efficiency,
                    Karp-Flatt serial fraction, weak scaling, synchronisation and false-sharing ratios, schedules,
                    cost per run, one row per machine at the largest N)
  S3-results.md     every table, the checks, missing members, files used and ignored
  S3-results.csv    one row per machine (for Excel)
  figures/fig-s3-*.png (300 dpi) and .svg
Only the Python standard library and matplotlib are needed.
"""
import argparse
import csv
import datetime as dt
import io
import json
import math
import pathlib
import re
import sys
import tarfile
import zipfile

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parents[3]                      # project folder (tools -> nbody-cpp -> 03-Project-Code -> root)
sys.path.insert(0, str(HERE.parent))
import run_s3                               # noqa: E402  compact(): the kit's own summary code
from stage1_results import clean_cpu, load_team, match_member, norm, short_cpu   # noqa: E402


def results_folder():
    found = sorted(p for p in ROOT.glob("15-Project-Stage3*") if p.is_dir())
    return (found[0] if found else ROOT / "15-Project-Stage3") / "2-Benchmark-Results"


RESULTS = results_folder()
FULL = {"steps": 10, "reps": 7, "max_n": 8000}   # run_s3.py full settings
FS_N = 2000              # run_s3.py full settings: N of the false-sharing runs (compact() does not store it)
AMDAHL_F = 0.0015        # largest sequential share of a step (Stage 1 profile: at most 0.15%)
SPREAD_LIMIT = 10.0      # percent: interquartile range over the median of the repeats
MAX_FILE = 50 * 2**20    # never read a single input file larger than this

# colours of the project's design (learn portal): x86-64 navy, Arm orange, reduction teal, ideal grey dashed
INK, MUTED, NAVY, BLUE = "#1E2638", "#56607C", "#1B2559", "#2C4FD1"
ORANGE, TEAL, DANGER, GREY = "#E8590C", "#0E9AA0", "#B42318", "#9AA1B5"
RULE_SOFT, AXIS = "#E3E7F3", "#A7AFC6"
ARCH_COL = {"x86-64": NAVY, "Arm": ORANGE, "unknown": MUTED}
RAMP = {"x86-64": ["#A6B1DB", "#6B7CC4", "#34479C", NAVY], "Arm": ["#F6BC98", "#EF8A4E", ORANGE, "#9C3C07"]}
METHOD_COL = {"critical": NAVY, "atomic": BLUE, "lock": "#9AA4C4", "reduction": TEAL}
MARKERS = ["o", "s", "^", "D", "v", "P"]
SCHEDULES = [("static", "static"), ("static1", "static,1"), ("dynamic16", "dynamic,16"), ("guided", "guided")]
W = 3.5                  # figure width in inches: readable at half the page width
DASHES = "[" + "".join(chr(c) for c in (0x2013, 0x2014, 0x2212, 0xB7, 0x2022)) + "]"   # en/em dash, minus, middle dot, bullet: never in the report


def halo():
    """A thin white outline behind value labels, so they stay readable where they cross a line."""
    from matplotlib import patheffects
    return [patheffects.withStroke(linewidth=2.2, foreground="white")]


# ---------- small helpers ----------
def fsec(x, sig=4):
    """Seconds with 4 significant digits, never in scientific notation (1.156, 0.2134, 0.001010)."""
    if x is None:
        return "-"
    if x == 0:
        return "0"
    return f"{x:.{max(0, sig - 1 - math.floor(math.log10(abs(x))))}f}"


def fx(x, d=2):
    return "-" if x is None else f"{x:.{d}f}x"


def fpct(x, d=0):
    return "-" if x is None else f"{100 * x:.{d}f}%"


def ftime_short(x):
    """For bar labels: 6.33 s, 71 ms, 1.0 ms."""
    if x is None:
        return ""
    if x >= 1:
        return f"{x:.2f} s"
    if x >= 0.0995:
        return f"{x:.3f} s"
    return f"{x * 1000:.0f} ms" if x >= 0.00995 else f"{x * 1000:.1f} ms"


def r6(x):
    return None if x is None else float(f"{x:.6g}")


def slug(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (s or "").lower())).strip("-")[:48]


def norm_time(s):
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime((s or "").strip(), f).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return ""


def decode(raw):
    """Text of a file the kit or a member saved (UTF-8 with or without BOM, or UTF-16 from Notepad)."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def by_int(keys):
    return sorted(keys, key=int)


def md_table(head, body, text_cols=1):
    cell = lambda c: str(c).replace("|", "\\|")   # machine labels contain " | "
    out = ["| " + " | ".join(map(cell, head)) + " |", "|" + "|".join("---" if i < text_cols else "---:" for i in range(len(head))) + "|"]
    out += ["| " + " | ".join(map(cell, row)) + " |" for row in body]
    return "\n".join(out)


# ---------- architecture ----------
ARM_CPU = re.compile(r"snapdragon|qualcomm|oryon|apple m\d|neoverse|ampere|altra|graviton|cobalt|cortex|kunpeng|"
                     r"\barmv?8|\barmv?9|microsoft sq", re.I)
X86_CPU = re.compile(r"intel|amd|ryzen|epyc|xeon|threadripper|core\(tm\)|pentium|celeron|athlon", re.I)


def arch_family(arch, cpu, os_name, harch="", barch=""):
    """(family, emulated). The family is the hardware's; emulated means the x64 kit binary ran on an Arm CPU
    (Windows on Arm with the prebuilt Windows programs, or an x86-64 Python under Rosetta).
    Kits from 9 Dec 2026 on also save harch (the processor's own architecture) and barch (read from the program's
    header); when both are there they decide, otherwise the guess below from Python's arch, the CPU name and the OS."""
    h, b = (harch or "").lower(), (barch or "").lower()
    if h in ("x86_64", "arm64") and b in ("x86_64", "arm64"):
        return ("Arm" if h == "arm64" else "x86-64"), h != b
    a = (arch or "").lower()
    binary_x86 = a in ("amd64", "x86_64", "x64", "i386", "i686", "x86")
    hw_arm = a in ("arm64", "aarch64", "armv8l", "armv7l", "arm") or bool(ARM_CPU.search(cpu or ""))
    if hw_arm:
        return "Arm", binary_x86 or "windows" in (os_name or "").lower()
    if binary_x86 or X86_CPU.search(cpu or ""):
        return "x86-64", False
    return "unknown", False


# ---------- readers ----------
def rebuild(runs_text, sched_text, checks_text, meta):
    """The kit's compact() medians from the raw CSV files (same code, so the same numbers)."""
    rows = []
    for r in csv.DictReader(io.StringIO(runs_text)):
        rows.append({"experiment": r["experiment"], "variant": r["variant"], "grain": r["grain"], "schedule": r["schedule"],
                     "chunk": r["chunk"], "threads": int(r["threads"]), "n": int(r["n"]), "steps": int(r["steps"]),
                     "repeat": int(r["repeat"]), "seconds": float(r["seconds"]), "pe": float(r["pe"]),
                     "drift": float(r["drift"]), "rel_error": float(r["rel_error"]), "correct": r["correct"] == "True",
                     "expected_correct": r["expected_correct"] == "True"})
    sched_rows = list(csv.DictReader(io.StringIO(sched_text)))
    checks = json.loads(checks_text) if checks_text else []
    return json.loads(json.dumps(run_s3.compact(rows, sched_rows, checks, meta)))


def kit_sources(folder):
    """Every kit run under `folder`: (name, kind, read, mtime); read(file name) gives that file's text or None."""
    out = []
    for meta in sorted(folder.rglob("meta.json")):
        d = meta.parent
        if (d / "hub-data.json").exists() or (d / "s3_runs.csv").exists():
            def read(f, d=d):
                p = d / f
                return decode(p.read_bytes()) if p.exists() and p.stat().st_size < MAX_FILE else None
            out.append((d.relative_to(folder).as_posix() or d.name, "kit folder", read, meta.stat().st_mtime))
    for z in sorted(folder.rglob("*.zip")):
        try:
            zf = zipfile.ZipFile(z)
        except (zipfile.BadZipFile, OSError):
            continue
        info = {i.filename: i for i in zf.infolist()}
        for name in info:
            if name.endswith("meta.json"):
                pre = name[:-len("meta.json")]
                if pre + "hub-data.json" in info or pre + "s3_runs.csv" in info:
                    def read(f, zf=zf, pre=pre, info=info):
                        i = info.get(pre + f)
                        return decode(zf.read(i)) if i and i.file_size < MAX_FILE else None
                    out.append((f"{z.relative_to(folder).as_posix()}:{pre.rstrip('/') or z.stem}", "kit zip", read,
                                z.stat().st_mtime))
    for t in sorted(list(folder.rglob("*.tar.gz")) + list(folder.rglob("*.tgz"))):
        try:
            tf = tarfile.open(t, "r:gz")
            members = {m.name: m for m in tf.getmembers() if m.isfile()}
        except (tarfile.TarError, OSError):
            continue
        for name in members:
            if name.endswith("meta.json"):
                pre = name[:-len("meta.json")]
                if pre + "hub-data.json" in members or pre + "s3_runs.csv" in members:
                    def read(f, tf=tf, pre=pre, members=members):
                        m = members.get(pre + f)
                        return decode(tf.extractfile(m).read()) if m and m.size < MAX_FILE else None
                    out.append((f"{t.relative_to(folder).as_posix()}:{pre.rstrip('/') or t.stem}", "kit zip", read,
                                t.stat().st_mtime))
    return out


def read_kit(name, kind, read, mtime):
    meta = json.loads(read("meta.json"))
    hub, runs, sched = read("hub-data.json"), read("s3_runs.csv"), read("s3_schedules.csv")
    notes, rebuilt = [], None
    if runs and sched:
        try:
            rebuilt = rebuild(runs, sched, read("s3_checks.json"), meta)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            notes.append(f"the raw CSV files could not be summarised ({type(e).__name__}: {e})")
    data = json.loads(hub) if hub else rebuilt
    if data is None:
        raise ValueError("no hub-data.json and no usable s3_runs.csv + s3_schedules.csv")
    if hub and rebuilt is not None and rebuilt != data:
        notes.append("hub-data.json does not match the medians rebuilt from s3_runs.csv: check which file is right")
    if not hub:
        notes.append("no hub-data.json: medians rebuilt from s3_runs.csv and s3_schedules.csv")
    if runs and not read("s3_checks.json"):
        notes.append("no s3_checks.json: the position checks are not in the correctness count")
    started = norm_time(meta.get("started", ""))
    when = started
    if started and meta.get("minutes"):   # a run counts from its end, like a pasted summary
        when = (dt.datetime.strptime(started, "%Y-%m-%d %H:%M:%S") + dt.timedelta(minutes=float(meta["minutes"]))).strftime("%Y-%m-%d %H:%M:%S")
    compiler = next((x.split(":", 1)[1].strip() for x in meta.get("build_info", "").splitlines() if x.startswith("compiler")), "")
    raw_name = name.split(":")[-1].rstrip("/").split("/")[-1]
    return {"raw_name": raw_name, "hub_member": "", "cpu": meta.get("cpu_name") or meta.get("processor") or data.get("cpu") or "",
            "arch": meta.get("arch") or data.get("arch") or "", "cores": meta.get("physical_cores") or None,
            "threads": meta.get("logical_cpus") or None, "os": meta.get("os_name") or meta.get("platform") or "",
            "compiler": compiler, "pph": float(meta.get("price_per_hour") or data.get("pph") or 0),
            "minutes": meta.get("minutes", data.get("minutes")), "kit_label": meta.get("label") or data.get("label") or "",
            "quick": bool(meta.get("quick")), "started": started,
            "time": when or dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "data": data, "source": name, "kind": kind, "notes": notes,
            "raw": {"meta": meta, "has_csv": bool(runs)}}


START = re.compile(r"^=+\s*S3 kit summary.*$", re.I | re.M)
END = re.compile(r"^=+\s*end\s*=+\s*$", re.I | re.M)
TEXT_KEYS = {"member": "member", "cpu": "cpu", "cores / threads": "cores_threads", "architecture": "arch", "os": "os",
             "compiler": "compiler", "all correct": "all_correct", "minutes": "minutes", "threads tested": "threads_tested",
             "hub member": "hub_member", "saved on hub": "saved", "hub key": "hub_key"}


def summary_blocks(text):
    """The pasted summary blocks of a text file, oldest first (the header lines before the first block go with each)."""
    starts = [m.start() for m in START.finditer(text)]
    if not starts:
        return [text] if "Data:" in text else []
    head = text[:starts[0]]
    blocks = []
    for k, s in enumerate(starts):
        chunk = text[s:starts[k + 1] if k + 1 < len(starts) else len(text)]
        e = END.search(chunk)
        blocks.append(head + "\n" + (chunk[:e.start()] if e else chunk))
    return blocks


def parse_block(block):
    """Fields and the Data: JSON of one summary block. Tolerates WhatsApp stars and a Data: line broken by a window."""
    f = {}
    for line in block.splitlines():
        m = re.match(r"^\s*\*?([A-Za-z][A-Za-z /]*?)\*?\s*:\s*(.*?)\s*$", line)
        if m and m.group(1).strip().lower() in TEXT_KEYS and TEXT_KEYS[m.group(1).strip().lower()] not in f:
            f[TEXT_KEYS[m.group(1).strip().lower()]] = m.group(2)
    i = block.find("Data:")
    if i < 0:
        raise ValueError("no Data: line")
    s = block[i + 5:]
    s = s[s.find("{"):] if "{" in s else ""
    dec = json.JSONDecoder()
    try:
        data = dec.raw_decode(s)[0]
    except json.JSONDecodeError:
        data = dec.raw_decode(re.sub(r"\s*\n\s*", "", s))[0]   # a long line wrapped when copied from a window
    if not isinstance(data, dict) or "seq" not in data or "red" not in data:
        raise ValueError("the Data: line is not the kit's data")
    return f, data


def read_text(path):
    text = decode(path.read_bytes())
    out, errors = [], []
    blocks = summary_blocks(text)
    for k, block in enumerate(blocks, 1):
        name = path.name + (f" (block {k} of {len(blocks)})" if len(blocks) > 1 else "")
        try:
            f, data = parse_block(block)
        except (ValueError, json.JSONDecodeError) as e:
            errors.append(f"{name} (not readable: {e})")
            continue
        m = re.match(r"\s*(\d+|\?)\s*/\s*(\d+|\?)", f.get("cores_threads", ""))
        cores, threads = (int(m.group(1)) if m and m.group(1).isdigit() else None,
                          int(m.group(2)) if m and m.group(2).isdigit() else None)
        try:
            minutes = float(f.get("minutes", "")) if f.get("minutes") else data.get("minutes")
        except ValueError:
            minutes = data.get("minutes")
        saved = norm_time(f.get("saved", ""))
        sizes = [int(n) for n in data.get("seq", {})]
        out.append({"raw_name": f.get("member", "") or path.stem, "hub_member": f.get("hub_member", ""),
                    "cpu": f.get("cpu") or data.get("cpu") or "", "arch": f.get("arch") or data.get("arch") or "",
                    "cores": cores, "threads": threads, "os": f.get("os", ""), "compiler": f.get("compiler", ""),
                    "pph": float(data.get("pph") or 0), "minutes": minutes, "kit_label": data.get("label") or "",
                    "quick": data.get("steps", FULL["steps"]) < FULL["steps"] and max(sizes or [0]) < FULL["max_n"],
                    "started": "", "time": saved or dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "data": data, "source": name, "kind": "hub text", "notes": [],
                    "raw": {"all_correct_line": f.get("all_correct", ""), "has_csv": False}})
    return out, errors


# ---------- collect ----------
def short_name(full):
    toks = full.split()
    s = f"{toks[0]} {toks[-1]}" if len(toks) > 1 else full
    return s.title() if s.isupper() else s


CLOUD = re.compile(r"azure|aws|ec2|gcp|google cloud|oracle|github|runner|\bvm\b|cloud|graviton|cobalt|ampere", re.I)


def finish(m, team):
    """Member, label and architecture of one run."""
    full = match_member(m["raw_name"], team) or (match_member(m["hub_member"], team) if m["hub_member"] else None)
    m["member_full"] = full or ""
    m["matched"] = bool(full)
    m["member"] = short_name(full) if full else m["raw_name"]
    m["first"] = m["member"].split()[0] if full else m["raw_name"]
    m["cpu"] = clean_cpu(m["cpu"])
    m["cpu_short"] = short_cpu(m["cpu"])
    m["arch_family"], m["emulated"] = arch_family(m["arch"], m["cpu"], m["os"], m["data"].get("harch", ""), m["data"].get("barch", ""))
    m["draft"] = "draft" in m["kit_label"].lower()
    m["cloud"] = m["pph"] > 0 or bool(CLOUD.search(m["kit_label"]))
    m["ok"] = bool(m["data"].get("ok"))
    m["threads_tested"] = list(m["data"].get("threads") or [])
    m["key"] = (norm(m["member_full"] or m["raw_name"]), norm(m["cpu"]), m["threads"] or max(m["threads_tested"] or [0]))
    return m


KIND_RANK = {"kit folder": 0, "kit zip": 1, "hub text": 2}


def collect(in_dirs, hub_dir, team):
    cands, ignored, used = [], [], []
    for d in in_dirs:
        if not d.exists():
            continue
        for name, kind, read, mtime in kit_sources(d):
            try:
                cands.append(read_kit(name, kind, read, mtime))
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                ignored.append(f"{name} (not readable: {e})")
    if hub_dir and hub_dir.exists():
        for p in sorted(hub_dir.glob("*.txt")):
            runs, errors = read_text(p)
            ignored += errors
            if not runs and not errors:
                ignored.append(f"{p.name} (no S3 kit summary in it)")
            cands += runs
    cands = [finish(m, team) for m in cands]
    keep = []
    for m in cands:
        if m["quick"]:
            sizes = by_int(m["data"].get("seq", {}))
            ignored.append(f"{m['source']} (quick test run of {m['member']}: N up to {sizes[-1] if sizes else '?'}, "
                           f"{m['data'].get('steps')} steps; not used)")
        else:
            keep.append(m)
    groups = {}
    for m in keep:
        groups.setdefault(m["key"], []).append(m)
    machines = []
    for ms in groups.values():
        ms.sort(key=lambda m: m["time"], reverse=True)          # newest first
        best = min((x for x in ms if x["data"] == ms[0]["data"]), key=lambda x: KIND_RANK[x["kind"]])   # same run: keep the raw files
        machines.append(best)
        for x in ms:
            if x is best:
                continue
            why = (f"the same run as {best['source']}" if x["data"] == best["data"] else
                   f"older run ({x['time'][:16]}) of {best['member']} on {best['cpu_short']}; the newer one is {best['source']}")
            ignored.append(f"{x['source']} ({why})")
    order = {norm(n): i for i, n in enumerate(team)}
    machines.sort(key=lambda m: (order.get(norm(m["member_full"]), 99), m["cloud"], m["cpu_short"], m["source"]))
    seen_ids, seen_labels = set(), {}
    for i, m in enumerate(machines, 1):
        what = m["kit_label"] if m["cloud"] and m["kit_label"] else m["cpu_short"]
        m["label"] = what if (m["cloud"] and not m["matched"] and m["kit_label"]) else f"{m['first']} | {what}"
        seen_labels[m["label"]] = seen_labels.get(m["label"], 0) + 1
        if seen_labels[m["label"]] > 1:
            m["label"] += f" ({seen_labels[m['label']]})"
        base = slug(f"{m['first']}-{what}") or f"machine-{i}"
        mid, k = base, 2
        while mid in seen_ids:
            mid, k = f"{base}-{k}", k + 1
        seen_ids.add(mid)
        m["id"] = mid
        m["no"] = order.get(norm(m["member_full"]), 98) + 1
        used.append(m["source"])
    return machines, ignored, used


def pick_primary(machines, team, want):
    if want:
        w = norm(want)
        for m in machines:
            if w in (norm(m["id"]), norm(m["label"])) or (w and (w in norm(m["label"]) or w == norm(m["first"]))):
                return m
        raise SystemExit(f"--primary {want!r} matches no machine; the machines are: " + ", ".join(m["id"] for m in machines))
    leader = norm(team[0]) if team else ""
    mine = [m for m in machines if leader and norm(m["member_full"]) == leader]
    pool = mine or machines
    return max(pool, key=lambda m: (max(m["threads_tested"] or [0]), not m["cloud"], m["time"]))


# ---------- derived numbers ----------
def amdahl(p, f=AMDAHL_F):
    return 1 / (f + (1 - f) / p)


def derive(m):
    d = m["data"]
    th = [str(t) for t in d.get("threads", [])]
    sizes = by_int(d.get("seq", {}))
    out = {"n_max": sizes[-1] if sizes else None, "t_max": th[-1] if th else None,
           "speedup": {}, "efficiency": {}, "karp_flatt": {}}
    for n in sizes:
        s = d["seq"].get(n)
        for t in th:
            p = d["red"].get(n, {}).get(t)
            S = s / p if s and p else None
            out["speedup"].setdefault(n, {})[t] = r6(S)
            out["efficiency"].setdefault(n, {})[t] = r6(S / int(t)) if S else None
            out["karp_flatt"].setdefault(n, {})[t] = r6((1 / S - 1 / int(t)) / (1 - 1 / int(t))) if S and int(t) > 1 else None
    w = d.get("weak", {})
    t1 = (w.get("1") or [None, None])[1]
    out["weak"] = {t: {"n": v[0], "seconds": v[1], "efficiency": r6(t1 / v[1]) if t1 and v[1] else None}
                   for t, v in sorted(w.items(), key=lambda kv: int(kv[0]))}
    sync = d.get("sync", {})
    out["sync"] = {"n_body": sync.get("n_body"), "n_pair": sync.get("n_pair"), "steps_pair": sync.get("steps_pair")}
    for g in ("body", "pair"):
        tab = sync.get(g, {})
        red = tab.get("reduction", {})
        out["sync"][g + "_vs_reduction"] = {v: {t: r6(x / red[t]) if x and red.get(t) else None for t, x in ts.items()}
                                           for v, ts in tab.items()}
    fs = d.get("fs", {})
    out["false_sharing"] = {"n": FS_N, "slots_vs_padded": {t: r6(fs["slots"][t] / fs["padded"][t])
                                                          if fs.get("slots", {}).get(t) and fs.get("padded", {}).get(t) else None
                                                          for t in th}}
    sc = d.get("sched", {})
    out["schedules"] = {"n": sc.get("n"), "evals": sc.get("evals"), "seq": sc.get("seq")}
    for loop in ("full", "tri"):
        tab = sc.get(loop, {})
        best = {t: min((v[t][0] for v in tab.values() if v.get(t)), default=None) for t in th}
        out["schedules"][loop] = {s: {t: {"seconds": v[0], "imbalance": v[1],
                                          "speedup": r6(sc["seq"] / v[0]) if sc.get("seq") and v[0] else None,
                                          "vs_best": r6(v[0] / best[t]) if best.get(t) else None}
                                      for t, v in ts.items()} for s, ts in tab.items()}
    n8 = out["n_max"]
    bt = min(((d["red"][n8][t], t) for t in th if d["red"].get(n8, {}).get(t)), default=(None, None)) if n8 else (None, None)
    out["best"] = {"n": n8, "seconds": bt[0], "threads": int(bt[1]) if bt[1] else None}
    pph = m["pph"]
    if pph > 0 and bt[0]:
        out["cost"] = {"usd_per_hour": pph, "n": n8, "steps": d.get("steps"), "best_threads": out["best"]["threads"],
                       "best_seconds": bt[0], "usd_per_run": r6(bt[0] * pph / 3600),
                       "usd_per_1000_runs": r6(bt[0] * pph / 3600 * 1000),
                       "usd_per_sequential_run": r6(d["seq"][n8] * pph / 3600) if d["seq"].get(n8) else None,
                       "kit_minutes": m["minutes"], "usd_kit": r6(m["minutes"] / 60 * pph) if m["minutes"] else None}
    else:
        out["cost"] = None
    return out


def cross_table(machines, primary):
    rows = []
    p_seq = primary["data"]["seq"].get(primary["derived"]["n_max"]) if primary else None
    for m in machines:
        dv, d = m["derived"], m["data"]
        n, t = dv["n_max"], dv["t_max"]
        if not n or not t:
            continue
        seq, par = d["seq"].get(n), d["red"].get(n, {}).get(t)
        rows.append({"id": m["id"], "label": m["label"], "arch_family": m["arch_family"], "emulated": m["emulated"],
                     "n": int(n), "threads": int(t), "seq_s": seq, "par_s": par, "speedup": dv["speedup"][n][t],
                     "efficiency": dv["efficiency"][n][t], "best_threads": dv["best"]["threads"],
                     "best_s": dv["best"]["seconds"], "seq_vs_primary": r6(seq / p_seq) if seq and p_seq else None,
                     "pph": m["pph"], "usd_per_run": (dv["cost"] or {}).get("usd_per_run")})
    return rows


# ---------- checks ----------
def checks(machines, primary, team, ignored):
    out = []
    for m in machines:
        d, who = m["data"], m["label"]
        if not m["ok"]:
            e = d.get("max_err", 0) or 0
            out.append(f"**Correctness:** {who}: some results do NOT match the sequential result (largest relative energy "
                       f"error {e:.1e}" + ("; the energies agree, so a position check or a schedule check failed" if e <= 1e-9 else "")
                       + "). Do not use these numbers until the reason is found: ask for the results zip (s3_checks.json, "
                       "s3_schedules.csv).")
        for g in ("pair", "body"):
            r = d.get("race", {}).get(g, {})
            if r.get("runs") and r.get("wrong", 0) < r["runs"]:
                out.append(f"Race: {who}: the unprotected version (once per {g}) was right in {r['runs'] - r['wrong']} of "
                           f"{r['runs']} runs. A race does not show every time; say so if this machine is used for the race.")
        if not d.get("race", {}).get("pair", {}).get("runs"):
            out.append(f"Race: {who}: tested on 1 thread only, so the unprotected version was not run.")
        if d.get("steps") != FULL["steps"] or d.get("reps") != FULL["reps"]:
            out.append(f"Settings: {who}: {d.get('steps')} steps and {d.get('reps')} repeats (the kit uses "
                       f"{FULL['steps']} and {FULL['reps']}). Do not mix its times with the others.")
        big = [f"N = {int(n):,} at {t} thr: {v:.1f}%" for n, ts in sorted(d.get("spread", {}).items(), key=lambda kv: int(kv[0]))
               for t, v in sorted(ts.items(), key=lambda kv: int(kv[0])) if v is not None and v > SPREAD_LIMIT]
        if big:
            out.append(f"Spread over {SPREAD_LIMIT:.0f}%: {who}: " + "; ".join(big) + " (interquartile range of the 7 runs "
                       "over the median). Other programs running, or a laptop on battery? A re-run with everything else closed helps.")
        tmax = max(m["threads_tested"] or [0])
        if tmax < 8:
            out.append(f"Fewer than 8 threads: {who}: tested up to {tmax} thread(s) ({m['threads'] or '?'} logical CPUs), "
                       f"so its speed-ups stop at {tmax}. Compare it with the others at {tmax} threads, not at 8.")
        if m["cores"] and tmax > m["cores"]:
            out.append(f"Hardware threads: {who}: {tmax} threads on {m['cores']} physical cores; above {m['cores']} threads "
                       "two threads share a core, so the speed-up flattens there.")
        if m["emulated"]:
            how = ("the Windows kit runs the prebuilt x64 programs, so on this Arm CPU they ran under emulation"
                   if "windows" in (m["os"] or "").lower() else f"an x86-64 build ({m['arch']}) ran on this Arm CPU under emulation")
            out.append(f"Emulation: {who}: {how}. Its times are not native Arm times: label it as emulated in the paper, "
                       "or build natively (WSL or Linux: bash tools/run-s3.sh) and run again.")
        if m["arch_family"] == "unknown":
            out.append(f"Architecture: {who}: could not tell x86-64 or Arm from '{m['arch']}' / '{m['cpu']}'.")
        if not m["matched"] and not m["cloud"]:
            out.append(f"Name: {m['source']}: '{m['raw_name']}' does not match one team member; it is shown as written.")
        if m["draft"]:
            out.append(f"First run: {who} is marked as a draft in its kit label (run while other programs were open). "
                       "Replace it with a clean run before the numbers go into the paper.")
        for n in m["notes"]:
            out.append(f"Files: {m['source']}: {n}.")
    native_arm = [m for m in machines if m["arch_family"] == "Arm" and not m["emulated"]]
    if not native_arm:
        out.append("**TO COMPLETE:** no native Arm machine yet; the handout asks for at least two CPU architectures. "
                   "Azure Arm VM run by Hassan and Mahmoud (S3-04, Wed 9 Dec; see ARM-RUN-GUIDE.md), or the GitHub "
                   "Arm runner as the backup.")
    priced = [m for m in machines if m["pph"] > 0]
    if not priced:
        out.append("**TO COMPLETE:** no machine with a price per hour, so there is no cost per run yet. It comes from the "
                   "Azure runs with --price-per-hour (S3-04, Hassan and Mahmoud).")
    elif not any(m["arch_family"] == "Arm" for m in priced) or not any(m["arch_family"] == "x86-64" for m in priced):
        have = "Arm" if any(m["arch_family"] == "Arm" for m in priced) else "x86-64"
        out.append(f"Cost: only {have} cloud machines have a price. A fair cost comparison needs an x86-64 and an Arm VM "
                   "with the same number of vCPUs, in the same region.")
    dup = [i for i in ignored if "older run" in i or "the same run as" in i]
    if dup:
        out.append(f"Duplicates: {len(dup)} older or repeated run(s) left out; the newest run per member and machine is "
                   "used (see Files ignored).")
    quick = [i for i in ignored if "quick test run" in i]
    if quick:
        out.append(f"Quick runs: {len(quick)} test run(s) with --quick left out (see Files ignored).")
    have = {norm(m["member_full"]) for m in machines if m["matched"]}
    missing = [short_name(n) for n in team if norm(n) not in have]
    return out, missing


# ---------- figures ----------
def setup_matplotlib():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams.update({
        "font.family": "Segoe UI" if "Segoe UI" in names else "DejaVu Sans", "font.size": 8,
        "axes.labelsize": 8, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "legend.fontsize": 7,
        "text.color": INK, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED,
        "axes.edgecolor": AXIS, "axes.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": RULE_SOFT, "grid.linewidth": 0.7, "axes.axisbelow": True,
        "xtick.major.size": 3, "xtick.major.width": 0.8, "ytick.major.size": 0, "ytick.major.pad": 4,
        "legend.frameon": False, "legend.handlelength": 2.0, "legend.borderaxespad": 0.3,
        "axes.unicode_minus": False, "svg.fonttype": "none", "lines.solid_capstyle": "round",
        "savefig.dpi": 300, "savefig.bbox": "tight", "savefig.pad_inches": 0.04,
    })
    return plt


def save(fig, plt, out_dir, name, figs):
    fig.savefig(out_dir / f"{name}.png", dpi=300)
    fig.savefig(out_dir / f"{name}.svg", metadata={"Date": None})
    plt.close(fig)
    figs.append(name)


def tick_threads(ax, ts, labels=None, log2=False):
    """Thread counts on x. log2=True spaces 1, 2, 4, 8 evenly (for plots whose ideal is a flat line)."""
    if log2:
        ax.set_xscale("log", base=2)
        ax.minorticks_off()
        ax.set_xlim(min(ts) / 1.32, max(ts) * 1.32)
    else:
        ax.set_xlim(min(ts) - 0.45, max(ts) + 0.45)
    ax.set_xticks(ts)
    ax.set_xticklabels(labels or [str(t) for t in ts])


def fig_strong(m, plt, out_dir, figs):
    d, dv = m["data"], m["derived"]
    ts = d["threads"]
    tmax = max(ts)
    sizes = by_int(d["seq"])
    ramp = RAMP.get(m["arch_family"], RAMP["x86-64"])[-len(sizes):] if len(sizes) <= 4 else [ARCH_COL[m["arch_family"]]] * len(sizes)
    fig, ax = plt.subplots(figsize=(W, 2.55))
    ax.plot([1, tmax], [1, tmax], color=GREY, lw=1, ls=(0, (4, 3)), label="Ideal, S = p", zorder=1)
    ps = [1 + i * (tmax - 1) / 80 for i in range(81)]
    ax.plot(ps, [amdahl(p) for p in ps], color=MUTED, lw=1.1, ls=(0, (1, 1.5)), label=f"Amdahl bound, f = {AMDAHL_F * 100:.2f}%", zorder=1)
    for i, n in enumerate(sizes):
        pts = [(t, dv["speedup"][n][str(t)]) for t in ts if dv["speedup"][n].get(str(t))]
        if pts:
            ax.plot(*zip(*pts), color=ramp[i], marker=MARKERS[i % len(MARKERS)], lw=1.5, ms=3.6, label=f"N = {int(n):,}", zorder=3)
    # value at the most threads for the smallest and the largest N, on the right, kept at least 9 points apart
    ends = [(i, dv["speedup"][sizes[i]].get(str(tmax))) for i in sorted({0, len(sizes) - 1})]
    ends = [(i, v) for i, v in ends if v]
    pt = 2.0 * 72 / (tmax + 0.5)          # about this many points per unit of speed-up on this axis
    shift = {i: 0.0 for i, _ in ends}
    if len(ends) == 2 and abs(ends[1][1] - ends[0][1]) * pt < 9:
        gap = (9 - abs(ends[1][1] - ends[0][1]) * pt) / 2
        hi, lo = (ends[1][0], ends[0][0]) if ends[1][1] >= ends[0][1] else (ends[0][0], ends[1][0])
        shift[hi], shift[lo] = gap, -gap
    for i, v in ends:
        ax.annotate(f"{v:.2f}x", (tmax, v), xytext=(6, shift[i]), textcoords="offset points", va="center", fontsize=7,
                    color=ramp[i] if i == len(sizes) - 1 else MUTED, path_effects=halo())
    ax.set_xticks(ts)
    ax.set_xlim(0.5, tmax + max(1.2, tmax * 0.16))
    ax.set_ylim(0, tmax + 0.5)
    ax.set_yticks(range(0, tmax + 1, 2 if tmax > 4 else 1))
    ax.set_xlabel("Threads (p)")
    ax.set_ylabel("Speed-up over sequential (x)")
    ax.legend(loc="upper left", fontsize=6.8)
    save(fig, plt, out_dir, "fig-s3-strong-speedup", figs)


def fig_efficiency(m, plt, out_dir, figs):
    d, dv = m["data"], m["derived"]
    ts = d["threads"]
    sizes = by_int(d["seq"])
    ramp = RAMP.get(m["arch_family"], RAMP["x86-64"])[-len(sizes):] if len(sizes) <= 4 else [ARCH_COL[m["arch_family"]]] * len(sizes)
    fig, ax = plt.subplots(figsize=(W, 2.45))
    ax.axhline(100, color=GREY, lw=1, ls=(0, (4, 3)), label="Ideal, 100%", zorder=1)
    for i, n in enumerate(sizes):
        pts = [(t, 100 * dv["efficiency"][n][str(t)]) for t in ts if dv["efficiency"][n].get(str(t))]
        if pts:
            ax.plot(*zip(*pts), color=ramp[i], marker=MARKERS[i % len(MARKERS)], lw=1.5, ms=3.6, label=f"N = {int(n):,}", zorder=3)
    tick_threads(ax, ts, log2=True)
    ax.set_ylim(0, max(112, max(y for ln in ax.get_lines() for y in ln.get_ydata()) * 1.06))
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
    ax.set_xlabel("Threads (p)")
    ax.set_ylabel("Efficiency, speed-up / p")
    ax.legend(loc="lower left", fontsize=6.8, ncol=2, columnspacing=1.2)
    save(fig, plt, out_dir, "fig-s3-efficiency", figs)


def fig_weak(machines, primary, plt, out_dir, figs):
    fig, ax = plt.subplots(figsize=(W, 2.55))
    ax.axhline(100, color=GREY, lw=1, ls=(0, (4, 3)), label="Ideal, 100%", zorder=1)
    others = [m for m in machines if m is not primary]
    # thin lines for the other machines: x86-64 light navy, Arm orange (dashed when the x64 binary was emulated)
    for kind, lab, col, ls in (("x86", "Other x86-64 machines", "#9AA6D2", "-"), ("arm", "Arm machines", ORANGE, "-"),
                               ("emu", "Arm, x64 binary emulated", ORANGE, (0, (3, 2)))):
        group = [m for m in others if {"x86": m["arch_family"] != "Arm", "arm": m["arch_family"] == "Arm" and not m["emulated"],
                                       "emu": m["arch_family"] == "Arm" and m["emulated"]}[kind]]
        for k, m in enumerate(group):
            pts = [(int(t), 100 * v["efficiency"]) for t, v in m["derived"]["weak"].items() if v["efficiency"]]
            if pts:
                ax.plot(*zip(*pts), color=col, lw=0.9, ls=ls, marker="o", ms=2.2, zorder=2, label=None if k else lab)
    w = primary["derived"]["weak"]
    pts = [(int(t), 100 * v["efficiency"]) for t, v in w.items() if v["efficiency"]]
    col = ARCH_COL.get(primary["arch_family"], NAVY)
    ax.plot(*zip(*pts), color=col, lw=1.8, marker="o", ms=4, zorder=4, label=primary["label"])
    for x, y in pts:   # below the point, clear of the dashed 100% line
        ax.annotate(f"{y:.0f}%", (x, y), xytext=(0, -12), textcoords="offset points", ha="center", fontsize=6.8,
                    color=col, zorder=5, path_effects=halo())
    ts = sorted({int(t) for m in machines for t in m["derived"]["weak"]})
    nn = {t: next(m["derived"]["weak"][str(t)]["n"] for m in machines if str(t) in m["derived"]["weak"]) for t in ts}
    tick_threads(ax, ts, [f"{t}\nN = {nn[t]:,}" for t in ts], log2=True)
    ax.tick_params(axis="x", labelsize=7)
    top = max([100] + [y for ln in ax.get_lines() for y in ln.get_ydata()])
    ax.set_ylim(0, max(112, top * 1.06))
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
    ax.set_xlabel("Threads p, with N = 1,000 x sqrt(p) bodies")
    ax.set_ylabel("Weak-scaling efficiency, T1 / Tp")
    hs, ls = ax.get_legend_handles_labels()
    order = sorted(range(len(ls)), key=lambda i: (ls[i] != "Ideal, 100%", ls[i] != primary["label"]))   # ideal, primary, others
    ax.legend([hs[i] for i in order], [ls[i] for i in order], loc="lower left", fontsize=6.8)
    save(fig, plt, out_dir, "fig-s3-weak", figs)


def fig_sync(m, plt, out_dir, figs):
    d = m["data"]
    s = d["sync"]
    t = str(max(d["threads"]))
    groups = [("body", f"Once per body\nN = {s['n_body']:,}, {d['steps']} steps"),
              ("pair", f"Once per pair\nN = {s['n_pair']:,}, {s['steps_pair']} steps")]
    methods = ["critical", "atomic", "lock", "reduction"]
    fig, ax = plt.subplots(figsize=(W, 2.6))
    wbar = 0.19
    vals = []
    for k, v in enumerate(methods):
        xs, ys = [], []
        for g, (key, _) in enumerate(groups):
            y = s.get(key, {}).get(v, {}).get(t)
            if y:
                xs.append(g + (k - 1.5) * wbar)
                ys.append(y)
        vals += ys
        ax.bar(xs, ys, width=wbar * 0.92, color=METHOD_COL[v], label=v.capitalize(), zorder=3)
        for x, y in zip(xs, ys):
            ax.annotate(ftime_short(y), (x, y), xytext=(0, 2), textcoords="offset points", ha="center", va="bottom",
                        fontsize=6, color=INK)
    ax.set_yscale("log")
    lo, hi = min(vals), max(vals)
    ax.set_ylim(lo / 3, hi * 4)
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:g}")
    ax.yaxis.set_minor_formatter(lambda v, _: "")
    ax.tick_params(axis="y", which="minor", length=0)
    ax.grid(True, axis="y", which="major", color=RULE_SOFT, lw=0.7)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([g[1] for g in groups])
    ax.tick_params(axis="x", length=0)
    ax.set_xlim(-0.55, len(groups) - 0.45)
    ax.set_ylabel(f"Time at {t} threads (s, log scale)")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=4, fontsize=7, handlelength=1.0, columnspacing=1.1)
    save(fig, plt, out_dir, "fig-s3-sync", figs)


def fig_false_sharing(m, plt, out_dir, figs):
    d = m["data"]
    ts = d["threads"]
    fs = d["fs"]
    slots = [(t, fs["slots"].get(str(t))) for t in ts if fs["slots"].get(str(t))]
    pad = [(t, fs["padded"].get(str(t))) for t in ts if fs["padded"].get(str(t))]
    fig, ax = plt.subplots(figsize=(W, 2.45))
    ax.plot(*zip(*slots), color=NAVY, marker="s", lw=1.6, ms=3.8, label="Side by side (slots): sums share a cache line", zorder=3)
    ax.plot(*zip(*pad), color=TEAL, marker="o", lw=1.6, ms=3.8, label="Padded: each sum on its own cache line", zorder=3)
    tmax = max(ts)
    a, b = fs["slots"].get(str(tmax)), fs["padded"].get(str(tmax))
    if a and b:   # a thin bracket between the two points at the most threads, the ratio to its left
        ax.plot([tmax, tmax], [b * 1.12, a * 0.95], color=MUTED, lw=0.8, ls=(0, (1, 1.5)), zorder=2)
        ax.annotate(f"{a / b:.1f}x slower\nthan padded", (tmax, (a + b) / 2), xytext=(-6, 0), textcoords="offset points",
                    ha="right", va="center", fontsize=6.8, color=NAVY, linespacing=1.15, path_effects=halo())
    tick_threads(ax, ts)
    top = max(v for _, v in slots + pad)
    ax.set_ylim(0, top * 1.18)
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.2f}")
    ax.set_xlabel("Threads (p)")
    ax.set_ylabel(f"Time, N = {FS_N:,}, {d['steps']} steps (s)")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=6.8)
    save(fig, plt, out_dir, "fig-s3-false-sharing", figs)


def fig_schedules(m, plt, out_dir, figs):
    from matplotlib.lines import Line2D
    d = m["data"]
    sc = d["sched"]
    t = str(max(d["threads"]))
    fig, ax = plt.subplots(figsize=(W, 2.6))
    wbar = 0.38
    top = 0
    for k, (loop, name, col, tcol) in enumerate((("full", "Full loop: every body sums over all N", "#B5BEDF", MUTED),
                                                 ("tri", "Triangular (Newton) loop: pairs j > i only", NAVY, INK))):
        xs, ys, imb = [], [], []
        for i, (s, _) in enumerate(SCHEDULES):
            v = sc.get(loop, {}).get(s, {}).get(t)
            if v:
                xs.append(i + (k - 0.5) * wbar)
                ys.append(v[0] * 1000)
                imb.append(v[1])
        top = max([top] + ys)
        ax.bar(xs, ys, width=wbar * 0.94, color=col, label=name, zorder=3)
        for x, y, b in zip(xs, ys, imb):
            ax.annotate(f"{b:.2f}", (x, y), xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=6.5, color=tcol)
    ax.set_xticks(range(len(SCHEDULES)))
    ax.set_xticklabels([n for _, n in SCHEDULES])
    ax.tick_params(axis="x", length=0)
    ax.set_ylim(0, top * 1.16)
    ax.set_xlabel(f"OpenMP schedule (N = {sc['n']:,}, {sc['evals']} force evaluations)")
    ax.set_ylabel(f"Time at {t} threads (ms)")
    handles, labels = ax.get_legend_handles_labels()
    handles.append(Line2D([], [], color="none"))
    labels.append("Numbers on the bars: imbalance, slowest thread / mean thread")
    ax.legend(handles, labels, loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=6.8, handlelength=1.0)
    save(fig, plt, out_dir, "fig-s3-schedules", figs)


def arch_legend(rows):
    from matplotlib.patches import Patch
    hs = []
    for fam in ("x86-64", "Arm"):
        if any(r["arch_family"] == fam and not r["emulated"] for r in rows):
            hs.append(Patch(facecolor=ARCH_COL[fam], label=fam))
    if any(r["emulated"] for r in rows):
        hs.append(Patch(facecolor="white", edgecolor=ORANGE, hatch="/////", label="Arm, x64 emulated"))
    if any(r["arch_family"] == "unknown" for r in rows):
        hs.append(Patch(facecolor=MUTED, label="unknown"))
    return hs


def hbar(ax, ys, vals, rows, fmt_label, xmax_pad=1.42):
    for y, v, r in zip(ys, vals, rows):
        if v is None:
            continue
        if r["emulated"]:
            ax.barh(y, v, height=0.62, color="white", edgecolor=ORANGE, hatch="/////", lw=0.8, zorder=3)
        else:
            ax.barh(y, v, height=0.62, color=ARCH_COL[r["arch_family"]], zorder=3)
        ax.annotate(fmt_label(v, r), (v, y), xytext=(3, 0), textcoords="offset points", va="center", fontsize=6.5, color=INK)
    ax.set_xlim(0, max(v for v in vals if v is not None) * xmax_pad)
    ax.grid(False)
    ax.tick_params(axis="y", length=0)
    ax.tick_params(axis="x", labelsize=6.8)


def fig_machines(cross, plt, out_dir, figs):
    rows = sorted([r for r in cross if r["seq_s"]], key=lambda r: r["seq_s"], reverse=True)   # fastest at the top
    if not rows:
        return
    n = rows[0]["n"]
    fig, (a1, a2) = plt.subplots(1, 2, sharey=True, figsize=(W - 0.55, 0.95 + 0.24 * len(rows)),   # the labels add about 0.7 in on the left
                                 gridspec_kw={"wspace": 0.12})
    ys = list(range(len(rows)))
    hbar(a1, ys, [r["seq_s"] for r in rows], rows, lambda v, r: f"{v:.2f} s")
    hbar(a2, ys, [r["speedup"] for r in rows], rows, lambda v, r: f"{v:.2f}x ({r['threads']})", xmax_pad=1.6)
    a1.set_yticks(ys)
    a1.set_yticklabels([r["label"] for r in rows], fontsize=7)
    a1.set_ylim(-0.6, len(rows) - 0.4)
    a1.set_xlabel(f"Sequential time (s)\nN = {n:,}, 1 thread", fontsize=7)
    a2.set_xlabel("Speed-up (x)\n(threads used)", fontsize=7)
    a2.spines["left"].set_visible(False)
    a1.xaxis.set_major_locator(plt.MaxNLocator(3))
    a2.xaxis.set_major_locator(plt.MaxNLocator(3))
    hs = arch_legend(rows)
    a1.legend(handles=hs, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(hs), fontsize=6.8, handlelength=1.0,
              columnspacing=1.0, handletextpad=0.4)
    save(fig, plt, out_dir, "fig-s3-machines", figs)


def fig_cost(machines, plt, out_dir, figs):
    rows = [dict(r=m, **m["derived"]["cost"]) for m in machines if m["derived"]["cost"]]
    if not rows:
        return False
    rows.sort(key=lambda c: c["usd_per_run"], reverse=True)   # cheapest at the top
    meta = [{"arch_family": c["r"]["arch_family"], "emulated": c["r"]["emulated"]} for c in rows]
    fig, (a1, a2) = plt.subplots(1, 2, sharey=True, figsize=(W - 0.5, 0.95 + 0.26 * len(rows)), gridspec_kw={"wspace": 0.12})
    ys = list(range(len(rows)))
    hbar(a1, ys, [c["usd_per_1000_runs"] * 100 for c in rows], meta, lambda v, r: f"{v:.2f}", xmax_pad=1.45)
    hbar(a2, ys, [(c["usd_kit"] or 0) * 100 for c in rows], meta, lambda v, r: f"{v:.2f}", xmax_pad=1.45)
    a1.set_yticks(ys)
    a1.set_yticklabels([c["r"]["label"] for c in rows], fontsize=7)
    a1.set_ylim(-0.6, len(rows) - 0.4)
    n = rows[0]["n"]
    a1.set_xlabel(f"US cents per 1,000 runs\nN = {int(n):,}, best threads", fontsize=7)
    a2.set_xlabel("US cents per kit run\nall five experiments", fontsize=7)
    a2.spines["left"].set_visible(False)
    a1.xaxis.set_major_locator(plt.MaxNLocator(3))
    a2.xaxis.set_major_locator(plt.MaxNLocator(3))
    hs = arch_legend(meta)
    a1.legend(handles=hs, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(hs), fontsize=6.8, handlelength=1.0,
              columnspacing=1.0, handletextpad=0.4)
    save(fig, plt, out_dir, "fig-s3-cost", figs)
    return True


# ---------- text outputs ----------
FIG_TEXT = {
    "fig-s3-strong-speedup": "primary machine: speed-up of the reduction version against threads for each N; ideal S = p "
                             "dashed, Amdahl bound for f = 0.15% dotted",
    "fig-s3-efficiency": "primary machine: efficiency (speed-up / threads) for each N",
    "fig-s3-weak": "weak scaling: T1 / Tp with N = 1,000 x sqrt(p); primary machine with value labels, other machines thin",
    "fig-s3-sync": "primary machine at its most threads: critical, atomic, lock and reduction, once per body and once per "
                   "pair (log scale)",
    "fig-s3-false-sharing": "primary machine: per-thread sums side by side (slots) against padded, time against threads",
    "fig-s3-schedules": "primary machine at its most threads: four schedules on the full and the triangular loop, "
                        "imbalance on the bars",
    "fig-s3-machines": "every machine at the largest N: sequential time and speed-up at its most threads, x86-64 navy, Arm orange",
    "fig-s3-cost": "machines with a price per hour: cost of 1,000 runs at N = 8,000 and of one whole kit run",
}


def write_md(path, machines, primary, cross, chk, missing, ignored, figs, now):
    L = []
    fam = {f: sum(1 for m in machines if m["arch_family"] == f) for f in ("x86-64", "Arm", "unknown")}
    L += ["# Stage 3 results (generated)", "",
          f"Generated {now} by `03-Project-Code/nbody-cpp/tools/s3_results.py` from {len(machines)} machine(s): "
          f"{fam['x86-64']} x86-64, {fam['Arm']} Arm" + (f", {fam['unknown']} unknown" if fam["unknown"] else "") + ". "
          f"Primary machine (the detailed figures): **{primary['label']}**. Kit settings: {FULL['steps']} steps, median "
          f"of {FULL['reps']} runs, every result checked against the sequential result (relative tolerance 1e-9). "
          "Do not edit this file: add or fix the input files and run the script again.", ""]
    if primary["draft"]:
        L += [f"**First run:** the primary machine's numbers come from a draft run ({primary['started'][:16]}, other programs "
              "open). They are replaced when the clean runs are in.", ""]
    if missing:
        L += [f"**TO COMPLETE:** results from {len(missing)} member(s): {', '.join(missing)} (S3-12, everyone runs the kit "
              "once and pastes the summary on the hub, Tue 8 Dec 10 pm; then fetch_s3_inputs.py and this script).", ""]

    L += ["## Machines", ""]
    body = []
    for m in machines:
        run = (m["started"] or m["time"])[:16] + (", first run (draft)" if m["draft"] else "")
        body.append([m["no"] if m["no"] < 90 else "", m["label"], m["member"], m["cpu"] or "?",
                     m["arch_family"] + (" (emulated)" if m["emulated"] else ""), f"{m['cores'] or '?'} / {m['threads'] or '?'}",
                     m["os"] or "?", m["compiler"] or "?", ", ".join(map(str, m["threads_tested"])),
                     f"{m['pph']:.3f}" if m["pph"] else "-", m["minutes"] if m["minutes"] is not None else "?",
                     ("yes" if m["ok"] else "NO") + f" ({m['data'].get('checked', '?')})", run, m["source"]])
    L += [md_table(["No.", "Machine", "Member", "CPU", "Arch.", "Cores / threads", "OS", "Compiler", "Threads tested",
                    "USD per hour", "Minutes", "All correct (results)", "Run", "Source"], body, text_cols=14), ""]

    L += ["## Strong scaling: reduction version against the sequential build", "",
          "Speed-up S = sequential time / parallel time; efficiency E = S / p; Karp-Flatt serial fraction "
          "e = (1/S - 1/p) / (1 - 1/p), the share of the work that behaves as if it were sequential (it includes every "
          "parallel overhead, so it is larger than the 0.15% that is really sequential). "
          f"Amdahl bound for f = {AMDAHL_F * 100:.2f}%: " +
          ", ".join(f"{amdahl(p):.2f}x on {p}" for p in (2, 4, 8)) + ".", ""]
    for m in machines:
        d, dv = m["data"], m["derived"]
        th = [str(t) for t in d["threads"]]
        sizes = by_int(d["seq"])
        L += [f"### {m['label']}" + (" (primary)" if m is primary else ""), "",
              f"Time in seconds, median of {d.get('reps')} runs of {d.get('steps')} steps:", "",
              md_table(["N", "Sequential"] + [f"{t} thr" for t in th],
                       [[f"{int(n):,}", fsec(d["seq"][n])] + [fsec(d["red"][n].get(t)) for t in th] for n in sizes]), "",
              "Speed-up (efficiency):", "",
              md_table(["N"] + [f"{t} thr" for t in th],
                       [[f"{int(n):,}"] + [f"{fx(dv['speedup'][n][t])} ({fpct(dv['efficiency'][n][t])})"
                                          if dv["speedup"][n][t] else "-" for t in th] for n in sizes]), ""]
        kth = [t for t in th if int(t) > 1]
        if kth:
            L += ["Karp-Flatt serial fraction e:", "",
                  md_table(["N"] + [f"{t} thr" for t in kth],
                           [[f"{int(n):,}"] + [fpct(dv["karp_flatt"][n][t], 1) for t in kth] for n in sizes]), ""]
        L += ["Spread of the 7 runs (interquartile range / median):", "",
              md_table(["N"] + [f"{t} thr" for t in th],
                       [[f"{int(n):,}"] + [("-" if d["spread"].get(n, {}).get(t) is None else
                                            f"{d['spread'][n][t]:.1f}%" + (" (!)" if d["spread"][n][t] > SPREAD_LIMIT else ""))
                                           for t in th] for n in sizes]), ""]

    L += ["## Weak scaling: N = 1,000 x sqrt(p), the same work per thread", "",
          "Efficiency = time on 1 thread / time on p threads (100% = the time stays flat).", ""]
    allt = sorted({int(t) for m in machines for t in m["derived"]["weak"]})
    nby = {t: next((m["derived"]["weak"][str(t)]["n"] for m in machines if str(t) in m["derived"]["weak"]), "?") for t in allt}
    L += [md_table(["Machine"] + [f"{t} thr (N = {nby[t]:,})" for t in allt],
                   [[m["label"]] + [(f"{fsec(w['seconds'])} s ({fpct(w['efficiency'])})" if (w := m["derived"]["weak"].get(str(t)))
                                     and w["seconds"] else "-") for t in allt] for m in machines]), ""]

    L += ["## Synchronisation methods", ""]
    p = primary
    d = p["data"]
    th = [str(t) for t in d["threads"]]
    s = d["sync"]
    for g, title, ms in (("body", f"once per body (N = {s['n_body']:,}, {d['steps']} steps)", ("critical", "atomic", "lock", "reduction")),
                         ("pair", f"once per pair (N = {s['n_pair']:,}, {s['steps_pair']} steps)", ("reduction", "atomic", "critical", "lock"))):
        L += [f"{p['label']}, {title}: time in seconds (times the reduction time)", "",
              md_table(["Method"] + [f"{t} thr" for t in th],
                       [[v] + [(f"{fsec(s[g][v].get(t))} ({fx(p['derived']['sync'][g + '_vs_reduction'][v].get(t))})"
                                if s[g][v].get(t) else "-") for t in th] for v in ms]), ""]
    L += ["Every machine at its most threads (time in seconds, times the reduction time):", ""]
    body = []
    for m in machines:
        t = m["derived"]["t_max"]
        sy, rv = m["data"]["sync"], m["derived"]["sync"]
        body.append([m["label"], t] + [f"{fsec(sy['body'][v].get(t))} ({fx(rv['body_vs_reduction'][v].get(t))})"
                                       for v in ("critical", "atomic", "lock")] + [fsec(sy["body"]["reduction"].get(t))]
                    + [f"{fsec(sy['pair'][v].get(t))} ({fx(rv['pair_vs_reduction'][v].get(t), 0)})" for v in ("critical", "atomic", "lock")]
                    + [fsec(sy["pair"]["reduction"].get(t))])
    L += [md_table(["Machine", "Threads", "Body: critical", "Body: atomic", "Body: lock", "Body: reduction",
                    "Pair: critical", "Pair: atomic", "Pair: lock", "Pair: reduction"], body), ""]

    L += ["## The race: unprotected version at the most threads", "",
          md_table(["Machine", "Threads", "Wrong / runs, per pair", "Largest error, per pair", "Wrong / runs, per body",
                    "Largest error, per body"],
                   [[m["label"], m["derived"]["t_max"]] + sum(([f"{r.get('wrong', 0)} / {r.get('runs', 0)}", fpct(r.get("max_err"), 1)]
                                                              for r in (m["data"]["race"].get(g, {}) for g in ("pair", "body"))), [])
                    for m in machines]), "",
          "The race is expected: a wrong total in every run, close to 1 - 1/p of the right value (the compiler keeps the total "
          "in a register, so each thread overwrites the others' work).", ""]

    L += [f"## False sharing (N = {FS_N:,}, per-thread sums written inside the pair loop)", ""]
    allt = sorted({t for m in machines for t in m["data"]["threads"]})
    L += [md_table(["Machine"] + [f"{t} thr: slots / padded" for t in allt],
                   [[m["label"]] + [(f"{fsec(m['data']['fs']['slots'].get(str(t)))} / {fsec(m['data']['fs']['padded'].get(str(t)))} s "
                                     f"= {fx(m['derived']['false_sharing']['slots_vs_padded'].get(str(t)), 1)}")
                                    if m["data"]["fs"]["slots"].get(str(t)) else "-" for t in allt] for m in machines]), ""]

    sc = d["sched"]
    L += [f"## Loop schedules (N = {sc['n']:,}, {sc['evals']} force evaluations per run)", "",
          f"Time in milliseconds (imbalance = slowest thread / mean thread; 1.00 = perfectly balanced). Sequential "
          f"reference on {p['label']}: {sc['seq'] * 1000:.1f} ms.", ""]
    for loop, name in (("full", "full loop"), ("tri", "triangular (Newton) loop")):
        L += [f"{p['label']}, {name}:", "",
              md_table(["Schedule"] + [f"{t} thr" for t in th],
                       [[nm] + [(f"{v[0] * 1000:.1f} ({v[1]:.2f})" if (v := sc.get(loop, {}).get(s_, {}).get(t)) else "-")
                                for t in th] for s_, nm in SCHEDULES]), ""]
    body = []
    for m in machines:
        t = m["derived"]["t_max"]
        for loop, name in (("full", "full"), ("tri", "triangular")):
            body.append([m["label"], t, name] + [(f"{v[0] * 1000:.1f} ({v[1]:.2f})" if (v := m["data"]["sched"].get(loop, {}).get(s_, {}).get(t)) else "-")
                                                 for s_, _ in SCHEDULES])
    L += ["Every machine at its most threads, time in ms (imbalance):", "",
          md_table(["Machine", "Threads", "Loop"] + [nm for _, nm in SCHEDULES], body, text_cols=3), ""]

    n_all = sorted({r["n"] for r in cross})
    L += [f"## Across machines at N = {', '.join(f'{n:,}' for n in n_all)} and the most threads", "",
          md_table(["Machine", "Arch.", "Sequential (s)", "Threads", "Parallel (s)", "Speed-up", "Efficiency",
                    "Fastest (threads: s)", f"Sequential vs {primary['label']}"],
                   [[r["label"], r["arch_family"] + (" (emulated)" if r["emulated"] else ""), fsec(r["seq_s"]), r["threads"],
                     fsec(r["par_s"]), fx(r["speedup"]), fpct(r["efficiency"]), f"{r['best_threads']}: {fsec(r['best_s'])}",
                     fx(r["seq_vs_primary"])] for r in cross], text_cols=2), "",
          "Sequential vs primary above 1.00x means that machine's single core is slower than the primary's.", ""]

    L += ["## Cost per run (machines with a price per hour)", ""]
    priced = [m for m in machines if m["derived"]["cost"]]
    if priced:
        L += ["Cost = time x price per hour / 3600. A cloud VM is billed for every second it is allocated, so the whole kit "
              "(wall-clock minutes) is the honest cost of a session; one N = 8,000 run is the cost of the kernel itself.", "",
              md_table(["Machine", "Arch.", "USD per hour", "Fastest N = 8,000 run (threads: s)", "USD per run",
                        "USD per 1,000 runs", "Sequential run USD", "Whole kit (min)", "Whole kit USD"],
                       [[m["label"], m["arch_family"], f"{c['usd_per_hour']:.4f}", f"{c['best_threads']}: {fsec(c['best_seconds'])}",
                         f"{c['usd_per_run']:.8f}", f"{c['usd_per_1000_runs']:.5f}",
                         f"{c['usd_per_sequential_run']:.8f}" if c["usd_per_sequential_run"] else "-",
                         c["kit_minutes"] if c["kit_minutes"] is not None else "?",
                         f"{c['usd_kit']:.4f}" if c["usd_kit"] is not None else "-"]
                        for m in priced for c in [m["derived"]["cost"]]], text_cols=2), ""]
    else:
        L += ["**TO COMPLETE:** no machine has a price per hour yet. The Azure runs (S3-04, Hassan and Mahmoud) give it with "
              "`--price-per-hour`; then this table and fig-s3-cost appear.", ""]

    L += ["## Figures", "", "In `figures/`, each as PNG (300 dpi) and SVG. No titles inside the figures: the captions are in the paper.", ""]
    L += [f"- `{f}.png`: {FIG_TEXT.get(f, '')}" for f in figs]
    if "fig-s3-cost" not in figs:
        L.append("- `fig-s3-cost.png`: not drawn, no machine has a price per hour yet")
    L += ["", "## Checks", ""]
    L += [f"- {c}" for c in chk] or ["- No problems found."]
    L += ["", "## Members without a result yet", "", ", ".join(missing) if missing else "None: every member is in."]
    L += ["", "## Files used", ""] + [f"- `{m['source']}` ({m['kind']}): {m['label']}" for m in machines]
    if ignored:
        L += ["", "## Files ignored", ""] + [f"- {i}" for i in ignored]
    text = "\n".join(L) + "\n"
    bad = re.findall(DASHES, text)
    if bad:
        raise SystemExit(f"internal: the report would contain {len(bad)} dash or dot characters")
    path.write_text(text, encoding="utf-8")


def write_csv(path, machines):
    sizes = sorted({int(n) for m in machines for n in m["data"]["seq"]})
    allt = sorted({t for m in machines for t in m["data"]["threads"]})
    head = (["id", "member", "label", "cpu", "arch_family", "emulated", "physical_cores", "logical_cpus", "os", "compiler",
             "usd_per_hour", "minutes", "all_correct", "results_checked", "max_rel_error", "steps", "repeats", "threads_tested"]
            + [f"seq_s_n{n}" for n in sizes]
            + [f"red_s_n{n}_t{t}" for n in sizes for t in allt]
            + [f"speedup_n{sizes[-1]}_t{t}" for t in allt] + [f"efficiency_n{sizes[-1]}_t{t}" for t in allt]
            + [f"karp_flatt_n{sizes[-1]}_t{t}" for t in allt if t > 1]
            + [f"weak_eff_t{t}" for t in allt]
            + ["sync_t", "body_critical_s", "body_atomic_s", "body_lock_s", "body_reduction_s",
               "pair_critical_s", "pair_atomic_s", "pair_lock_s", "pair_reduction_s", "race_pair_wrong", "race_pair_runs",
               "race_pair_max_err", "fs_slots_s_tmax", "fs_padded_s_tmax", "fs_ratio_tmax",
               "tri_static_s_tmax", "tri_static_imbalance", "tri_dynamic16_s_tmax", "tri_dynamic16_imbalance",
               "full_static_s_tmax", "full_static_imbalance", "usd_per_run_n8000", "usd_kit", "source", "run"])
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(head)
        for m in machines:
            d, dv = m["data"], m["derived"]
            t = dv["t_max"]
            nb = str(sizes[-1])
            g = lambda x: "" if x is None else x
            sc = lambda loop, s: d["sched"].get(loop, {}).get(s, {}).get(t) or [None, None]
            cost = dv["cost"] or {}
            w.writerow([m["id"], m["member"], m["label"], m["cpu"], m["arch_family"], m["emulated"], g(m["cores"]), g(m["threads"]),
                        m["os"], m["compiler"], m["pph"], g(m["minutes"]), m["ok"], g(d.get("checked")), g(d.get("max_err")),
                        g(d.get("steps")), g(d.get("reps")), " ".join(map(str, m["threads_tested"]))]
                       + [g(d["seq"].get(str(n))) for n in sizes]
                       + [g(d["red"].get(str(n), {}).get(str(tt))) for n in sizes for tt in allt]
                       + [g(dv["speedup"].get(nb, {}).get(str(tt))) for tt in allt]
                       + [g(dv["efficiency"].get(nb, {}).get(str(tt))) for tt in allt]
                       + [g(dv["karp_flatt"].get(nb, {}).get(str(tt))) for tt in allt if tt > 1]
                       + [g((dv["weak"].get(str(tt)) or {}).get("efficiency")) for tt in allt]
                       + [t] + [g(d["sync"]["body"][v].get(t)) for v in ("critical", "atomic", "lock", "reduction")]
                       + [g(d["sync"]["pair"][v].get(t)) for v in ("critical", "atomic", "lock", "reduction")]
                       + [d["race"]["pair"]["wrong"], d["race"]["pair"]["runs"], d["race"]["pair"]["max_err"],
                          g(d["fs"]["slots"].get(t)), g(d["fs"]["padded"].get(t)), g(dv["false_sharing"]["slots_vs_padded"].get(t))]
                       + [g(sc("tri", "static")[0]), g(sc("tri", "static")[1]), g(sc("tri", "dynamic16")[0]),
                          g(sc("tri", "dynamic16")[1]), g(sc("full", "static")[0]), g(sc("full", "static")[1])]
                       + [g(cost.get("usd_per_run")), g(cost.get("usd_kit")), m["source"], m["started"] or m["time"]])


def write_json(path, machines, primary, cross, chk, missing, ignored, figs, now, out_dir):
    keep = ("id", "member", "member_full", "label", "cpu", "cpu_short", "arch_family", "emulated", "arch", "cores", "threads",
            "threads_tested", "os", "compiler", "pph", "minutes", "ok", "draft", "cloud", "started", "time", "source", "kind")
    data = {
        "generated": now, "tool": "03-Project-Code/nbody-cpp/tools/s3_results.py",
        "kit": {"steps": FULL["steps"], "repeats": FULL["reps"], "tolerance": 1e-9, "fs_n": FS_N},
        "primary": primary["id"],
        "machines": [{**{k: m[k] for k in keep}, "data": m["data"]} for m in machines],
        "derived": {"amdahl": {"f": AMDAHL_F, "bound": {str(p): round(amdahl(p), 4) for p in (1, 2, 4, 8)}},
                    "per_machine": {m["id"]: m["derived"] for m in machines}, "cross": cross},
        "checks": chk, "missing": missing, "ignored": ignored,
        "figures": {f: {"png": str((out_dir / "figures" / f"{f}.png").resolve()), "svg": str((out_dir / "figures" / f"{f}.svg").resolve()),
                        "shows": FIG_TEXT.get(f, "")} for f in figs},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--in", dest="in_dirs", action="append", help="folder with kit results (folders, .zip, .tar.gz); "
                    "repeat for more folders (default: 2-Benchmark-Results/raw)")
    ap.add_argument("--hub-dir", help="folder with pasted summaries (*.txt) (default: 2-Benchmark-Results/hub)")
    ap.add_argument("--out", default=str(RESULTS), help="where the tables and figures go (default: 2-Benchmark-Results)")
    ap.add_argument("--primary", help="machine id, label or member first name for the detailed figures (default: the leader's)")
    a = ap.parse_args()
    in_dirs = [pathlib.Path(p) for p in (a.in_dirs or [str(RESULTS / "raw")])]
    hub_dir = pathlib.Path(a.hub_dir) if a.hub_dir else RESULTS / "hub"
    out_dir = pathlib.Path(a.out)
    team = load_team()
    machines, ignored, used = collect(in_dirs, hub_dir, team)
    if not machines:
        raise SystemExit("No S3 kit results found in " + ", ".join(map(str, in_dirs)) + f" or {hub_dir}. Put each member's "
                         "results folder (or zip) in raw/, or fetch the hub summaries into hub/, then run this again.")
    for m in machines:
        m["derived"] = derive(m)
    primary = pick_primary(machines, team, a.primary)
    cross = cross_table(machines, primary)
    chk, missing = checks(machines, primary, team, ignored)
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")

    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    plt = setup_matplotlib()
    figs = []
    fig_strong(primary, plt, fig_dir, figs)
    fig_efficiency(primary, plt, fig_dir, figs)
    fig_weak(machines, primary, plt, fig_dir, figs)
    fig_sync(primary, plt, fig_dir, figs)
    fig_false_sharing(primary, plt, fig_dir, figs)
    fig_schedules(primary, plt, fig_dir, figs)
    fig_machines(cross, plt, fig_dir, figs)
    if not fig_cost(machines, plt, fig_dir, figs):
        for ext in ("png", "svg"):   # an old cost figure would no longer match the data
            (fig_dir / f"fig-s3-cost.{ext}").unlink(missing_ok=True)

    write_md(out_dir / "S3-results.md", machines, primary, cross, chk, missing, ignored, figs, now)
    write_csv(out_dir / "S3-results.csv", machines)
    write_json(out_dir / "S3-results.json", machines, primary, cross, chk, missing, ignored, figs, now, out_dir)

    print(f"{len(machines)} machine(s): " + ", ".join(f"{m['label']} [{m['arch_family']}]" for m in machines))
    print(f"primary: {primary['label']} ({primary['id']})")
    print(f"ignored: {len(ignored)}" + "".join(f"\n  - {i}" for i in ignored))
    print(f"missing members: {', '.join(missing) if missing else 'nobody'}")
    print(f"{len(chk)} check(s): see S3-results.md" + "".join(f"\n  - {re.sub(r'[*]', '', c)[:150]}" for c in chk[:10]))
    print(f"wrote S3-results.md, S3-results.csv, S3-results.json and {len(figs)} figures (PNG + SVG) in {out_dir}")


if __name__ == "__main__":
    main()
