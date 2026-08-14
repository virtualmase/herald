"""Fail-closed configuration checks for production neurons."""

import ipaddress
import json
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit


class ProductionConfigurationError(RuntimeError):
    pass


_UNSET = object()


def _enabled(env, name: str) -> bool:
    return str(env.get(name, "")).lower() in ("1", "true", "yes")


def _unsafe_literal_host(value: str) -> bool:
    """Reject local names and non-global IP literals without performing DNS/network I/O."""
    host = (urlsplit(value).hostname or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        # RFC 6874 scoped IPv6 literals may include a zone id; their address component is still
        # link-local/private and must not evade the literal-IP check.
        return not ipaddress.ip_address(host.split("%", 1)[0]).is_global
    except ValueError:
        return False  # A non-local DNS name; runtime fetch code still applies SSRF resolution guards.


def _resolve_host_ips(host: str) -> set[str]:
    """Resolve all addresses used by a configured service endpoint."""
    return {
        row[4][0].split("%", 1)[0]
        for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    }


def _public_https_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
    except (TypeError, ValueError):
        return False
    if not (
        parsed.scheme == "https"
        and parsed.hostname
        and parsed.username is None
        and parsed.password is None
        and not _unsafe_literal_host(value)
    ):
        return False
    host = parsed.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return True  # A literal already passed the global-address check above.
    except ValueError:
        pass
    try:
        addresses = _resolve_host_ips(host)
        return bool(addresses) and all(ipaddress.ip_address(ip).is_global for ip in addresses)
    except (OSError, TypeError, ValueError):
        return False


def _load_registry(env) -> tuple[dict | None, str | None]:
    path = env.get("HERALD_REGISTRY_PATH")
    if not path:
        return None, "HERALD_REGISTRY_PATH is required"
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError):
        return None, "HERALD_REGISTRY_PATH must point to a readable registry"


def _valid_ed25519_public_key(value: str) -> bool:
    try:
        return len(bytes.fromhex(value or "")) == 32
    except (TypeError, ValueError):
        return False


def _public_ip(value: str) -> bool:
    try:
        return ipaddress.ip_address(str(value)).is_global
    except (TypeError, ValueError):
        return False


def miner_environment_errors(
    env=None, *, network: str = None, netuid: int = None,
    dev_mode=_UNSET, disable_auto_update=_UNSET, external_ip=_UNSET,
    claim_store=_UNSET,
) -> list[str]:
    """Fail-closed production checks for the miner's wallet-facing runtime."""
    env = os.environ if env is None else env
    errors = []
    network = str(network or env.get("SUBTENSOR_NETWORK", ""))
    try:
        configured_netuid = int(netuid if netuid is not None else env.get("NETUID", "-1"))
        production_netuid = int(env.get("HERALD_PRODUCTION_NETUID", "69"))
    except (TypeError, ValueError):
        configured_netuid, production_netuid = -1, 69
    if network != "finney":
        errors.append("production miners must use the finney network")
    if configured_netuid != production_netuid:
        errors.append(f"production miners must use netuid {production_netuid}")

    actual_dev_mode = _enabled(env, "DEV_MODE") if dev_mode is _UNSET else bool(dev_mode)
    if actual_dev_mode:
        errors.append("dev mode must be disabled for production miners")
    updates_disabled = (
        _enabled(env, "DISABLE_AUTO_UPDATE")
        if disable_auto_update is _UNSET else bool(disable_auto_update)
    )
    if not updates_disabled:
        errors.append("automatic updates must be disabled for production miners")

    announced_ip = env.get("AXON_EXTERNAL_IP", "") if external_ip is _UNSET else external_ip
    if not announced_ip or not _public_ip(announced_ip):
        errors.append("AXON_EXTERNAL_IP must be an explicit publicly routable IP address")
    try:
        port = int(env.get("AXON_EXTERNAL_PORT", env.get("PORT", "8091")))
        if not 1 <= port <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("AXON_EXTERNAL_PORT must be an integer between 1 and 65535")

    if not _enabled(env, "HERALD_REQUIRE_SIGNED_BRIEFS"):
        errors.append("signed briefs must be required for production miners")
    if not _valid_ed25519_public_key(env.get("HERALD_BRIEFS_PUBKEY", "")):
        errors.append("HERALD_BRIEFS_PUBKEY must be a 32-byte hex Ed25519 public key")
    briefs_endpoint = env.get("HERALD_BRIEFS_ENDPOINT", "")
    if not briefs_endpoint:
        errors.append("HERALD_BRIEFS_ENDPOINT is required")
    elif not _public_https_url(briefs_endpoint):
        errors.append("HERALD_BRIEFS_ENDPOINT must be a non-local HTTPS URL")
    try:
        if int(env.get("HERALD_BRIEFS_MAX_AGE", "900")) <= 0:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("HERALD_BRIEFS_MAX_AGE must be a positive number of seconds")

    if not _enabled(env, "HERALD_REQUIRE_SIGNED_REGISTRY"):
        errors.append("signed registry enforcement is required for production miners")
    if not env.get("HERALD_REGISTRY_AUTHORITY_HOTKEY"):
        errors.append("HERALD_REGISTRY_AUTHORITY_HOTKEY is required for production miners")
    registry_pubkey = env.get("HERALD_REGISTRY_PUBKEY", "")
    if not _valid_ed25519_public_key(registry_pubkey):
        errors.append("HERALD_REGISTRY_PUBKEY must be a 32-byte hex Ed25519 public key")
    registry, registry_error = _load_registry(env)
    if registry_error:
        errors.append(registry_error)
    elif registry_pubkey:
        from herald.validator.news.registry_signing import verify
        try:
            valid_signature = verify(registry, registry_pubkey)
        except (TypeError, ValueError):
            valid_signature = False
        if not valid_signature:
            errors.append("registry signature verification failed")
        try:
            if int(registry.get("version_id", 0)) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            errors.append("signed registry must contain a positive version_id")

    configured_store = env.get("HERALD_CLAIM_STORE", "")
    if not configured_store:
        errors.append("HERALD_CLAIM_STORE is required")
    elif not Path(configured_store).is_absolute():
        errors.append("HERALD_CLAIM_STORE must be an absolute path")
    if claim_store is not _UNSET and configured_store:
        if os.path.abspath(str(claim_store)) != os.path.abspath(configured_store):
            errors.append("runtime claim store does not match HERALD_CLAIM_STORE")
    return errors


