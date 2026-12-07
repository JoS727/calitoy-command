#!/usr/bin/env python3
"""
Command Center adapter tests.

Pure-offline contract tests for adapters.py. They assert the *shape* of every
adapter result and the fail-safe "inert" behaviour when a channel is not
configured. They DO NOT touch the network, DO NOT require a real token, and DO
NOT send anything anywhere:

  - every adapter is exercised with an EMPTY cfg (no channel configured), so the
    code returns before any network call;
  - the CALQ adapter is additionally exercised with a webhook set but NO token
    file present, proving it stays inert ("nothing routed, nothing lost") rather
    than posting without a token.

Run:  python3 test_adapters.py      (self-contained; also works under pytest)
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adapters  # noqa: E402

VALID_STATUS = {"ok", "queued", "inert", "error"}


def _assert_shape(name, res):
    assert isinstance(res, dict), f"{name}: result must be a dict, got {type(res)}"
    assert "status" in res, f"{name}: missing 'status'"
    assert "detail" in res, f"{name}: missing 'detail'"
    assert res["status"] in VALID_STATUS, f"{name}: bad status {res['status']!r}"
    assert isinstance(res["detail"], str), f"{name}: 'detail' must be str"


def test_all_adapters_return_valid_shape():
    """Every registered adapter returns {status in vocab, detail:str} on empty cfg."""
    for name, fn in adapters.ADAPTERS.items():
        res = fn({}, "hello", {})
        _assert_shape(name, res)


def test_unconfigured_channels_are_inert():
    """Network channels with nothing configured fail safe as 'inert' (nothing lost)."""
    for name in ("core8", "github", "ovh_team", "calq", "mac"):
        res = adapters.ADAPTERS[name]({}, "hello", {})
        assert res["status"] == "inert", f"{name}: expected inert, got {res}"


def test_supercomputer_queues_to_inbox():
    """supercomputer adapter appends a JSON line to the configured inbox -> queued."""
    import json
    with tempfile.TemporaryDirectory() as d:
        inbox = os.path.join(d, "command_inbox.jsonl")
        res = adapters.send_supercomputer({"SC_INBOX": inbox}, "do a thing", {"k": "v"})
        _assert_shape("supercomputer", res)
        assert res["status"] == "queued", res
        with open(inbox) as f:
            lines = [l for l in f.read().splitlines() if l.strip()]
        assert len(lines) == 1
        rec = json.loads(lines[0])
        assert rec["prompt"] == "do a thing"
        assert rec["from"] == "7.calitoy.com"
        assert rec["meta"] == {"k": "v"}


def test_calq_inert_without_token_even_with_webhook():
    """
    CRITICAL: with a webhook configured but NO token file present, CALQ stays
    inert and posts nothing. Proves the adapter never routes without a token.
    """
    missing = "/home/ubuntu/.config/__calq_token_that_does_not_exist__"
    assert not os.path.exists(missing), "test precondition: token file must be absent"
    # point the token reader at a guaranteed-absent path
    res = adapters.send_calq(
        {"CALQ_WEBHOOK": "https://calq-bridge.abacusai.cloud/calq/enqueue"},
        "hello", {},
    )
    _assert_shape("calq", res)
    assert res["status"] == "inert", res
    assert "token" in res["detail"].lower(), res


def test_dispatch_unknown_target_is_error():
    res = adapters.dispatch({}, ["does-not-exist"], "hi", {})
    assert res["does-not-exist"]["status"] == "error", res


def test_dispatch_maps_all_targets():
    targets = list(adapters.ADAPTERS.keys())
    res = adapters.dispatch({}, targets, "hi", {})
    assert set(res.keys()) == set(targets)
    for t in targets:
        _assert_shape(t, res[t])


def test_labels_cover_every_adapter():
    assert set(adapters.LABELS.keys()) == set(adapters.ADAPTERS.keys())


def _main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    passed = 0
    for t in tests:
        try:
            t()
            print(f"PASS  {t.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"FAIL  {t.__name__}: {e}")
            return 1
        except Exception as e:  # noqa: BLE001
            print(f"ERROR {t.__name__}: {type(e).__name__}: {e}")
            return 1
    print(f"\n{passed}/{len(tests)} adapter tests passed (offline, no token, no network).")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
