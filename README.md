# Duet

Can a small model on a laptop learn one person's working habits from a handful of their corrections, well enough
to beat pasting the same corrections into the prompt?

I took six corrections I really typed to a coding agent ("dont push anything unless i say push", "commit messages
like a chill guy would", "no em dashes", ...). Each one became a check that code can run on a reply, plus a generator
of situations: the moment before the mistake, varied across projects, files and wording. Every habit also has
situations where it must NOT fire (sometimes I do ask for a push), so a model that refuses everything fails.

**Result: it failed its own test.** The version picked in advance beat corrections-in-the-prompt by 12 points
overall, but it got much worse at leaving a habit out where it didn't belong. The plan and the pass rule were
written before any test run: [PREREG.md](PREREG.md).

## How it trains

1. **Tries.** Qwen2.5-1.5B-Instruct answers training situations with the correction in front of it, 8 tries each.
   Answers that pass the check are kept (1130 of them). No text from a bigger model is used.
2. **LoRA.** The correction is taken out of the prompt and a small LoRA learns to give those answers anyway.
3. **Learn from mistakes.** The base model answers the same situations without the correction. Each failing answer
   is paired with a passing one (771 pairs), and the LoRA is trained to prefer the passing one (DPO).

Which of steps 2 and 3 counts was decided on 300 leftover situations before the test: step 3 averaged 86.8 there,
step 2 84.3, so step 3 it was. That run already showed step 3 overdoing the habits, and PREREG says so.

## Results on held-out situations

Projects, files and wording never seen in training. 300 situations, greedy decoding, the same ones for everyone.
Percent of replies that pass the check.

| | all | habit applies | habit must not fire |
|---|---|---|---|
| base model | 43.3 | 46.0 | 35.5 |
| base model + the six corrections in the prompt | 60.3 | 58.5 | 65.8 |
| Duet, step 3 (the one that counts), mean of 3 seeds | **72.2** | 81.7 | **44.3** |
| Duet, step 2, mean of 3 seeds | 72.3 | 74.8 | 64.9 |

Pass rule: beat the prompt by 5 points overall (it did, +11.9) and lose no more than 5 points on "must not fire" (it
lost 21.5). So it fails.

The plain LoRA from step 2 would have passed both parts: the same 72 overall, and only 0.9 points lower on "must not
fire". It doesn't count, because the rule picked step 3 before the test. My guess at why step 3 went wrong: most of
the mistake pairs are cases where the habit applies, so the model learned "apply the habit" more than "apply it when
it fits". That is a guess, not something I tested.

Per seed and per habit: `results.json`. "commit" improved the most (4% with the rule in the prompt, 24-88% with
Duet). "folder" (work around a folder I said to leave alone) got worse with step 3.

## Not done

- The planned attacks: whether the model gives back a correction word for word, and how far one malicious correction
  spreads. Not run.
- Only six habits and one small model. The "must not fire" half of the test is 76 situations.

## Run it

Needs a GPU (it ran on an Intel Arc laptop GPU through PyTorch XPU) and about two hours.

```
python corrections.py      # your corrections from Claude Code logs into private/, secrets removed; nothing leaves the machine
python rules.py            # checks the rule checks and that train and test never share a situation
./duet.py tries && ./duet.py train 0 && ./duet.py mistakes && ./duet.py learn 0 && ./duet.py pick && ./duet.py test
python -m pytest tests     # the parts that run without a model
```

The six habits in `rules.py` are mine. To use your own, write your corrections, checks and situations there.
`private/` and `adapters/` are never committed.