def validator_environment_errors(
    env=None, *, network: str = None, netuid: int = None,
    actual_consensus: str = None,
) -> list[str]:
    """Static production checks.

    Registration, validator-permit status, and effective stake are live chain properties.  They
    cannot be proven from environment configuration and remain mandatory runtime startup gates.
    """
    env = os.environ if env is None else env
    errors = []
    network = str(network or env.get("SUBTENSOR_NETWORK", ""))
    try:
        configured_netuid = int(netuid if netuid is not None else env.get("NETUID", "-1"))
        production_netuid = int(env.get("HERALD_PRODUCTION_NETUID", "69"))
    except (TypeError, ValueError):
        configured_netuid, production_netuid = -1, 69

    if network != "finney":
        errors.append("production validators must use the finney network")
    if configured_netuid != production_netuid:
        errors.append(f"production validators must use netuid {production_netuid}")
    try:
        if float(env.get("HERALD_MIN_VALIDATOR_STAKE", "0")) < 0:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("HERALD_MIN_VALIDATOR_STAKE must be a non-negative number")
    if _enabled(env, "HERALD_ALLOW_LOCAL_FETCH"):
        errors.append("local fetch must be disabled in production")
    if env.get("HERALD_SIM_PROVIDER_BASE"):
        errors.append("simulator endpoints are forbidden in production")
    if _enabled(env, "HERALD_ALLOW_OPEN_WRITES"):
        errors.append("open writes must be disabled in production")
    for name in (
        "HERALD_NYT_API_BASE", "HERALD_SCRAPINGBEE_BASE",
        "HERALD_SERPAPI_BASE", "HERALD_BRAVE_BASE",
    ):
        if env.get(name) and not _public_https_url(env[name]):
            errors.append(f"{name} must use a public HTTPS endpoint in production")

    if not _enabled(env, "HERALD_REQUIRE_SIGNED_REGISTRY"):
        errors.append("signed registry enforcement is required")
    pubkey = env.get("HERALD_REGISTRY_PUBKEY")
    if not pubkey:
        errors.append("HERALD_REGISTRY_PUBKEY is required")
    if not env.get("HERALD_REGISTRY_AUTHORITY_HOTKEY"):
        errors.append("HERALD_REGISTRY_AUTHORITY_HOTKEY is required")
    registry, registry_error = _load_registry(env)
    if registry_error:
        errors.append(registry_error)
    elif pubkey:
        from herald.validator.news.registry_signing import verify
        try:
            valid_signature = verify(registry, pubkey)
        except (TypeError, ValueError):
            valid_signature = False
        if not valid_signature:
            errors.append("registry signature verification failed")

    if not _enabled(env, "HERALD_REQUIRE_SIGNED_BRIEFS"):
        errors.append("signed briefs must be required in production")
    if not env.get("HERALD_BRIEFS_PUBKEY"):
        errors.append("HERALD_BRIEFS_PUBKEY is required")
    for name in ("HERALD_BRIEFS_ENDPOINT", "HERALD_RESULTS_ENDPOINT"):
        value = env.get(name, "")
        if not value:
            errors.append(f"{name} is required")
        elif not _public_https_url(value):
            errors.append(f"{name} must use a public HTTPS endpoint in production")
    if not env.get("HERALD_RESULTS_TOKEN"):
        errors.append("HERALD_RESULTS_TOKEN is required")

    strategies = [str(outlet.get("fetch", "direct")) for outlet in (registry or {}).get("outlets", [])]
    if any(strategy == "proxy" or strategy.startswith("proxy:") for strategy in strategies):
        if not env.get("SCRAPINGBEE_API_KEY"):
            errors.append("SCRAPINGBEE_API_KEY is required by the signed registry")
    if "api:nyt" in strategies and not env.get("HERALD_NYT_API_KEY"):
        errors.append("HERALD_NYT_API_KEY is required by the signed registry")
    if not (env.get("SERPAPI_API_KEY") or env.get("BRAVE_API_KEY")):
        errors.append("at least one search provider credential is required")

    try:
        quorum = int(env.get("HERALD_QUORUM_THRESHOLD", "1"))
    except (TypeError, ValueError):
        quorum = 0
    if quorum < 1:
        errors.append("HERALD_QUORUM_THRESHOLD must be at least 1")
    search_provider_count = sum(bool(env.get(name)) for name in ("SERPAPI_API_KEY", "BRAVE_API_KEY"))
    fetch_provider_count = 1 + int(bool(env.get("SCRAPINGBEE_API_KEY")))
    if quorum > search_provider_count:
        errors.append(
            f"HERALD_QUORUM_THRESHOLD {quorum} exceeds {search_provider_count} enabled search provider(s)"
        )
    if quorum > fetch_provider_count:
        errors.append(
            f"HERALD_QUORUM_THRESHOLD {quorum} exceeds {fetch_provider_count} enabled fetch provider(s)"
        )
    if any(strategy == "proxy" or strategy.startswith("proxy:") for strategy in strategies) and quorum > 1:
        errors.append(
            "HERALD_QUORUM_THRESHOLD cannot exceed 1 while the signed registry contains proxy-only outlets"
        )

    expected = env.get("HERALD_EXPECTED_CONSENSUS_FP")
    if not expected:
        errors.append("HERALD_EXPECTED_CONSENSUS_FP is required")
    elif actual_consensus is not None and expected != actual_consensus:
        errors.append("validator consensus fingerprint does not match HERALD_EXPECTED_CONSENSUS_FP")
    return errors


