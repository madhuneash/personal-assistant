"""Headline tone with FinBERT, to spend the agent's time on the stories that matter (decision 76).

Only the one piece we need from FinBERT: a positive / negative / neutral score for a headline. It runs on the
processor through ONNX Runtime from an 8-bit copy of ProsusAI/finbert (Xenova/finbert, about 110 MB), so it needs
no PyTorch and no graphics memory, and only while the hourly check runs.

Used two ways before the agent reviews verified stories:
  plain(...)     a headline that is clearly neutral and has none of the words that usually move a price is set
                 aside without an agent review (it would almost always be judged not material)
  strength(...)  the rest are reviewed strongest first, so the per-run cap keeps the stories most likely to move
                 the price
"""
from __future__ import annotations

import os
import re
from pathlib import Path

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
MODEL_DIR = HOME / "models" / "finbert"
REPO = "https://huggingface.co/Xenova/finbert/resolve/main/"
FILES = {"tokenizer.json": "tokenizer.json", "config.json": "config.json",
         "model_quantized.onnx": "onnx/model_quantized.onnx"}
LABELS = ("positive", "negative", "neutral")  # the model's own order (config.json id2label)

# Words that usually mean a story can move a price even when the headline reads flat.
MOVERS = re.compile(
    r"\b(ceo|cfo|chair\w*|resign\w*|appoint\w*|steps? down|fired|results?|earnings|revenue|profit|loss|guidance|"
    r"forecast|outlook|warn\w*|beat|miss\w*|cut\w*|rais\w*|probe|investigat\w*|lawsuit|sue[sd]?|court|ruling|"
    r"fine[sd]?|settle\w*|fraud|doj|sec|ftc|regulat\w*|approv\w*|ban\w*|recall\w*|tariff\w*|sanction\w*|export|"
    r"acqui\w*|merg\w*|deal|takeover|buyout|stake|offering|buyback|dividend|split|downgrad\w*|upgrad\w*|"
    r"price target|hack\w*|breach\w*|cyber\w*|outage|ransomware|strike|layoff\w*|job cuts|bankrupt\w*|"
    r"default|restat\w*|auditor|delist\w*|short seller|contract|order\w*|partner\w*|launch\w*|halt\w*|"
    r"chief (executive|financial|operating)|testif\w*|hearing|senate|congress|scandal|financing|facility|loan|"
    r"debt|withh[eo]ld\w*|slow\w*|rall\w*|plung\w*|slump\w*|surg\w*|jump\w*|tumbl\w*|soar\w*|sink\w*|"
    r"crash\w*|spik\w*|record)\b", re.I)


class Tone:
    """Scores headlines. Loads the model on first use; `available` is False when it cannot (then nothing is
    filtered and stories keep their usual order)."""

    def __init__(self, model_dir: Path = MODEL_DIR, client=None):
        self.model_dir, self.client = model_dir, client
        self._session = self._tok = None
        self.available = True

    def _load(self) -> bool:
        if self._session is not None:
            return True
        if not self.available:
            return False
        try:
            self._fetch()
            import onnxruntime as ort
            from tokenizers import Tokenizer
            tok = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
            tok.enable_truncation(max_length=96)
            tok.enable_padding()
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2  # leave the processor to everything else
            self._session = ort.InferenceSession(str(self.model_dir / "model_quantized.onnx"), opts,
                                                 providers=["CPUExecutionProvider"])
            self._tok = tok
            return True
        except Exception:
            self.available = False
            return False

    def _fetch(self) -> None:
        """Download the three files once (about 110 MB)."""
        missing = [n for n in FILES if not (self.model_dir / n).exists()]
        if not missing:
            return
        import httpx
        self.model_dir.mkdir(parents=True, exist_ok=True)
        client = self.client or httpx.Client(follow_redirects=True, timeout=300)
        for name in missing:
            tmp = self.model_dir / (name + ".part")
            with client.stream("GET", REPO + FILES[name]) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        f.write(chunk)
            tmp.replace(self.model_dir / name)

    def score(self, titles: list[str]) -> list[dict] | None:
        """[{positive, negative, neutral, tone}] per title (tone = positive - negative), or None if unavailable."""
        if not titles or not self._load():
            return None
        import numpy as np
        enc = self._tok.encode_batch([t or "" for t in titles])
        feeds = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                 "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
        names = {i.name for i in self._session.get_inputs()}
        if "token_type_ids" in names:
            feeds["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
        logits = self._session.run(None, {k: v for k, v in feeds.items() if k in names})[0]
        e = np.exp(logits - logits.max(axis=1, keepdims=True))
        p = e / e.sum(axis=1, keepdims=True)
        out = []
        for row in p:
            d = {lab: round(float(v), 3) for lab, v in zip(LABELS, row)}
            d["tone"] = round(d["positive"] - d["negative"], 3)
            out.append(d)
        return out


def plain(title: str, s: dict, neutral_at: float = 0.80) -> bool:
    """Clearly neutral and none of the words that usually move a price.

    0.80 from the agent's own past verdicts (17 Dec 2026): every headline it rejected as not material that this
    rule would set aside scored 0.80 or more neutral (event invitations, product brochures, law-firm adverts,
    buyback paperwork); every story it confirmed scored 0.77 or less, or had one of the words above."""
    return s["neutral"] >= neutral_at and not MOVERS.search(title or "")


def strength(s: dict) -> float:
    return abs(s["tone"])
