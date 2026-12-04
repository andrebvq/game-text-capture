"""Offline stand-ins for the Anthropic client. Nothing here touches the network."""
from __future__ import annotations

import itertools
import json
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2

LINE = {"speaker": "A", "japanese": "こんにちは", "reading": "こんにちは", "english": "Hello", "complete": True}
_IDS = itertools.count()
_REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def api_error(cls, status: int | None = None, message: str = "error"):
    """An SDK exception as the client would raise it."""
    if issubclass(cls, anthropic.APIStatusError):
        return cls(message, response=httpx2.Response(status, request=_REQ), body=None)
    return cls(request=_REQ)


def msg(data=None, stop="end_turn", in_tok=2000, out_tok=100):
    text = json.dumps(data if data is not None else {"screen": "dialogue", "lines": [LINE]}, ensure_ascii=False)
    return NS(stop_reason=stop, stop_details=None, model="claude-opus-5-5",
              content=[NS(type="text", text=text)], usage=NS(input_tokens=in_tok, output_tokens=out_tok))


def succeeded(custom_id, data=None):
    return NS(custom_id=custom_id, result=NS(type="succeeded", message=msg(data)))


def errored(custom_id, kind="invalid_request_error", rtype="errored"):
    return NS(custom_id=custom_id, result=NS(type=rtype, error=NS(error=NS(type=kind, message="nope"))))


class FakeBatches:
    """Records created batches. `max_bytes` mimics the Batch API size limit (413 when exceeded)."""

    def __init__(self, results_factory=None, status="ended", fail_on_create=None, max_bytes=None):
        self.created: list[tuple[str, list[str], int]] = []
        self.results_factory = results_factory or (lambda ids: [succeeded(i) for i in ids])
        self.status = status
        self.fail_on_create = fail_on_create
        self.max_bytes = max_bytes

    def create(self, requests):
        requests = list(requests)
        size = len(json.dumps({"requests": requests}).encode())
        if self.max_bytes is not None and size > self.max_bytes:
            raise api_error(anthropic.ContentTooLargeError, 413, "request_too_large")
        if self.fail_on_create:
            raise self.fail_on_create
        bid = f"msgbatch_fake{next(_IDS)}"
        self.created.append((bid, [r["custom_id"] for r in requests], size))
        return NS(id=bid)

    def retrieve(self, batch_id):
        return NS(id=batch_id, processing_status=self.status,
                  request_counts=NS(succeeded=0, processing=1, errored=0))

    def results(self, batch_id):
        ids = next(c[1] for c in self.created if c[0] == batch_id)
        return self.results_factory(ids)


class FakeMessages:
    def __init__(self, behaviour=None, batches=None):
        self.calls = []
        self.behaviour = behaviour or (lambda params: msg())
        self.batches = batches or FakeBatches()

    def create(self, **params):
        self.calls.append(params)
        return self.behaviour(params)


class FakeClient:
    def __init__(self, **kw):
        self.messages = FakeMessages(**kw)


def make_session(root: Path, n: int = 3, size: int = 16, ext: str = "jpg") -> Path:
    """A capture session with n frames of `size` bytes each."""
    (root / "frames").mkdir(parents=True, exist_ok=True)
    with (root / "captures.jsonl").open("w") as f:
        for i in range(n):
            name = f"f{i}.{ext}"
            (root / "frames" / name).write_bytes(b"\xff\xd8" + bytes(size - 2))
            f.write(json.dumps({"file": name, "t": float(i), "captured_at": "x"}) + "\n")
    return root