def validate_neuron_environment(
    role: str, network: str, netuid: int, env=None, *, actual_consensus: str = None,
    dev_mode=_UNSET, disable_auto_update=_UNSET, external_ip=_UNSET,
    claim_store=_UNSET,
) -> None:
    env = os.environ if env is None else env
    try:
        production_netuid = int(env.get("HERALD_PRODUCTION_NETUID", "69"))
    except (TypeError, ValueError):
        production_netuid = 69
    try:
        scope_netuid = int(netuid if netuid is not None else env.get("NETUID", "-1"))
    except (TypeError, ValueError):
        scope_netuid = -1
    scope_network = str(network or env.get("SUBTENSOR_NETWORK", ""))
    live_scope = scope_network == "finney" and scope_netuid == production_netuid
    if not _enabled(env, "HERALD_PRODUCTION"):
        if live_scope and not _enabled(env, "HERALD_ALLOW_UNSAFE_FINNEY"):
            raise ProductionConfigurationError(
                "finney production-netuid launch requires HERALD_PRODUCTION=true; "
                "HERALD_ALLOW_UNSAFE_FINNEY=true is an explicit unsafe development override"
            )
        return
    if role == "MinerNeuron":
        errors = miner_environment_errors(
            env, network=network, netuid=netuid,
            dev_mode=dev_mode, disable_auto_update=disable_auto_update,
            external_ip=external_ip, claim_store=claim_store,
        )
    elif role != "ValidatorNeuron":
        errors = []
        expected_netuid = int(env.get("HERALD_PRODUCTION_NETUID", "69"))
        if str(network) != "finney":
            errors.append("production neurons must use the finney network")
        if int(netuid) != expected_netuid:
            errors.append(f"production neurons must use netuid {expected_netuid}")
    else:
        if actual_consensus is None:
            from herald.validator.utils.consensus import consensus_fingerprint
            actual_consensus = consensus_fingerprint()
        errors = validator_environment_errors(
            env, network=network, netuid=netuid, actual_consensus=actual_consensus,
        )
    if errors:
        raise ProductionConfigurationError("production preflight failed: " + "; ".join(errors))


