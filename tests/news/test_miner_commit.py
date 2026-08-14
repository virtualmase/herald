from types import SimpleNamespace

import pytest

from herald.miner.claim_store import ClaimLifecycleError, ClaimStore
from herald.miner.cli import build_parser, cmd_claim, cmd_commit
from herald.miner.commit import CommitmentSubmissionError, resubmit_commitment, submit_commitment


def test_submit_writes_chain_and_store(tmp_path):
    calls = []
    subtensor = SimpleNamespace(set_commitment=lambda wallet, netuid, data: calls.append((netuid, data)) or True)
    wallet = SimpleNamespace(hotkey=SimpleNamespace(ss58_address="hkA"))
    store = ClaimStore(str(tmp_path / "c.json"))

    onchain = submit_commitment(
        subtensor, wallet, netuid=69, store=store,
        brief_id="b1", target_outlet_id="nyt", bond_atto=0, version_id=1,
    )

    assert calls == [(69, onchain)]
    rec = store.get(onchain)
    assert rec["claimer_hotkey"] == "hkA" and rec["target_outlet_id"] == "nyt"
    assert rec["bond_atto"] == 0
    assert rec["slot_state"] == "active"


def test_resubmit_reuses_exact_stored_commitment(tmp_path):
    calls = []
    subtensor = SimpleNamespace(set_commitment=lambda wallet, netuid, data: calls.append((netuid, data)) or True)
    wallet = SimpleNamespace(hotkey=SimpleNamespace(ss58_address="hkA"))
    store = ClaimStore(str(tmp_path / "c.json"))
    onchain = store.add(
        brief_id="b1", target_outlet_id="nyt", claimer_hotkey="hkA",
        bond_atto=0, version_id=1,
    )

    assert resubmit_commitment(subtensor, wallet, 69, store, onchain) == onchain
    assert calls == [(69, onchain)]
    assert len(store._records) == 1


def test_resubmit_rejects_commitment_from_another_hotkey(tmp_path):
    subtensor = SimpleNamespace(set_commitment=lambda *args: True)
    wallet = SimpleNamespace(hotkey=SimpleNamespace(ss58_address="hkB"))
    store = ClaimStore(str(tmp_path / "c.json"))
    onchain = store.add(
        brief_id="b1", target_outlet_id="nyt", claimer_hotkey="hkA",
        bond_atto=0, version_id=1,
    )

    with pytest.raises(ValueError, match="belongs to hotkey hkA"):
        resubmit_commitment(subtensor, wallet, 69, store, onchain)


def test_commit_cli_has_no_miner_bond_option():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["commit", "--brief", "b1", "--outlet", "nyt", "--bond", "1"])


