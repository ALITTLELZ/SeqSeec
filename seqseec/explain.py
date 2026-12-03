# File: seqseec/explain.py
# Version: 0.2.0
# Last modified: 2026-12-02 (Track B)
# Change: Prompt explain_v2; state-specific caveats; a number followed by % is checked only as a percentage.
"""Step 7: explain the result to a reader who knows statistics but not wet-lab chemistry.

The LLM writes the explanation (prompt explain_v2) from evidence that earlier steps
already checked: the reconcile result, the step 3 inference, the read-check numbers
and the registry text for the kit. It never sees the notes again or the reads.

Code then checks the answer (interpret(); pure, testable without an LLM) and
withholds it if any check fails:
  * shape: every text field present and short; at most 5 caveats, 2-6 glossary terms;
  * orientations: the narrative may only name orientations that appear in the
    reconcile result or the inference (the glossary may define any term);
  * tool settings: any featureCounts -s, Salmon -l or HISAT2 --rna-strandness value
    must match the settings table exactly, and none may appear when there are no settings;
  * numbers: every percentage, 0.xx share or large count must come from the read check,
    or appear in the evidence the LLM was given (e.g. "NovaSeq 6000" in the notes fields,
    ">99 %" in a vendor quote, the tool's "over 90%" threshold).
Code also adds, rather than trusting the model to write, a caveat when the
settings are provisional or need review, and one when the kit evidence is inferred.
"""
import json
import re

from seqseec.extract import load_prompt
from seqseec.llm import DEFAULT_CALL_LOG, call_llm
from seqseec.payload import DEFAULT_AUDIT_LOG, build_payload
from seqseec.retrieve import chunk_for, load_registry

PROMPT_ID = "explain_v2"
EXPLAIN_MAX_TOKENS = 8000
TEXT_FIELDS = ("headline", "what_the_lab_did", "what_the_reads_show", "what_it_means", "what_to_do")
MAX_FIELD_CHARS = 700
INFERENCE_KEYS = ("document_orientation", "decision", "kit_id", "kit_name", "evidence_type",
                  "citation", "retrieval_method", "reason")

_ORIENT = [(re.compile(r"\bfr-firststrand\b", re.I), "RF"), (re.compile(r"\bfr-secondstrand\b", re.I), "FR"),
           (re.compile(r"\bRF\b"), "RF"), (re.compile(r"\bFR\b"), "FR"),
           (re.compile(r"\bunstranded\b|\bnon-stranded\b|\bfr-unstranded\b", re.I), "UNSTRANDED")]
_FC = re.compile(r"-s\s*([012])\b")
_SALMON = re.compile(r"-l\s+(ISF|ISR|IU|SF|SR|U)\b")
_HISAT = re.compile(r"--rna-strandness\s+(FR|RF|F|R)\b")
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_SHARE = re.compile(r"(?<![\d.])0\.\d+(?![\d%]|\s*%)")
_ANY_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_BIG = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?![\d,])|(?<![\w.,])\d{4,}(?![\w.,])")

PROVISIONAL_CAVEAT = "These settings are provisional: a person should review the conflict before using them."
UNVERIFIED_CAVEAT = ("These settings come from the documents only and are provisional: check the reads, or have a "
                     "person review, before using them.")
REVIEW_CAVEAT = "A person should review this result before the analysis goes ahead."
INFERRED_CAVEAT = ("The vendor does not state the read orientation directly; it was inferred from the kit's "
                   "chemistry.")


def _allowed_orientations(reconcile, inference):
    allowed = set()
    for v in (reconcile.get("orientation"), reconcile.get("document_orientation"), reconcile.get("data_call"),
              (inference or {}).get("document_orientation")):
        if v in ("FR", "RF", "UNSTRANDED"):
            allowed.add(v)
    for c in (inference or {}).get("candidates") or []:
        if c.get("orientation") in ("FR", "RF", "UNSTRANDED"):
            allowed.add(c["orientation"])
    return allowed


def _allowed_numbers(data_summary):
    """Return (shares, percentages, counts) the explanation may quote, from the read check."""
    shares, pcts, counts = set(), set(), set()
    for key in ("forward_share", "reverse_share", "forward_fraction", "reverse_fraction", "failed_fraction"):
        v = (data_summary or {}).get(key)
        if isinstance(v, (int, float)):
            shares.update(round(float(v), d) for d in (2, 3, 4))
            pcts.update({round(float(v) * 100), round(float(v) * 100, 1), round(float(v) * 100, 2)})
    n = (data_summary or {}).get("nreads_requested")
    if isinstance(n, int):
        counts.add(n)
    return shares, pcts, counts


def _setting(settings, tool):
    return ((settings or {}).get("tools") or {}).get(tool, {}).get("setting", "")


def _numbers_in(text):
    return {float(m.replace(",", "")) for m in _ANY_NUMBER.findall(text or "")}