def validate_registry_anchor(
    subtensor, netuid: int, env=None, *, commitments_loader=None,
    registry_loader=None, current_block: int = None,
) -> None:
    env = os.environ if env is None else env
    if not _enabled(env, "HERALD_PRODUCTION"):
        return
    if commitments_loader is None:
        from herald.validator.news.chain import get_commitments_with_block
        commitments_loader = get_commitments_with_block
    if registry_loader is None:
        from herald.validator.news.registry import load_registry
        registry_loader = load_registry
    authority = env.get("HERALD_REGISTRY_AUTHORITY_HOTKEY", "")
    commitments = commitments_loader(subtensor, netuid)
    record = commitments.get(authority)
    if record is None:
        raise ProductionConfigurationError("registry authority has no on-chain commitment")
    anchor = record[0] if isinstance(record, tuple) else record
    if current_block is None:
        current_block = subtensor.get_current_block()
    try:
        registry_loader(
            anchor,
            require_anchor=True,
            current_block=current_block,
            network="finney",
            netuid=netuid,
        )
    except Exception as exc:
        raise ProductionConfigurationError(f"registry anchor verification failed: {exc}") from exc


def validate_live_validator_readiness(metagraph, uid: int, env=None) -> None:
    """Require the chain's live validator permit and a positive/configured effective stake.

    Static environment checks cannot prove either property. Run this only after the production
    validator has synchronized the metagraph and resolved its registered UID.
    """
    env = os.environ if env is None else env
    if not _enabled(env, "HERALD_PRODUCTION"):
        return
    try:
        permitted = bool(metagraph.validator_permit[uid])
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise ProductionConfigurationError(
            "could not read the validator permit from the synchronized metagraph"
        ) from exc
    if not permitted:
        raise ProductionConfigurationError(
            f"hotkey uid {uid} does not have a live validator permit on the configured subnet"
        )

    stakes = getattr(metagraph, "total_stake", None)
    if stakes is None:
        stakes = getattr(metagraph, "S", None)
    try:
        raw_stake = stakes[uid]
        effective_stake = float(getattr(raw_stake, "tao", raw_stake))
        minimum = float(env.get("HERALD_MIN_VALIDATOR_STAKE", "0"))
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ProductionConfigurationError(
            "could not read effective validator stake from the synchronized metagraph"
        ) from exc
    if minimum < 0:
        raise ProductionConfigurationError("HERALD_MIN_VALIDATOR_STAKE cannot be negative")
    required = max(minimum, 0.0)
    if effective_stake <= 0 or effective_stake < required:
        raise ProductionConfigurationError(
            f"validator effective stake {effective_stake:g} is below the required {required:g}"
        )


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m herald.production")
    parser.add_argument("command", choices=("fingerprint", "check-validator"))
    args = parser.parse_args()
    if args.command == "fingerprint":
        from herald.validator.utils.consensus import consensus_fingerprint
        print(consensus_fingerprint())
        return
    validate_neuron_environment(
        "ValidatorNeuron",
        os.environ.get("SUBTENSOR_NETWORK", ""),
        int(os.environ.get("NETUID", "-1")),
    )
    print("production validator preflight passed")


if __name__ == "__main__":
    main()
