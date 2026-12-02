# File: eval/run_realdata.py
# Version: 0.1.0
# Last modified: 2026-12-02 (Track B)
# Change: End-to-end check on real public reads: GEO notes + ENA read subsamples through seqseec run.
"""Run SeqSeec end to end on real public data and record the results.

Each case pairs a held-out test note (the sample's real GEO library description,
from eval/cases_heldout.jsonl) with the first 200,000 read pairs of the same
sample's sequencing run from ENA. The full pipeline runs: step 1 and 3 with the
LLM, step 4 with how_are_we_stranded_here on the reads, steps 5-6 reconcile.

What is compared, per case:
  expected   orientation from the kit's vendor documents (the test label)
  documents  what SeqSeec's steps 2-3 concluded from the notes
  reads      what the local read check called
  state      the reconcile result (CONCORDANT, CONFLICT, ...)

Inputs (not in git; see data/README.txt written by the download step):
  data/ref/Homo_sapiens.GRCh38.cdna.all.fa, data/ref/Homo_sapiens.GRCh38.116.gtf
  data/reads/<case>_<run>_{1,2}.fq.gz

Usage (repo root; needs DEEPSEEK_API_KEY and the seqseec-tools conda env):
  python eval/run_realdata.py [--llm api|local|none] [--note "..."]
Writes eval/results/realdata_<date>_<commit>.{json,md}; never overwrites.
"""
import argparse
import datetime
import glob
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from seqseec.llm import get_config  # noqa: E402
from seqseec.pipeline import run_pipeline  # noqa: E402

DATA = os.path.join(ROOT, "data")
GTF = os.path.join(DATA, "ref", "Homo_sapiens.GRCh38.116.gtf")
TRANSCRIPTS = os.path.join(DATA, "ref", "Homo_sapiens.GRCh38.cdna.all.fa")
INDEX_NAME = "grch38_ensembl116"   # cached in ~/.cache/seqseec/kallisto/
NREADS = 200000

# case id -> SRA/ENA run accession (the GEO sample in the test case)
RUNS = {"R05": "SRR37034860", "R10": "SRR10267214", "R06": "SRR29070595", "R04": "SRR41262563"}


def load_cases():
    cases = {}
    with open(os.path.join(ROOT, "eval", "cases_heldout.jsonl"), encoding="utf8") as f:
        for line in f:
            c = json.loads(line)
            if c["id"] in RUNS:
                cases[c["id"]] = c
    return cases


def run_case(case, run, llm, config, audit_dir):
    r1 = os.path.join(DATA, "reads", f"{case['id']}_{run}_1.fq.gz")
    r2 = os.path.join(DATA, "reads", f"{case['id']}_{run}_2.fq.gz")
    report = run_pipeline({"notes": case["notes"], "llm": llm, "llm_config": config,
                           "r1": r1, "r2": r2, "gtf": GTF, "transcripts": TRANSCRIPTS,
                           "index_name": INDEX_NAME, "nreads": NREADS, "audit_dir": audit_dir})
    look, dc, res = report["steps"]["lookup"], report["steps"]["datacheck"], report["result"]
    data = dc.get("result") or {}
    return {
        "id": case["id"], "accession": case["accession"], "run": run, "category": case["category"],
        "expected": case["expected_document"], "expected_kit_id": case["expected_kit_id"],
        "documents": look.get("document_orientation"), "kit_id": look.get("kit_id"),
        "reads": data.get("call"), "layout": data.get("layout"),
        "forward_share": data.get("forward_share"), "reverse_share": data.get("reverse_share"),
        "failed_fraction": data.get("failed_fraction"),
        "state": res["state"], "orientation_used": res["orientation"],
        "reads_match_expected": data.get("call") == case["expected_document"],
        "documents_match_expected": look.get("document_orientation") == case["expected_document"],
        "errors": report["errors"], "report": report,
    }


def markdown(meta, rows):
    lines = [f"# Real-data check ({meta['date']}, commit `{meta['commit']}`)", "",
             f"- LLM: {meta['llm']} {meta.get('model') or ''}; reads: first {NREADS:,} pairs per run from ENA; "
             f"reference: Ensembl GRCh38 release 116 cDNA + GTF.",
             f"- Note: {meta['note']}" if meta.get("note") else "", "",
             "| Case | Run | Kit (from notes) | Expected | Documents | Reads (fwd / rev share) | State |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        share = (f"{r['reads']} ({r['forward_share']:.2f} / {r['reverse_share']:.2f})"
                 if r["forward_share"] is not None else str(r["reads"]))
        lines.append(f"| {r['id']} | {r['run']} | {r['kit_id'] or '-'} | {r['expected']} | {r['documents']} | "
                     f"{share} | {r['state']} |")
    lines += ["", f"- Read call matches the vendor-documented orientation: "
                  f"{sum(r['reads_match_expected'] for r in rows)}/{len(rows)}",
              f"- Document answer matches: {sum(r['documents_match_expected'] for r in rows)}/{len(rows)}"]
    errs = [f"- {r['id']}: {e}" for r in rows for e in r["errors"]]
    if errs:
        lines += ["", "Errors:"] + errs
    return "\n".join(l for l in lines if l is not None) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", choices=("api", "local", "none"), default="api")
    ap.add_argument("--note", default="")
    ap.add_argument("--audit-dir", default="audit/realdata")
    args = ap.parse_args()
    for path in (GTF, TRANSCRIPTS):
        if not os.path.exists(path):
            sys.exit(f"missing {os.path.relpath(path, ROOT)}; run the download step first")
    config = get_config(mode=args.llm) if args.llm != "none" else None
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    meta = {"date": datetime.date.today().isoformat(), "commit": commit, "llm": args.llm,
            "model": (config or {}).get("model"), "note": args.note, "nreads": NREADS,
            "reference": "Ensembl GRCh38 release 116 (cdna.all + GTF)"}
    cases = load_cases()
    rows = []
    for cid, run in RUNS.items():
        print(f"running {cid} ({run}) ...", flush=True)
        rows.append(run_case(cases[cid], run, args.llm, config, args.audit_dir))
        r = rows[-1]
        print(f"  documents={r['documents']} reads={r['reads']} state={r['state']} errors={r['errors']}", flush=True)
    stem = os.path.join(ROOT, "eval", "results", f"realdata_{meta['date']}_{commit}")
    out, n = stem, 1
    while os.path.exists(out + ".json"):
        n += 1
        out = f"{stem}_run{n}"
    with open(out + ".json", "w", encoding="utf8") as f:
        json.dump({"meta": meta, "rows": rows}, f, indent=2, ensure_ascii=False)
    with open(out + ".md", "w", encoding="utf8") as f:
        f.write(markdown(meta, rows))
    print(markdown(meta, rows))
    print(f"Wrote {os.path.relpath(out, ROOT)}.json and .md")


if __name__ == "__main__":
    main()
