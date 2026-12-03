# File: tests/test_explain.py
# Version: 0.2.0
# Last modified: 2026-12-02 (Track B)
# Change: Tests for a share written as a percentage (R10 live check) and the UNVERIFIED caveat.
import json

import pytest

from seqseec.explain import (EXPLAIN_MAX_TOKENS, INFERRED_CAVEAT, PROVISIONAL_CAVEAT, PROMPT_ID, UNVERIFIED_CAVEAT,
                             explain, interpret)
from seqseec.reconcile import reconcile

DATA_RF = {"layout": "PE", "call": "RF", "forward_share": 0.01, "reverse_share": 0.99,
           "failed_fraction": 0.015, "nreads_requested": 200000, "tool": "how_are_we_stranded_here@e6ce74d"}
INF_RF = {"document_orientation": "RF", "kit_id": "truseq_stranded_mrna", "kit_name": "TruSeq Stranded mRNA",
          "evidence_type": "explicit", "decision": "KIT"}
CONCORDANT = reconcile("RF", DATA_RF)
GOOD = {"headline": "The library is RF and the reads agree.",
        "what_the_lab_did": "The kit marks the second strand so only the first-strand copy is read.",
        "what_the_reads_show": "Of 200,000 read pairs, 99% had read 1 on the opposite strand (0.99).",
        "what_it_means": "Documents and reads agree.",
        "what_to_do": "Use featureCounts -s 2, Salmon -l ISR and --rna-strandness RF.",
        "caveats": ["Based on the first reads of the file."],
        "glossary": [{"term": "dUTP", "meaning": "A marker base."}, {"term": "RF", "meaning": "Opposite strand."}]}


def check(answer, rec=CONCORDANT, inf=INF_RF, data=DATA_RF):
    return interpret(answer, {k: v for k, v in rec.items() if k != "status"}, inf, data)


def test_good_answer_passes():
    out = check(GOOD)
    assert out["rejected"] == [] and out["explanation"]["headline"] == GOOD["headline"]


@pytest.mark.parametrize("change,why", [
    ({"what_it_means": "This is not an FR library."}, "orientation not in the result"),
    ({"what_it_means": "It behaves like fr-secondstrand."}, "orientation not in the result"),
    ({"what_to_do": "Use featureCounts -s 1."}, "does not match"),
    ({"what_to_do": "Use Salmon -l ISF."}, "does not match"),
    ({"what_to_do": "Use --rna-strandness FR."}, "orientation not in the result"),
    ({"what_the_reads_show": "95% of reads were antisense."}, "percentage 95%"),
    ({"what_the_reads_show": "A share of 0.87 was antisense."}, "number 0.87"),
    ({"what_the_reads_show": "We looked at 1,000,000 reads."}, "number 1,000,000"),
    ({"headline": ""}, "missing text field"),
    ({"what_it_means": "x" * 800}, "too long"),
    ({"glossary": [{"term": "one", "meaning": "only one"}]}, "glossary"),
    ({"caveats": "not a list"}, "caveats"),
])
def test_bad_answers_are_withheld(change, why):
    out = check({**GOOD, **change})
    assert out["explanation"] is None and why in out["rejected"][0]


def test_numbers_from_the_evidence_are_allowed():
    rec = {k: v for k, v in CONCORDANT.items() if k != "status"}
    data = {**DATA_RF, "reason": "Over 90% of assignable reads have read 1 antisense to the transcript."}
    answer = {**GOOD, "what_the_lab_did": "Sequenced on a NovaSeq 6000; the vendor reports >99 % strand specificity.",
              "what_the_reads_show": "Well over the 90% threshold."}
    evidence = json.dumps({"fields": {"platform": "NovaSeq 6000"}, "chunks": [{"text": "strand specificity (>99 %)"}]})
    assert interpret(answer, rec, INF_RF, data, evidence_text=evidence)["rejected"] == []
    assert "6000" in interpret(answer, rec, INF_RF, data)["rejected"][0]


def test_small_share_written_as_percentage_is_checked_as_percentage():
    data = {**DATA_RF, "forward_share": 0.0041, "reverse_share": 0.9959}
    answer = {**GOOD, "what_the_reads_show": "99.59% had read 1 on the opposite strand and 0.41% on the gene strand."}
    assert check(answer, data=data)["rejected"] == []
    assert "0.52%" in check({**answer, "what_the_reads_show": "0.52 % on the gene strand."}, data=data)["rejected"][0]


