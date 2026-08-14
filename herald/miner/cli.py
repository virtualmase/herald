"""Operator CLI: read briefs, commit to an outlet, attach the published URL."""

import argparse
import os

import bittensor as bt

from herald.miner.claim_store import ClaimStore
from herald.miner.commit import resubmit_commitment, submit_commitment
from herald.validator.utils.briefs import get_briefs


def _enabled(name: str) -> bool:
    return os.getenv(name, "").lower() in ("1", "true", "yes")


def _registry_version(explicit_version=None, *, subtensor=None, network=None, netuid=None) -> int:
    """Resolve a commitment version from a locally verified signed registry.

    Development tools may pass an explicit version for fixtures.  Production always verifies the
    configured edition and rejects an explicit stale value; an omitted version is never guessed
    from the unsigned bundled development registry.
    """
    production = _enabled("HERALD_PRODUCTION")
    if explicit_version is not None and not production:
        return int(explicit_version)

    missing = []
    if not _enabled("HERALD_REQUIRE_SIGNED_REGISTRY"):
        missing.append("HERALD_REQUIRE_SIGNED_REGISTRY=true")
    if not os.getenv("HERALD_REGISTRY_PUBKEY"):
        missing.append("HERALD_REGISTRY_PUBKEY")
    if not (os.getenv("HERALD_REGISTRY_PATH") or os.getenv("HERALD_REGISTRY_ENDPOINT")):
        missing.append("HERALD_REGISTRY_PATH or HERALD_REGISTRY_ENDPOINT")
    authority = os.getenv("HERALD_REGISTRY_AUTHORITY_HOTKEY")
    if production and not authority:
        missing.append("HERALD_REGISTRY_AUTHORITY_HOTKEY")
    if missing:
        raise SystemExit(
            "cannot resolve a safe registry version; configure " + ", ".join(missing)
            + " (or pass --version explicitly for non-production development only)"
        )

    from herald.validator.news.registry import load_registry

    try:
        if production:
            if subtensor is None:
                raise ValueError("a live subtensor connection is required to verify the registry anchor")
            from herald.validator.news.chain import get_commitments_with_block

            record = get_commitments_with_block(subtensor, int(netuid)).get(authority)
            if record is None:
                raise ValueError("registry authority has no on-chain commitment")
            anchor = record[0] if isinstance(record, tuple) else record
            registry = load_registry(
                anchor,
                require_anchor=True,
                current_block=subtensor.get_current_block(),
                network=str(network),
                netuid=int(netuid),
            )
        else:
            registry = load_registry()
        current = int(registry.version_id)
    except Exception as exc:
        raise SystemExit(f"signed registry verification failed: {exc}") from exc
    if current <= 0:
        raise SystemExit("signed registry has an invalid version_id")
    if explicit_version is not None and int(explicit_version) != current:
        raise SystemExit(
            f"--version {explicit_version} is stale; the verified registry version is {current}"
        )
    return current


def cmd_briefs(args):
    for b in get_briefs():
        print(f"{b['id']}\t{b.get('title', '')}\t{b.get('start_date')}..{b.get('end_date')}")


def _build_evidence(args) -> dict:
    """Attribution evidence: pre-publication knowledge hashed into the commitment (see
    herald/evidence.py). Text proof (draft or quote) pays full; byline+window pays 0.7x;
    a bare commit pays the level-0 multiplier."""
    evidence = {}
    if args.text_file:
        with open(args.text_file, "r", encoding="utf-8") as f:
            evidence["text"] = f.read()
    elif args.quote:
        evidence["text"] = args.quote
    if args.author:
        evidence["author"] = args.author
    if args.window:
        try:
            start, end = args.window.split(":")
        except ValueError:
            raise SystemExit("--window must be START:END, e.g. 2026-07-10:2026-07-20")
        evidence["window"] = [start, end]
    return evidence


def cmd_commit(args):
    evidence = _build_evidence(args)
    subtensor = bt.Subtensor(network=args.network)
    version = _registry_version(
        args.version, subtensor=subtensor, network=args.network, netuid=args.netuid,
    )
    wallet = bt.Wallet(name=args.wallet_name, hotkey=args.hotkey)
    onchain = submit_commitment(
        subtensor, wallet, args.netuid, ClaimStore(args.store),
        brief_id=args.brief, target_outlet_id=args.outlet,
        # v2 commitments retain this field in their hash/wire shape. It is reserved at zero;
        # subnet registration burn is the miner's participation cost.
        bond_atto=0, version_id=version,
        evidence=evidence,
        replace_active=getattr(args, "replace_active", False),
    )
    if evidence.get("text"):
        level = "2 (text proof)"
    elif evidence.get("author") and evidence.get("window"):
        level = "1 (byline + window)"
    else:
        level = "0 (bare — pays the reduced level-0 multiplier)"
    print(f"committed: {onchain}")
    print(f"evidence level if it verifies at claim: {level}")


