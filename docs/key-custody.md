# Key custody without seed handling

Herald can be operated without asking a human operator—or an AI coding session—to read, copy, or
retain a seed phrase. This is a custody and deployment property, not a feature of Codex login.
Codex authentication may identify the person using a development session, but it is not a wallet,
hardware security module, transaction signer, or independent authorization factor.

## Supported model

Use two separate custody lanes:

1. **Coldkey lane:** keep every coldkey private key off neuron hosts. Prefer a Bittensor multisig
   whose signers are held by separate people or devices. Registration, stake, transfer, and key
   rotation require the configured threshold. Herald hosts receive only `coldkeypub.txt`.
2. **Hotkey lane:** keep each operational hotkey as a role-specific secret in AWS Secrets Manager
   or Google Secret Manager. A miner and validator must not share a hotkey. Give the VM identity
   read access to exactly one hotkey secret and no permission to enumerate, update, or delete
   secrets.

Bittensor wallets use SR25519 by default. AWS KMS and Google Cloud KMS currently offer Ed25519 but
not SR25519 signing, and the Bittensor SDK expects a local wallet keypair for normal neuron
extrinsics. Therefore, treating a KMS asymmetric signing key as a drop-in Bittensor hotkey is not a
supported launch path. The practical near-term model is KMS-encrypted secret storage plus a
short-lived runtime copy. A true non-exportable remote signer would require a separately reviewed
Bittensor wallet/signing adapter.

## Approval boundary

Keep the useful behavior of the existing operator worksheet:

- Codex may prepare a machine-readable intent containing the operation, network, netuid, hotkey
  address, maximum spend, expiry, expected chain state, and a unique nonce.
- A cloud-native approval step authenticated with MFA approves that exact digest. On AWS, use IAM
  Identity Center plus a tightly scoped role or an audited deployment workflow; on GCP, use
  Workforce Identity plus a dedicated service account.
- The approval service issues a short-lived deployment authorization. It does not return secret
  bytes to Codex and it never treats chat text alone as a signature.
- Routine miner commitments and validator weight submissions are automatic hotkey operations after
  deployment. Coldkey operations remain threshold-approved and out of band.

This preserves “approve from the Codex workflow” as user experience while making cloud identity,
MFA, expiry, scope, and audit logs the actual security boundary.

## Ephemeral runtime path

The recommended cloud bootstrap is:

1. The VM instance role reads its one hotkey object and public files from the secret manager.
2. A root-owned bootstrap unit writes them directly to a dedicated host tmpfs with mode `0600` for
   the hotkey. It must not print content, enable shell tracing, place values in command arguments, or
   export them as environment variables.
3. Start Compose with `deploy/docker-compose.custodied-wallet.yml`. The overlay replaces the named
   wallet volume with a 16 MiB container tmpfs and mounts the three source files as read-only Docker
   secrets.
4. `entrypoint.sh` atomically installs the wallet files with a restrictive umask, clears deprecated
   secret environment variables, and starts the neuron as the unprivileged `herald` user.
5. Keep the root-owned host tmpfs mounted only while the container is running because local Docker
   Compose implements secrets as read-only bind mounts. A supervisor wipes the source files and
   unmounts that tmpfs after the stack stops. Rebooting the host requires a fresh, audited retrieval;
   stopping the container destroys its separate wallet tmpfs.

Compose validation example (paths must already exist on a root-owned tmpfs):

```bash
HERALD_HOTKEY_FILE=/run/herald-secrets/hotkey \
HERALD_HOTKEYPUB_FILE=/run/herald-secrets/hotkeypub \
HERALD_COLDKEYPUB_FILE=/run/herald-secrets/coldkeypub \
docker compose -f docker-compose.yml \
  -f deploy/docker-compose.custodied-wallet.yml config --quiet
```

Do not use `HOTKEY_DATA`, paste a seed into chat, commit a wallet file, place secret values in a
shell command, or grant Codex/cloud CI general `GetSecretValue` access.

## Recovery and rotation

- Replicate the hotkey secret to a second region or account with a separate recovery role. Test a
  network-isolated restore quarterly without printing the key.
- Alert on every secret read, policy change, failed retrieval, and deletion request. Require a
  recovery window for deletion.
- Rotate by registering a new role-specific hotkey through the coldkey multisig, deploy the new
  secret, verify it, then revoke the old hotkey. Never overwrite the only recoverable copy first.
- If the secret manager, audit trail, or instance identity is compromised, stop the neuron and
  rotate the hotkey from the coldkey lane. A hotkey must never control treasury funds.

No custody system can provide both “nobody can ever recover the key” and reliable disaster recovery.
The design above makes the seed invisible during normal operation while preserving an audited,
access-controlled recovery path.
