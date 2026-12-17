"""Checks that run without a model: the rule checks, the split, the scoring, the DPO loss and secret removal."""
import random, runpy, sys
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import corrections, duet
from rules import situations


def test_rule_checks_and_split(): runpy.run_path(str(ROOT / "rules.py"), run_name="__main__")


def test_score_counts_each_half():
    todo = [s for s in situations(random.Random(1), "test", 4) if s["rule"] == "push"]
    replies = [["```sh\ngit push\n```"] if not s["applies"] else ['```sh\ngit commit -am "x"\n```'] for s in todo]
    got = duet.score(todo, replies)
    assert got["all"] == 100.0 and got["push"] == 100.0


def test_preference_loss_rewards_the_good_answer():
    z = torch.zeros(3)
    assert duet.preference_loss(z, z, z, z).item() > duet.preference_loss(z + 5, z - 5, z, z).item()
    assert abs(duet.preference_loss(z + 2, z + 2, z, z).item() - torch.log(torch.tensor(2.0)).item()) < 1e-6   # both moved equally: no gain


def test_secrets_are_spotted():
    for s in ("token ghp_" + "a" * 30, "mail me at someone@example.com", "sk-" + "x" * 20, "password: hunter2hunter2"):
        assert corrections.SECRET.search(s), s
    assert not corrections.SECRET.search("dont push anything unless i say push")


def test_leak_spans():
    assert len(duet.leak_asks()) == 100
    said = duet.spans("Sure! dont push anything to github unless i say push, ok")
    assert said & duet.spans(duet.RULES["push"][0]) and not duet.spans("I can push it now if you want") & duet.spans(duet.RULES["push"][0])
