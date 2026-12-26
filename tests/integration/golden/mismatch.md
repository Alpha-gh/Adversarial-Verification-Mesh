# Reproducibility Diff: Sample Reproducible Image Classification Study

- **Paper**: Sample Reproducible Image Classification Study
- **Repository**: https://github.com/example-org/sample-resnet (`9f3c2ab1d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9`)
- **Verdict summary**: 0 match, 1 mismatch, 0 build failed, 0 unverifiable (skipped, not a penalty)

## Claims & Verdicts

### arxiv:2401.01234v2#tab2.r3.c2 - MISMATCH (`OUTSIDE_BAND`)
Status: Measured runs fell outside the tolerance band (delta: **-0.0480 (-4.80 percentage points)**).

- **Paper cell**: Table 2 | row `ResNet-20` | column `CIFAR-10 Acc (%)` | text `91.2` (percent)
- **Dataset / Metric**: CIFAR-10 / accuracy
- **Reported vs Measured vs Delta**: reported `0.9120 (91.20 %)` | measured `0.8640 (86.40 %)` | delta `-0.0480 (-4.80 percentage points)`
- **Measured runs**: 0.8640, 0.8650, 0.8630
- **Tolerance applied**: abs `0.005`
- **Seed**: 42
- **Commands run**:
  - `pip install -r requirements.txt`
  - `python eval.py --ckpt resnet20.pt`
- **Environment**: image `sha256:0000000000000000000000000000000000000000000000000000000000000001` | python `3.11.15` | commit `9f3c2ab1d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9`
- **Key packages**: torch==2.3.1
- **Judge version**: `0.1.0`
- **Log excerpt**: exit=0, wall=42.1s, peak_mem=768.0MB, log=runs/fixture-job-0001/mismatch/stdout.txt

#### Likely-Cause Hypotheses
- **[mismatch_outside_band]** This gap may stem from differences in checkpoint selection, preprocessing steps, evaluation split configuration, or library versions relative to the paper setup. _One helpful check is to compare the pinned commit, package versions, and exact evaluation flags against the paper's appendix or README instructions._

## What the paper claims (stated in text, not checked)

No statements were extracted (language model not enabled).

Mesh checks table values against code and does not evaluate these sentences.

Statements: none (language model not enabled)
