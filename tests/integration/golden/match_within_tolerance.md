# Reproducibility Diff: Sample Reproducible Image Classification Study

- **Paper**: Sample Reproducible Image Classification Study
- **Repository**: https://github.com/example-org/sample-resnet (`9f3c2ab1d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9`)
- **Verdict summary**: 1 match, 0 mismatch, 0 build failed, 0 unverifiable (skipped, not a penalty)

## Claims & Verdicts

### arxiv:2401.01234v2#tab2.r1.c2 - MATCH_WITHIN_TOLERANCE (`IN_BAND`)
Status: Measured result aligns within the tolerance band.

- **Reported vs Measured vs Delta**: reported `0.8850 (fraction)` | measured `0.8840 (fraction)` | delta `-0.0010 (fraction)`
- **Measured runs**: 0.8840
- **Tolerance applied**: abs `0.005`
- **Seed**: 42
- **Commands run**:
  - `pip install -r requirements.txt`
  - `python eval.py --ckpt baseline.pt`
- **Environment**: image `sha256:0000000000000000000000000000000000000000000000000000000000000001` | python `3.11.15` | commit `9f3c2ab1d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9`
- **Key packages**: torch==2.3.1
- **Judge version**: `0.1.0`
- **Log excerpt**: exit=0, wall=18.4s, peak_mem=512.0MB, log=runs/fixture-job-0001/match/stdout.txt

#### Likely-Cause Hypotheses
- **[match_in_band]** The measured value fell within the configured tolerance band, which is consistent with the reported table entry. _No follow-up action is needed for this claim._

## What the paper claims (stated in text, not checked)

No statements were extracted (language model not enabled).

Mesh checks table values against code and does not evaluate these sentences.

Statements: none (language model not enabled)
