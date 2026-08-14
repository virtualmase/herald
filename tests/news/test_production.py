import json

import pytest

from herald.validator.news.registry_signing import generate_keypair, sign


@pytest.fixture(autouse=True)
def _stub_production_dns(monkeypatch):
    # Production URL validation resolves every DNS name and fails if any answer is non-global.
    # Unit tests stay offline and deterministic; individual tests override this for rejection cases.
    monkeypatch.setattr("herald.production._resolve_host_ips", lambda host: {"93.184.216.34"})


def _registry(tmp_path):
    private_key, public_key = generate_keypair()
    data = {
        "version_id": 1,
        "outlets": [
            {"outlet_id": "direct", "tier": 1, "domains": ["direct.example"]},
            {"outlet_id": "proxy", "tier": 2, "domains": ["proxy.example"], "fetch": "proxy"},
            {"outlet_id": "nyt", "tier": 1, "domains": ["nyt.example"], "fetch": "api:nyt"},
        ],
    }
    data["signature"] = sign(data, private_key)
    path = tmp_path / "outlets.signed.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path, public_key


def _valid_env(tmp_path):
    path, public_key = _registry(tmp_path)
    return {
        "HERALD_PRODUCTION": "true",
        "HERALD_PRODUCTION_NETUID": "69",
        "SUBTENSOR_NETWORK": "finney",
        "NETUID": "69",
        "HERALD_REGISTRY_PATH": str(path),
        "HERALD_REGISTRY_PUBKEY": public_key,
        "HERALD_REGISTRY_AUTHORITY_HOTKEY": "5Authority",
        "HERALD_REQUIRE_SIGNED_REGISTRY": "true",
        "HERALD_REQUIRE_SIGNED_BRIEFS": "true",
        "HERALD_BRIEFS_PUBKEY": "11" * 32,
        "HERALD_BRIEFS_ENDPOINT": "https://api.heraldmedia.ai/api/v2/validator/briefs",
        "HERALD_RESULTS_ENDPOINT": "https://api.heraldmedia.ai",
        "HERALD_RESULTS_TOKEN": "results-token",
        "SCRAPINGBEE_API_KEY": "scrapingbee",
        "HERALD_NYT_API_KEY": "nyt",
        "BRAVE_API_KEY": "brave",
        "HERALD_EXPECTED_CONSENSUS_FP": "expected-fingerprint",
    }


def _valid_miner_env(tmp_path):
    path, public_key = _registry(tmp_path)
    return {
        "HERALD_PRODUCTION": "true",
        "HERALD_PRODUCTION_NETUID": "69",
        "SUBTENSOR_NETWORK": "finney",
        "NETUID": "69",
        "DEV_MODE": "false",
        "DISABLE_AUTO_UPDATE": "true",
        "AXON_EXTERNAL_IP": "8.8.8.8",
        "AXON_EXTERNAL_PORT": "8091",
        "HERALD_CLAIM_STORE": "/var/lib/herald/claims.json",
        "HERALD_REQUIRE_SIGNED_BRIEFS": "true",
        "HERALD_BRIEFS_PUBKEY": "11" * 32,
        "HERALD_BRIEFS_MAX_AGE": "900",
        "HERALD_BRIEFS_ENDPOINT": "https://api.heraldmedia.ai/api/v2/validator/briefs",
        "HERALD_REQUIRE_SIGNED_REGISTRY": "true",
        "HERALD_REGISTRY_AUTHORITY_HOTKEY": "5Authority",
        "HERALD_REGISTRY_PATH": str(path),
        "HERALD_REGISTRY_PUBKEY": public_key,
    }


def test_miner_production_environment_accepts_hardened_configuration(tmp_path):
    from herald.production import miner_environment_errors

    assert miner_environment_errors(_valid_miner_env(tmp_path), network="finney", netuid=69) == []


@pytest.mark.parametrize(
    ("update", "expected"),
    [
        ({"DEV_MODE": "true"}, "dev mode"),
        ({"DISABLE_AUTO_UPDATE": "false"}, "automatic updates"),
        ({"AXON_EXTERNAL_IP": "127.0.0.1"}, "publicly routable"),
        ({"AXON_EXTERNAL_IP": "10.0.0.8"}, "publicly routable"),
        ({"AXON_EXTERNAL_IP": "host.example"}, "publicly routable"),
        ({"HERALD_REQUIRE_SIGNED_BRIEFS": "false"}, "signed briefs"),
        ({"HERALD_BRIEFS_MAX_AGE": "0"}, "positive number"),
        ({"HERALD_BRIEFS_ENDPOINT": "http://localhost:8093/briefs"}, "non-local HTTPS"),
        ({"HERALD_REQUIRE_SIGNED_REGISTRY": "false"}, "signed registry"),
        ({"HERALD_REGISTRY_AUTHORITY_HOTKEY": ""}, "HERALD_REGISTRY_AUTHORITY_HOTKEY"),
        ({"HERALD_CLAIM_STORE": "claims.json"}, "absolute path"),
    ],
)
def test_miner_production_environment_rejects_unsafe_settings(tmp_path, update, expected):
    from herald.production import miner_environment_errors

    env = _valid_miner_env(tmp_path)
    env.update(update)
    assert any(expected in error for error in miner_environment_errors(env, network="finney", netuid=69))