def cmd_claim(args):
    store = ClaimStore(args.store)
    current = store.current_commitment()
    if current != args.commit:
        raise SystemExit(
            f"commitment {args.commit} does not own the tracked hotkey slot ({current or 'none'}); "
            "refusing to attach a claim that cannot be served"
        )
    # Snapshot the article's extracted text with the claim: validators anchor it against their
    # own fetch, then run the content checks on these identical bytes so the whole fleet grades
    # the claim the same way (no per-validator page-variant forks).
    snapshot = None
    if args.snapshot_file:
        with open(args.snapshot_file, "r", encoding="utf-8") as f:
            snapshot = f.read()
        if not isinstance(snapshot, str) or not snapshot.strip():
            raise SystemExit("snapshot file is empty; provide extracted article text or use --no-snapshot explicitly")
    elif not args.no_snapshot:
        try:
            import httpx

            from herald.validator.news.fetch import _extract_text

            resp = httpx.get(args.url, timeout=20.0, follow_redirects=True,
                             headers={"User-Agent": "Mozilla/5.0 (herald-miner)"})
            resp.raise_for_status()
            snapshot = _extract_text(resp.text)
        except Exception as e:
            raise SystemExit(
                f"snapshot fetch failed ({e}); retry, use --snapshot-file, or explicitly accept reduced "
                "verifiability with --no-snapshot"
            ) from e
        if not isinstance(snapshot, str) or not snapshot.strip():
            raise SystemExit(
                "snapshot extraction produced no article text; use --snapshot-file or explicitly use --no-snapshot"
            )
    store.set_article_url(args.commit, args.url, snapshot_text=snapshot)
    suffix = " (with page snapshot)" if snapshot else ""
    if store.is_active_commitment(args.commit):
        print("article url attached; the miner will serve this claim" + suffix)
    else:
        print("article url attached locally, but the commitment is not chain-confirmed; resubmit it before serving"
              + suffix)


def cmd_resubmit(args):
    wallet = bt.Wallet(name=args.wallet_name, hotkey=args.hotkey)
    subtensor = bt.Subtensor(network=args.network)
    onchain = resubmit_commitment(
        subtensor, wallet, args.netuid, ClaimStore(args.store), args.commit,
    )
    print(f"resubmitted: {onchain}")


def cmd_list(args):
    for onchain, rec in ClaimStore(args.store)._records.items():
        print(
            f"{onchain}\t{rec.get('slot_state', 'legacy')}\t{rec['brief_id']}\t"
            f"{rec['target_outlet_id']}\t{rec['article_url']}"
        )


def cmd_pull_reveals(args):
    """Pull reveals posted to the brief board (e.g. from the dashboard) into the local store."""
    import httpx

    headers = {"X-Reveals-Token": args.token} if args.token else {}
    resp = httpx.get(f"{args.url.rstrip('/')}/reveals", headers=headers, timeout=10.0)
    resp.raise_for_status()
    store = ClaimStore(args.store)
    imported = 0
    for reveal in resp.json():
        try:
            store.import_record(reveal)
            imported += 1
        except (KeyError, ValueError) as e:
            print(f"skip {reveal.get('onchain', '?')}: {e}")
    print(f"imported {imported} reveal(s) into {args.store}")


def build_parser():
    p = argparse.ArgumentParser(prog="herald-miner")
    p.add_argument("--store", default=os.getenv("HERALD_CLAIM_STORE", "claims.json"))
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("briefs").set_defaults(func=cmd_briefs)

    c = sub.add_parser("commit")
    c.add_argument("--brief", required=True)
    c.add_argument("--outlet", required=True)
    c.add_argument(
        "--version", type=int, default=None,
        help="registry version; production verifies this against the configured signed registry",
    )
    c.add_argument("--netuid", type=int, default=69)
    c.add_argument("--network", default="finney")
    c.add_argument("--wallet-name", dest="wallet_name", default="default")
    c.add_argument("--hotkey", default="default")
    c.add_argument(
        "--replace-active", action="store_true",
        help="replace the hotkey's tracked commitment slot only after canonical acceptance",
    )
    # Attribution evidence — hashed into the commitment, revealed + graded at claim.
    c.add_argument("--text-file", dest="text_file", default=None,
                   help="draft article text you expect to appear (level-2 text proof)")
    c.add_argument("--quote", default=None,
                   help="inline quote you supplied, instead of --text-file")
    c.add_argument("--author", default=None, help="expected byline (level 1, with --window)")
    c.add_argument("--window", default=None,
                   help="expected publish window START:END (YYYY-MM-DD), span <= 7 days")
    c.set_defaults(func=cmd_commit)

    rs = sub.add_parser("resubmit")
    rs.add_argument("--commit", required=True,
                    help="exact locally stored HRLD commitment to retry")
    rs.add_argument("--netuid", type=int, default=69)
    rs.add_argument("--network", default="finney")
    rs.add_argument("--wallet-name", dest="wallet_name", default="default")
    rs.add_argument("--hotkey", default="default")
    rs.set_defaults(func=cmd_resubmit)

    cl = sub.add_parser("claim")
    cl.add_argument("--commit", required=True)
    cl.add_argument("--url", required=True)
    cl.add_argument("--snapshot-file", dest="snapshot_file", default=None,
                    help="attach this text file as the page snapshot instead of fetching")
    cl.add_argument("--no-snapshot", dest="no_snapshot", action="store_true",
                    help="claim without a page snapshot (validators fall back to their own fetch)")
    cl.set_defaults(func=cmd_claim)

    sub.add_parser("list").set_defaults(func=cmd_list)

    pr = sub.add_parser("pull-reveals")
    pr.add_argument("--url", required=True, help="brief board base URL")
    pr.add_argument("--token", default=None, help="HERALD_REVEALS_TOKEN (if the board requires it)")
    pr.set_defaults(func=cmd_pull_reveals)
    return p


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