def interpret(output, reconcile, inference=None, data_summary=None, evidence_text=""):
    """Check one LLM answer. Returns {"explanation": dict or None, "rejected": [reasons]}.

    evidence_text: everything else the LLM was given (fields, vendor chunks), as text;
    numbers that appear in it, or in the reconcile result and read check, may be quoted.
    """
    def reject(why):
        return {"explanation": None, "rejected": [why]}

    if not isinstance(output, dict):
        return reject("answer is not a JSON object")
    exp = {}
    for f in TEXT_FIELDS:
        v = output.get(f)
        if not isinstance(v, str) or not v.strip():
            return reject(f"missing text field: {f}")
        if len(v) > MAX_FIELD_CHARS:
            return reject(f"{f} is too long")
        exp[f] = v.strip()
    caveats = output.get("caveats") or []
    glossary = output.get("glossary") or []
    if not isinstance(caveats, list) or len(caveats) > 5 or not all(isinstance(c, str) and c.strip() for c in caveats):
        return reject("caveats must be a list of at most 5 short texts")
    if (not isinstance(glossary, list) or not 2 <= len(glossary) <= 6
            or not all(isinstance(g, dict) and isinstance(g.get("term"), str) and isinstance(g.get("meaning"), str)
                       for g in glossary)):
        return reject("glossary must hold 2 to 6 {term, meaning} entries")
    exp["caveats"] = [c.strip()[:MAX_FIELD_CHARS] for c in caveats]
    exp["glossary"] = [{"term": g["term"].strip()[:80], "meaning": g["meaning"].strip()[:MAX_FIELD_CHARS]}
                       for g in glossary]

    narrative = " ".join([exp[f] for f in TEXT_FIELDS] + exp["caveats"])
    allowed = _allowed_orientations(reconcile, inference)
    named = {label for pat, label in _ORIENT if pat.search(narrative)}
    if named - allowed:
        return reject(f"names an orientation not in the result: {sorted(named - allowed)}")

    settings = reconcile.get("settings")
    for pat, tool, prefix in ((_FC, "featureCounts", "-s "), (_SALMON, "Salmon", "-l "),
                              (_HISAT, "HISAT2", "--rna-strandness ")):
        for value in pat.findall(narrative):
            if not settings:
                return reject("gives a tool setting although the result has none")
            if _setting(settings, tool) != prefix + value:
                return reject(f"{tool} setting {prefix}{value} does not match {_setting(settings, tool)!r}")

    shares, pcts, counts = _allowed_numbers(data_summary)
    given = _numbers_in(" ".join([evidence_text, json.dumps(reconcile), json.dumps(inference or {}),
                                  json.dumps(data_summary or {})]))
    for m in _PCT.findall(narrative):
        if not any(abs(float(m) - a) < 0.051 for a in pcts) and float(m) not in given:
            return reject(f"percentage {m}% is not in the evidence")
    for m in _SHARE.findall(narrative):
        if float(m) not in shares and float(m) not in given:
            return reject(f"number {m} is not in the evidence")
    for m in _BIG.findall(narrative):
        if int(m.replace(",", "")) not in counts and float(m.replace(",", "")) not in given:
            return reject(f"number {m} is not in the evidence")

    added = []
    if reconcile.get("provisional"):
        added.append(UNVERIFIED_CAVEAT if reconcile.get("state") == "UNVERIFIED" else PROVISIONAL_CAVEAT)
    elif reconcile.get("human_review_required"):
        added.append(REVIEW_CAVEAT)
    if (inference or {}).get("evidence_type") == "inferred_from_chemistry":
        added.append(INFERRED_CAVEAT)
    exp["caveats"] = added + [c for c in exp["caveats"] if c not in added]
    return {"explanation": exp, "rejected": []}


def _chunks(inference, registry):
    ids = []
    if (inference or {}).get("kit_id"):
        ids.append(inference["kit_id"])
    for c in (inference or {}).get("candidates") or []:
        if c.get("kit_id") and c["kit_id"] not in ids:
            ids.append(c["kit_id"])
    return [chunk_for(registry[k], "explain")[0] for k in ids[:4] if k in registry] or None


def explain(reconcile, *, inference=None, data_summary=None, fields=None, prompt_id=PROMPT_ID,
            audit_log=DEFAULT_AUDIT_LOG, call_log=DEFAULT_CALL_LOG, registry=None, **llm_options):
    """Write and check the explanation. Returns interpret()'s result plus "llm"."""
    registry = registry or load_registry()
    inf = {k: inference[k] for k in INFERENCE_KEYS if inference and inference.get(k) is not None} or None
    if inference and inference.get("candidates"):
        inf = dict(inf or {}, candidates=[{"kit_id": c["kit_id"], "orientation": c["orientation"]}
                                          for c in inference["candidates"]])
    data = {k: v for k, v in (data_summary or {}).items() if k != "tool"} or None
    rec = {k: v for k, v in reconcile.items() if k != "status"}
    fld = {k: v for k, v in (fields or {}).items() if v is not None} or None
    llm_options.setdefault("max_tokens", EXPLAIN_MAX_TOKENS)
    chunks = _chunks(inference, registry)
    built = build_payload("explain", reconcile=rec, inference=inf, data_summary=data, fields=fld,
                          chunks=chunks, audit_log=audit_log)
    result = call_llm(built, load_prompt(prompt_id), prompt_id, call_log=call_log, **llm_options)
    out = interpret(result["output"], rec, inf, data, evidence_text=json.dumps({"fields": fld, "chunks": chunks}))
    record = result["record"]
    out["llm"] = {key: record.get(key) for key in
                  ("prompt_id", "payload_sha256", "requested_model", "response_model", "attempt")}
    return out