def test_unverified_gets_its_own_caveat():
    rec = reconcile("RF", None)
    answer = {**GOOD, "what_the_reads_show": "The reads were not checked.", "what_it_means": "Notes only."}
    out = check(answer, rec, INF_RF, None)
    assert rec["state"] == "UNVERIFIED" and out["explanation"]["caveats"][0] == UNVERIFIED_CAVEAT


def test_glossary_may_define_other_orientations():
    gloss = GOOD["glossary"] + [{"term": "FR", "meaning": "read 1 on the gene strand (fr-secondstrand)"}]
    assert check({**GOOD, "glossary": gloss})["rejected"] == []


def test_no_settings_means_no_tool_settings():
    rec = reconcile("INSUFFICIENT", None)
    answer = {**GOOD, "what_to_do": "Use featureCounts -s 2.", "what_it_means": "Unknown.", "headline": "Unknown.",
              "what_the_lab_did": "Not stated.", "what_the_reads_show": "Not run."}
    assert "has none" in check(answer, rec, None, None)["rejected"][0]


def test_conflict_can_name_both_sides_and_gets_provisional_caveat():
    data_fr = {**DATA_RF, "call": "FR", "forward_share": 0.99, "reverse_share": 0.01}
    rec = reconcile("RF", data_fr)
    answer = {**GOOD, "headline": "Notes say RF but the reads look FR.", "what_it_means": "They disagree.",
              "what_to_do": "Check whether R1 and R2 were swapped; provisionally use featureCounts -s 1.",
              "what_the_reads_show": "99% of reads looked FR."}
    out = check(answer, rec, INF_RF, data_fr)
    assert out["rejected"] == [] and out["explanation"]["caveats"][0] == PROVISIONAL_CAVEAT


def test_inferred_kit_gets_caveat_from_code():
    inf = {**INF_RF, "evidence_type": "inferred_from_chemistry"}
    assert INFERRED_CAVEAT in check(GOOD, inf=inf)["explanation"]["caveats"]


def test_ambiguous_candidates_may_be_named():
    inf = {"document_orientation": "AMBIGUOUS", "candidates": [
        {"kit_id": "nebnext_ultra2_directional", "orientation": "RF"},
        {"kit_id": "nebnext_ultra2_nondirectional", "orientation": "UNSTRANDED"}]}
    rec = reconcile("AMBIGUOUS", DATA_RF)
    answer = {**GOOD, "what_the_lab_did": "The name fits an RF kit and an unstranded kit."}
    assert check(answer, rec, inf)["rejected"] == []


class FakeTransport:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def __call__(self, url, headers, body, timeout):
        self.requests.append(body)
        return {"model": "served", "choices": [{"finish_reason": "stop",
                                                "message": {"content": json.dumps(self.answer)}}]}


def test_explain_sends_checked_evidence_only(tmp_path):
    fake = FakeTransport(GOOD)
    inf = {**INF_RF, "notes_quote": "TruSeq Stranded mRNA", "llm": {"x": 1}, "rejected": []}
    out = explain(CONCORDANT, inference=inf, data_summary=DATA_RF, fields={"kit_name": "TruSeq Stranded mRNA"},
                  config={"api_key": "sk-test", "model": "m", "base_url": "https://api.example.test"},
                  transport=fake, audit_log=str(tmp_path / "a.jsonl"), call_log=str(tmp_path / "c.jsonl"))
    assert out["rejected"] == [] and out["llm"]["prompt_id"] == PROMPT_ID
    body = fake.requests[0]
    assert body["max_tokens"] == EXPLAIN_MAX_TOKENS
    parts = json.loads(body["messages"][1]["content"])["parts"]
    assert set(parts) == {"reconcile", "inference", "data_summary", "fields", "chunks"}
    assert "notes" not in parts and "tool" not in parts["data_summary"]
    assert "notes_quote" not in parts["inference"] and "llm" not in parts["inference"]
    assert parts["chunks"][0]["chunk_id"] == "truseq_stranded_mrna"
