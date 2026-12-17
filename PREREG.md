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
