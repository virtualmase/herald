"""Submit a commitment on chain and record its reveal locally."""

from .claim_store import ClaimStore


class CommitmentSubmissionError(RuntimeError):
    """The commitment extrinsic did not report successful submission."""


def _submission_succeeded(result) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, (tuple, list)) and result:
        return bool(result[0])
    if isinstance(result, dict):
        for key in ("success", "is_success", "ok"):
            if key in result:
                return bool(result[key])
    if hasattr(result, "is_success"):
        value = result.is_success
        return bool(value() if callable(value) else value)
    # Unknown/None SDK responses are not sufficient evidence that a mainnet write succeeded.
    return False


def _submit_and_activate(subtensor, wallet, netuid: int, store: ClaimStore, onchain: str) -> None:
    try:
        result = subtensor.set_commitment(wallet, netuid, onchain)
    except Exception as exc:
        store.mark_submission_failed(onchain)
        raise CommitmentSubmissionError(f"commitment extrinsic raised {type(exc).__name__}: {exc}") from exc
    if not _submission_succeeded(result):
        store.mark_submission_failed(onchain)
        raise CommitmentSubmissionError(f"commitment extrinsic did not succeed: {result!r}")
    try:
        store.activate_commitment(onchain)
    except Exception as exc:
        raise CommitmentSubmissionError(
            "commitment extrinsic succeeded but local slot activation failed; do not create a new "
            f"commitment—repair the store and resubmit this exact value: {onchain}"
        ) from exc


def submit_commitment(
    subtensor, wallet, netuid: int, store: ClaimStore,
    *, brief_id: str, target_outlet_id: str, bond_atto: int, version_id: int,
    evidence: dict = None, replace_active: bool = False,
) -> str:
    store.assert_can_submit(replace_active=replace_active)
    onchain = store.add(
        brief_id=brief_id,
        target_outlet_id=target_outlet_id,
        claimer_hotkey=wallet.hotkey.ss58_address,
        bond_atto=bond_atto,
        version_id=version_id,
        evidence=evidence,
    )
    # bittensor 10.x renamed subtensor.commit(...) -> set_commitment(...) (both call
    # publish_metadata_extrinsic, hotkey-signed, writing Commitments.CommitmentOf).
    _submit_and_activate(subtensor, wallet, netuid, store, onchain)
    return onchain


def resubmit_commitment(
    subtensor, wallet, netuid: int, store: ClaimStore, onchain: str,
) -> str:
    """Retry an exact locally recorded commitment without creating a new nonce.

    A record is written before the first chain submission so its reveal can survive a
    transient RPC/extrinsic failure.  Only the hotkey that created that record may retry it.
    """
    record = store.get(onchain)
    if record is None:
        raise ValueError(f"unknown commitment: {onchain}")
    owner = record["claimer_hotkey"]
    hotkey = wallet.hotkey.ss58_address
    if owner != hotkey:
        raise ValueError(f"commitment belongs to hotkey {owner}, not {hotkey}")
    _submit_and_activate(subtensor, wallet, netuid, store, onchain)
    return onchain
