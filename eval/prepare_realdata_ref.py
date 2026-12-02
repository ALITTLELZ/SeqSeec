# File: eval/prepare_realdata_ref.py
# Version: 0.2.1
# Last modified: 2026-12-02 (Track B)
# Change: GTF keeps only canonical transcripts that are present in the cDNA FASTA.
"""Make a smaller, consistent reference for eval/run_realdata.py.

Ensembl GRCh38 release 116 cdna.all has ~466,000 transcripts including patch and
alternate-haplotype scaffolds (1.3 GB), and the GTF is 4.3 GB uncompressed. That is
very slow for kallisto 0.44 under Rosetta and for how_are_we_stranded_here's GTF-to-BED
step. A strandedness check only needs to know which strand each read's gene is on, so
this keeps, consistently in both files, one transcript per gene: the one Ensembl tags
"Ensembl_canonical", on chromosomes 1-22, X, Y and MT. cdna.all holds coding genes
and pseudogenes only (non-coding RNA is in a separate file), so the GTF is then cut to
the transcripts actually present in the FASTA ('transcript' and 'exon' lines only).

Inputs:  data/ref/Homo_sapiens.GRCh38.cdna.all.fa.gz, data/ref/Homo_sapiens.GRCh38.116.gtf.gz
Outputs: data/ref/Homo_sapiens.GRCh38.cdna.all.fa, data/ref/Homo_sapiens.GRCh38.116.gtf
Usage (repo root): python eval/prepare_realdata_ref.py
"""
import gzip
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "data", "ref")
PRIMARY = {str(i) for i in range(1, 23)} | {"X", "Y", "MT"}
HEADER_CHROM = re.compile(r"\schromosome:GRCh38:([^:]+):")


def main():
    # pass 1: canonical transcript IDs from the GTF
    canonical = set()
    with gzip.open(os.path.join(REF, "Homo_sapiens.GRCh38.116.gtf.gz"), "rt") as fin:
        for line in fin:
            if line.startswith("#"):
                continue
            f = line.split("\t", 9)
            if len(f) >= 9 and f[2] == "transcript" and f[0] in PRIMARY and 'tag "Ensembl_canonical"' in f[8]:
                canonical.add(re.search(r'transcript_id "([^"]+)"', f[8]).group(1).split(".")[0])
    print(f"canonical transcripts on primary chromosomes: {len(canonical):,}")

    n_in = n_out = 0
    kept = set()
    with gzip.open(os.path.join(REF, "Homo_sapiens.GRCh38.cdna.all.fa.gz"), "rt") as fin, \
            open(os.path.join(REF, "Homo_sapiens.GRCh38.cdna.all.fa"), "w") as fout:
        keep = False
        for line in fin:
            if line.startswith(">"):
                n_in += 1
                m = HEADER_CHROM.search(line)
                keep = bool(m and m.group(1) in PRIMARY and line[1:].split()[0].split(".")[0] in canonical)
                n_out += keep
                if keep:
                    kept.add(line[1:].split()[0].split(".")[0])
            if keep:
                fout.write(line)
    print(f"FASTA: kept {n_out:,} of {n_in:,} transcripts")

    g_in = g_out = 0
    with gzip.open(os.path.join(REF, "Homo_sapiens.GRCh38.116.gtf.gz"), "rt") as fin, \
            open(os.path.join(REF, "Homo_sapiens.GRCh38.116.gtf"), "w") as fout:
        for line in fin:
            if line.startswith("#"):
                continue
            g_in += 1
            f = line.split("\t", 9)
            if len(f) < 9 or f[0] not in PRIMARY or f[2] not in ("transcript", "exon"):
                continue
            m = re.search(r'transcript_id "([^"]+)"', f[8])
            if m and m.group(1).split(".")[0] in kept:
                fout.write(line)
                g_out += 1
    print(f"GTF: kept {g_out:,} of {g_in:,} lines")


if __name__ == "__main__":
    main()