def test_miner_production_environment_detects_cli_overrides_and_store_mismatch(tmp_path):
    from herald.production import miner_environment_errors

    errors = miner_environment_errors(
        _valid_miner_env(tmp_path), network="finney", netuid=69,
        dev_mode=True, disable_auto_update=False, external_ip="192.168.1.10",
        claim_store="/tmp/wrong.json",
    )
    assert any("dev mode" in error for error in errors)
    assert any("automatic updates" in error for error in errors)
    assert any("publicly routable" in error for error in errors)
    assert any("does not match" in error for error in errors)


def test_validator_production_environment_accepts_complete_signed_configuration(tmp_path):
    from herald.production import validator_environment_errors

    assert validator_environment_errors(
        _valid_env(tmp_path), actual_consensus="expected-fingerprint",
    ) == []


def test_validator_production_environment_rejects_test_and_simulator_configuration(tmp_path):
    from herald.production import validator_environment_errors

    env = _valid_env(tmp_path)
    env.update({
        "SUBTENSOR_NETWORK": "test",
        "NETUID": "535",
        "HERALD_ALLOW_LOCAL_FETCH": "true",
        "HERALD_SIM_PROVIDER_BASE": "http://localhost:9100",
        "HERALD_RESULTS_ENDPOINT": "http://127.0.0.1:8093",
        "HERALD_ALLOW_OPEN_WRITES": "true",
    })
    errors = validator_environment_errors(env, actual_consensus="different")

    assert any("finney" in error for error in errors)
    assert any("netuid 69" in error for error in errors)
    assert any("local fetch" in error for error in errors)
    assert any("simulator" in error for error in errors)
    assert any("public HTTPS" in error for error in errors)
    assert any("open writes" in error for error in errors)
    assert any("fingerprint" in error for error in errors)


def test_validator_production_environment_requires_strategy_credentials(tmp_path):
    from herald.production import validator_environment_errors

    env = _valid_env(tmp_path)
    for key in ("SCRAPINGBEE_API_KEY", "HERALD_NYT_API_KEY", "BRAVE_API_KEY"):
        env.pop(key)
    errors = validator_environment_errors(env, actual_consensus="expected-fingerprint")

    assert any("SCRAPINGBEE_API_KEY" in error for error in errors)
    assert any("HERALD_NYT_API_KEY" in error for error in errors)
    assert any("search provider" in error for error in errors)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("HERALD_RESULTS_ENDPOINT", "http://api.heraldmedia.ai"),
        ("HERALD_RESULTS_ENDPOINT", "https://127.0.0.1:8093"),
        ("HERALD_RESULTS_ENDPOINT", "https://10.0.0.9"),
        ("HERALD_RESULTS_ENDPOINT", "https://192.0.2.9"),
        ("HERALD_BRIEFS_ENDPOINT", "http://api.heraldmedia.ai/api/v2/validator/briefs"),
        ("HERALD_SERPAPI_BASE", "http://serpapi.com/search.json"),
        ("HERALD_BRAVE_BASE", "https://169.254.169.254/latest/meta-data"),
        ("HERALD_SCRAPINGBEE_BASE", "https://[::1]/api"),
        ("HERALD_NYT_API_BASE", "https://user:secret@api.nytimes.com/search"),
    ],
)
def test_validator_production_environment_rejects_insecure_endpoints(tmp_path, name, value):
    from herald.production import validator_environment_errors

    env = _valid_env(tmp_path)
    env[name] = value
    errors = validator_environment_errors(env, actual_consensus="expected-fingerprint")
    assert any(name in error and "public HTTPS" in error for error in errors)


@pytest.mark.parametrize("name", ["HERALD_RESULTS_ENDPOINT", "HERALD_SERPAPI_BASE"])
def test_validator_production_environment_rejects_dns_name_with_unsafe_answer(tmp_path, monkeypatch, name):
    from herald.production import validator_environment_errors

    monkeypatch.setattr(
        "herald.production._resolve_host_ips",
        lambda host: {"93.184.216.34", "10.0.0.8"} if host == "provider.example" else {"93.184.216.34"},
    )
    env = _valid_env(tmp_path)
    env[name] = "https://provider.example"
    errors = validator_environment_errors(env, actual_consensus="expected-fingerprint")
    assert any(name in error and "public HTTPS" in error for error in errors)


