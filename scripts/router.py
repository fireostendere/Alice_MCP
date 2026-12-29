"""Teaches the small model with which «Вега» knows the commands of the home in other words, too.

    python scripts/router.py BASE FOLDER [PHRASES]

BASE is the folder of a small Russian BERT, such as sergeyzh/rubert-mini-frida from Hugging Face
(MIT). FOLDER gets `router.onnx` and `router.json` for the satellite's `--router`. PHRASES has the
name of each command (src/alice_mcp/router.py) in [brackets] before the ways to ask for it, one in
a line, and so for what is no command of the home: facts, create, chat, think, alice and nobody.
Those in router.txt were written by a language model, and what it did not sort in the same way when
it was asked again was left out. This needs torch, transformers, onnx and alice-mcp[voices], and
some minutes of four cores.
"""

from __future__ import annotations

import collections
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import numpy
import torch
from torch.nn import functional
from transformers import AutoModel

from alice_mcp import router

EPOCHS, BATCH, THREADS = 5, 32, 4
BODY, HEAD = 1.2e-4, 2e-3  # How fast each of the two learns.


class Net(torch.nn.Module):
    """The mean of what the base makes of the words, and how likely each command is with that."""

    def __init__(self, base: Path, kinds: int) -> None:
        super().__init__()
        self.body = AutoModel.from_pretrained(base, attn_implementation="eager")
        self.body.embeddings.word_embeddings.weight.requires_grad_(False)  # Most are never seen.
        self.head = torch.nn.Linear(self.body.config.hidden_size, kinds)

    def scores(self, ids: Any, mask: Any) -> Any:
        states = self.body(ids, attention_mask=mask).last_hidden_state * mask[:, :, None]
        means = states.sum(1) / mask.sum(1, keepdim=True)
        return self.head(functional.dropout(means, 0.1, self.training))

    def forward(self, ids: Any) -> Any:
        return self.scores(ids, torch.ones_like(ids)).softmax(-1)  # As the satellite asks.


def read(path: Path) -> list[tuple[str, str]]:
    found, name = list[tuple[str, str]](), ""
    for line in path.read_text("utf-8").splitlines():
        if named := re.fullmatch(r"\[(\w+)\]", line):
            name = named[1]
        elif line:
            found.append((" ".join(router._words(line)), name))
    return found


def seen(phrases: list[tuple[str, str]]) -> dict[str, list[str]]:
    """With which commands each thing or place is named here."""
    found = collections.defaultdict[str, set[str]](set)
    for said, name in phrases:
        for each in router.named(said) if name in router.COMMANDS else ():
            found[each].add(name)
    return {each: sorted(found[each]) for each in sorted(found)}


def teach(net: Net, rows: list[list[int]], kinds: list[int]) -> None:
    """Every tenth phrase is kept back to see how well it does with what it has never seen."""
    order = numpy.random.default_rng(1).permutation(len(rows))
    held, mine = order[::10], numpy.delete(order, numpy.s_[::10])

    def batch(which: Any) -> tuple[Any, Any]:
        ids = torch.nn.utils.rnn.pad_sequence(
            [torch.tensor(rows[each]) for each in which], batch_first=True, padding_value=-1)
        return ids.clamp(min=0), (ids >= 0).long()

    optimizer = torch.optim.AdamW([
        {"params": [each for each in net.body.parameters() if each.requires_grad], "lr": BODY},
        {"params": net.head.parameters(), "lr": HEAD}], weight_decay=0.01)
    steps = EPOCHS * (len(mine) // BATCH)
    pace = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda step: min(
        10 * (step + 1) / steps, max(0.02, (steps - step) / steps / 0.9)))
    answers, began = torch.tensor(kinds), time.monotonic()
    for epoch in range(EPOCHS):
        net.train()
        for part in numpy.random.default_rng(epoch).permutation(mine)[
                :steps // EPOCHS * BATCH].reshape(-1, BATCH):
            optimizer.zero_grad()
            functional.cross_entropy(net.scores(*batch(part)), answers[part],
                                     label_smoothing=0.05).backward()  # type: ignore[no-untyped-call]
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            optimizer.step()
            pace.step()
        net.eval()
        with torch.no_grad():
            right = torch.cat([net.scores(*batch(part)).argmax(1) == answers[part]
                               for part in numpy.array_split(held, len(held) // 64 + 1)])
        print(f"{epoch + 1}: {right.float().mean():.1%} of {len(held)} new phrases, "
              f"{time.monotonic() - began:.0f} s", flush=True)


def main() -> None:
    base, folder = map(Path, sys.argv[1:3])
    phrases = read(Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).with_suffix(".txt"))
    torch.manual_seed(1)
    torch.set_num_threads(THREADS)
    names = sorted({name for _, name in phrases})
    unknown = set(names) ^ {*router.COMMANDS, *router.QUESTIONS, "alice", "nobody"}
    if unknown:
        raise SystemExit(f"Known only here or only there: {', '.join(sorted(unknown))}")
    pieces = json.loads((base / "tokenizer.json").read_text("utf-8"))["model"]["vocab"]
    rows = [router.cut(said, pieces) for said, _ in phrases]
    net = Net(base, len(names))
    teach(net, rows, [names.index(name) for _, name in phrases])
    folder.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(net, (torch.tensor(rows[:1]),), str(folder / "router.onnx"),
                      input_names=["ids"], output_names=["odds"], opset_version=17, dynamo=False,
                      dynamic_axes={"ids": {0: "phrases", 1: "pieces"}, "odds": {0: "phrases"}})
    (folder / "router.json").write_text(json.dumps(
        {"pieces": sorted(pieces, key=pieces.__getitem__), "names": names, "seen": seen(phrases)},
        ensure_ascii=False), "utf-8")
    made = router.Router(folder)  # It has to do the same without torch.
    for (said, _), row in list(zip(phrases, rows, strict=True))[::20]:
        with torch.no_grad():
            odds = net(torch.tensor([row]))[0]
        name, sure = made.meant(said)
        if name != names[int(odds.argmax())] or abs(float(odds.max()) - sure) > 0.01:
            raise SystemExit(f"Not the same: {said}")
    print(f"{folder}: {len(names)} commands")


if __name__ == "__main__":
    main()
