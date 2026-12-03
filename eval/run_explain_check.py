# File: eval/run_explain_check.py
# Version: 0.1.0
# Last modified: 2026-12-02 (Track B)
# Change: Live check of step 7 on 5 cases (2 real, 2 toy, 1 notes only); writes eval/results/explain_check_<date>_<commit>.json.
"""Run the full pipeline with the API on five cases and record what step 7 wrote.

Needs the DeepSeek key in .env, the real reference and reads under data/ (see
eval/run_realdata.py) and the toy files under tests/toy/out. Results are append-only.
"""
import datetime
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from seqseec.explain import PROMPT_ID  # noqa: E402
from seqseec.llm import get_config  # noqa: E402
from seqseec.pipeline import run_pipeline  # noqa: E402

T, D = "tests/toy/out", "data"


def runs():
    cases = {c["id"]: c for c in map(json.loads, open("eval/cases_heldout.jsonl"))}
    real = dict(gtf=f"{D}/ref/Homo_sapiens.GRCh38.116.gtf", transcripts=f"{D}/ref/Homo_sapiens.GRCh38.cdna.all.fa",
                index_name="grch38_ensembl116")
    toy = dict(gtf=f"{T}/annotation.gtf", transcripts=f"{T}/transcripts.fa", index_name="toy_seqseec-tools")
    return {
        "R05 real TruSeq": dict(notes=cases["R05"]["notes"], r1=f"{D}/reads/R05_SRR37034860_1.fq.gz",
                                r2=f"{D}/reads/R05_SRR37034860_2.fq.gz", **real),
        "R10 real KAPA (inferred)": dict(notes=cases["R10"]["notes"], r1=f"{D}/reads/R10_SRR10267214_1.fq.gz",
                                         r2=f"{D}/reads/R10_SRR10267214_2.fq.gz", **real),
        "Swapped R1/R2 (conflict)": dict(notes=open("demo/notes/neb_directional.txt").read(), r1=f"{T}/RF_R2.fq.gz",
                                         r2=f"{T}/RF_R1.fq.gz", **toy),
        "NEB family name (ambiguous)": dict(notes=open("demo/notes/neb_family.txt").read(), r1=f"{T}/FR_R1.fq.gz",
                                            **toy),
        "CORALL, no reads": dict(notes=open("demo/notes/corall.txt").read()),
    }


def main():
    cfg = get_config()
    rows = []
    for name, opts in runs().items():
        rep = run_pipeline({**opts, "llm": "api", "llm_config": cfg, "audit_dir": "audit/explain_check"})
        e = rep["steps"]["explain"]
        rows.append({"case": name, "state": rep["result"]["state"], "explain_status": e["status"],
                     "rejected": e.get("rejected"), "explanation": e.get("explanation"), "errors": rep["errors"]})
        print(f"\n===== {name}: state={rep['result']['state']} explain={e['status']} errors={rep['errors']}")
        x = e.get("explanation")
        if x:
            for k in ("headline", "what_the_reads_show", "what_it_means", "what_to_do"):
                print(f"  {k}: {x[k]}")
            print("  caveats:", x["caveats"])
        else:
            print("  rejected:", e.get("rejected"))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "seqseec", "prompts"], capture_output=True,
                                text=True).stdout.strip())
    today = str(datetime.date.today())
    out = f"eval/results/explain_check_{today}_{commit}.json"
    if os.path.exists(out):
        sys.exit(f"{out} exists; results are append-only")
    meta = {"date": today, "base_commit": commit, "uncommitted_changes": dirty, "model": cfg["model"],
            "prompt": PROMPT_ID}
    json.dump({"meta": meta, "rows": rows}, open(out, "w"), indent=2, ensure_ascii=False)
    print("\nwrote", out, "| ok:", sum(r["explain_status"] == "ok" for r in rows), "of", len(rows))


if __name__ == "__main__":
    main()