def test_commit_cli_writes_zero_legacy_bond(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr("herald.miner.cli.bt.Wallet", lambda **kwargs: SimpleNamespace())
    monkeypatch.setattr("herald.miner.cli.bt.Subtensor", lambda **kwargs: SimpleNamespace())
    monkeypatch.setattr(
        "herald.miner.cli.submit_commitment",
        lambda *args, **kwargs: captured.update(kwargs) or "HRLD1|commit",
    )
    args = SimpleNamespace(
        text_file=None, quote=None, author=None, window=None,
        wallet_name="wallet", hotkey="miner", network="test", netuid=1,
        store=str(tmp_path / "claims.json"), brief="b1", outlet="nyt", version=2,
    )

    cmd_commit(args)

    assert captured["bond_atto"] == 0
    assert captured["version_id"] == 2


def test_failed_extrinsic_is_reported_and_not_served(tmp_path):
    wallet = SimpleNamespace(hotkey=SimpleNamespace(ss58_address="hkA"))
    store = ClaimStore(str(tmp_path / "c.json"))

    with pytest.raises(CommitmentSubmissionError, match="did not succeed"):
        submit_commitment(
            SimpleNamespace(set_commitment=lambda *args: False), wallet, 69, store,
            brief_id="b1", target_outlet_id="nyt", bond_atto=0, version_id=2,
        )

    record = next(iter(store._records.values()))
    assert record["slot_state"] == "submission_failed"
    assert store.active_claims() == []


def test_active_slot_requires_explicit_replacement(tmp_path):
    wallet = SimpleNamespace(hotkey=SimpleNamespace(ss58_address="hkA"))
    subtensor = SimpleNamespace(set_commitment=lambda *args: True)
    store = ClaimStore(str(tmp_path / "c.json"))
    first = submit_commitment(
        subtensor, wallet, 69, store,
        brief_id="b1", target_outlet_id="nyt", bond_atto=0, version_id=2,
    )

    with pytest.raises(ClaimLifecycleError, match="already tracked"):
        submit_commitment(
            subtensor, wallet, 69, store,
            brief_id="b2", target_outlet_id="nyt", bond_atto=0, version_id=2,
        )

    second = submit_commitment(
        subtensor, wallet, 69, store,
        brief_id="b2", target_outlet_id="nyt", bond_atto=0, version_id=2,
        replace_active=True,
    )
    assert store.get(first)["slot_state"] == "superseded"
    assert store.get(second)["slot_state"] == "active"


def test_cli_store_defaults_to_environment(monkeypatch, tmp_path):
    path = str(tmp_path / "operator-claims.json")
    monkeypatch.setenv("HERALD_CLAIM_STORE", path)
    args = build_parser().parse_args(["list"])
    assert args.store == path


def test_production_commit_rejects_explicit_stale_registry_version(monkeypatch):
    monkeypatch.setenv("HERALD_PRODUCTION", "true")
    monkeypatch.setenv("HERALD_REQUIRE_SIGNED_REGISTRY", "true")
    monkeypatch.setenv("HERALD_REGISTRY_PUBKEY", "11" * 32)
    monkeypatch.setenv("HERALD_REGISTRY_PATH", "/signed/registry.json")
    monkeypatch.setenv("HERALD_REGISTRY_AUTHORITY_HOTKEY", "5Authority")
    monkeypatch.setattr(
        "herald.validator.news.registry.load_registry",
        lambda *args, **kwargs: SimpleNamespace(version_id=2),
    )
    monkeypatch.setattr(
        "herald.validator.news.chain.get_commitments_with_block",
        lambda subtensor, netuid: {"5Authority": ("HRLDREG|2|hash|100", 90)},
    )
    subtensor = SimpleNamespace(get_current_block=lambda: 120)
    from herald.miner.cli import _registry_version
    with pytest.raises(SystemExit, match="stale"):
        _registry_version(1, subtensor=subtensor, network="finney", netuid=69)
    assert _registry_version(None, subtensor=subtensor, network="finney", netuid=69) == 2


def test_snapshot_fetch_failure_is_fail_closed(monkeypatch, tmp_path):
    store = ClaimStore(str(tmp_path / "claims.json"))
    onchain = store.add(
        brief_id="b1", target_outlet_id="nyt", claimer_hotkey="hkA",
        bond_atto=0, version_id=2,
    )
    monkeypatch.setattr("httpx.get", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("offline")))
    args = SimpleNamespace(
        snapshot_file=None, no_snapshot=False, url="https://example.com/article",
        store=store.path, commit=onchain,
    )
    with pytest.raises(SystemExit, match="explicitly accept"):
        cmd_claim(args)
    assert store.get(onchain)["article_url"] is None


def test_no_snapshot_is_an_explicit_override(tmp_path):
    store = ClaimStore(str(tmp_path / "claims.json"))
    onchain = store.add(
        brief_id="b1", target_outlet_id="nyt", claimer_hotkey="hkA",
        bond_atto=0, version_id=2,
    )
    args = SimpleNamespace(
        snapshot_file=None, no_snapshot=True, url="https://example.com/article",
        store=store.path, commit=onchain,
    )
    cmd_claim(args)
    assert ClaimStore(store.path).get(onchain)["article_url"] == args.url


def test_claim_refuses_superseded_commitment(tmp_path):
    store = ClaimStore(str(tmp_path / "claims.json"))
    old = store.add(
        brief_id="b1", target_outlet_id="nyt", claimer_hotkey="hkA",
        bond_atto=0, version_id=2,
    )
    store.activate_commitment(old)
    current = store.add(
        brief_id="b2", target_outlet_id="nyt", claimer_hotkey="hkA",
        bond_atto=0, version_id=2,
    )
    store.activate_commitment(current)
    args = SimpleNamespace(
        snapshot_file=None, no_snapshot=True, url="https://example.com/article",
        store=store.path, commit=old,
    )
    with pytest.raises(SystemExit, match="does not own"):
        cmd_claim(args)
    assert ClaimStore(store.path).get(old)["article_url"] is None