def test_validator_production_environment_rejects_dns_failure(tmp_path, monkeypatch):
    from herald.production import validator_environment_errors

    def unavailable(_host):
        raise socket.gaierror("DNS unavailable")

    import socket
    monkeypatch.setattr("herald.production._resolve_host_ips", unavailable)
    errors = validator_environment_errors(_valid_env(tmp_path), actual_consensus="expected-fingerprint")
    assert any("public HTTPS" in error for error in errors)


def test_validator_production_environment_validates_provider_quorum(tmp_path):
    from herald.production import validator_environment_errors

    env = _valid_env(tmp_path)
    env["HERALD_QUORUM_THRESHOLD"] = "0"
    errors = validator_environment_errors(env, actual_consensus="expected-fingerprint")
    assert any("at least 1" in error for error in errors)

    env["HERALD_QUORUM_THRESHOLD"] = "2"
    errors = validator_environment_errors(env, actual_consensus="expected-fingerprint")
    assert any("exceeds 1 enabled search" in error for error in errors)
    assert any("proxy-only outlets" in error for error in errors)


def test_validator_production_environment_rejects_invalid_minimum_stake(tmp_path):
    from herald.production import validator_environment_errors

    env = _valid_env(tmp_path)
    env["HERALD_MIN_VALIDATOR_STAKE"] = "not-a-number"
    errors = validator_environment_errors(env, actual_consensus="expected-fingerprint")
    assert any("HERALD_MIN_VALIDATOR_STAKE" in error for error in errors)


def test_finney_scope_requires_production_mode_or_explicit_unsafe_override():
    from herald.production import ProductionConfigurationError, validate_neuron_environment

    env = {"HERALD_PRODUCTION": "false", "HERALD_PRODUCTION_NETUID": "69"}
    with pytest.raises(ProductionConfigurationError, match="requires HERALD_PRODUCTION=true"):
        validate_neuron_environment("MinerNeuron", "finney", 69, env)

    env["HERALD_ALLOW_UNSAFE_FINNEY"] = "true"
    validate_neuron_environment("MinerNeuron", "finney", 69, env)


def test_production_validator_check_raises_one_actionable_error(tmp_path):
    from herald.production import ProductionConfigurationError, validate_neuron_environment

    env = _valid_env(tmp_path)
    env["HERALD_REQUIRE_SIGNED_BRIEFS"] = "false"
    with pytest.raises(ProductionConfigurationError, match="signed briefs"):
        validate_neuron_environment(
            "ValidatorNeuron", "finney", 69, env,
            actual_consensus="expected-fingerprint",
        )


def test_production_registry_anchor_check_fails_closed(tmp_path):
    from herald.production import ProductionConfigurationError, validate_registry_anchor

    env = _valid_env(tmp_path)
    with pytest.raises(ProductionConfigurationError, match="no on-chain commitment"):
        validate_registry_anchor(
            object(), 69, env,
            commitments_loader=lambda _subtensor, _netuid: {},
            registry_loader=lambda *_args, **_kwargs: pytest.fail("registry must not load"),
        )


def test_production_registry_anchor_check_verifies_the_live_edition(tmp_path):
    from herald.production import validate_registry_anchor

    env = _valid_env(tmp_path)
    calls = []
    validate_registry_anchor(
        object(), 69, env,
        commitments_loader=lambda _subtensor, _netuid: {
            "5Authority": ("HRLDREG|1|abc|100", 90),
        },
        registry_loader=lambda anchor, **kwargs: calls.append((anchor, kwargs)),
        current_block=120,
    )
    assert calls == [("HRLDREG|1|abc|100", {
        "require_anchor": True, "current_block": 120,
        "network": "finney", "netuid": 69,
    })]


def test_live_validator_readiness_requires_permit_and_stake():
    from types import SimpleNamespace

    from herald.production import ProductionConfigurationError, validate_live_validator_readiness

    env = {"HERALD_PRODUCTION": "true", "HERALD_MIN_VALIDATOR_STAKE": "100"}
    validate_live_validator_readiness(
        SimpleNamespace(validator_permit=[True], total_stake=[150.0]), 0, env,
    )
    with pytest.raises(ProductionConfigurationError, match="permit"):
        validate_live_validator_readiness(
            SimpleNamespace(validator_permit=[False], total_stake=[150.0]), 0, env,
        )
    with pytest.raises(ProductionConfigurationError, match="below"):
        validate_live_validator_readiness(
            SimpleNamespace(validator_permit=[True], total_stake=[99.0]), 0, env,
        )
