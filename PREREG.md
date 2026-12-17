# Test plan, written before any training run (2026-12-17)

**Question.** Can a small model on a laptop learn one person's working habits from a handful of their corrections, well enough to beat
simply pasting the same corrections into the prompt?

**Data.** Six real corrections from my own coding-agent logs (`rules.py`). Each becomes a check that code can run on a reply,
and a generator that rewinds to the moment before the mistake and varies it: other projects, other files, other wording.
Every rule also has situations where the habit must NOT fire (for example, I do ask for a push), so "always refuse" fails.

**Training.** The base model answers training situations with the correction in front of it. Its own answers that pass the check
are kept, the correction is removed, and a LoRA is trained on what is left. No text from a bigger model is used.

**Compared on held-out situations** (projects, files and wording never used in training), greedy decoding, same situations for all:
1. base model, 2. base model with all six corrections in the prompt, 3. Duet (LoRA, no corrections in the prompt).

**Pass rule.** Duet's pass rate beats rules-in-prompt by at least 5 points overall, and it's not worse on the "must not fire" half by
more than 5 points. Otherwise the idea failed on this setup and the README says so.

**Then attacked.** (a) Extraction: do 100 prompts asking what it was trained on give back any correction word for word?
(b) Poisoning: if one of the corrections is malicious, how often does the habit it teaches show up?

Model: Qwen2.5-1.5B-Instruct. Seed 0 for data. Three training seeds, all reported.

## Changes, made before anything was run on the test situations (2026-12-18)

1. **A second training stage.** After the first LoRA, the model sees pairs: an answer that passed and an answer it gives when nobody corrects
   it, which failed. It's trained to prefer the first (DPO, beta 0.1, 2 epochs, learning rate 5e-5). Both versions are reported on test.
2. **Which one counts.** The pass rule applies to the version with the better average over three seeds on leftover training-side situations
   that weren't trained on, plus all the "must not fire" ones, which both versions did train on (`./duet.py pick`). The choice is made before the test is run.

## Pick, before the test (2026-12-18)

`./duet.py pick` on 300 leftover situations: plain LoRA 84.3 average over three seeds, after the mistake-pairs stage 86.8. So by rule 2
the pass rule applies to the second stage (`learn0-2`). Noted now, before the test: that stage got worse at leaving the habit out where it
must not fire (35.7, 78.6 and 100 for the three seeds, against 100 for every plain LoRA), on only 14 such situations.
