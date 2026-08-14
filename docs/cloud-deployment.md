# Herald cloud deployment runbook

This runbook covers one dedicated Linux VM per Herald neuron. It does not create wallets, register
hotkeys, spend TAO, set weights, or provision cloud resources. Those actions remain explicit operator
steps after the offline launch gate passes.

## Recommendation

Use **AWS EC2 as the default production target**. Herald already has a native CloudWatch logging
handler, and EC2 plus encrypted EBS, Elastic IP, Secrets Manager, and Systems Manager form the
shortest supported path. GCP Compute Engine is a sound equivalent when the operating team already
standardizes on GCP; its Ops Agent and Secret Manager are strong, but adopting it does not currently
remove any Herald integration work.

Do not co-locate miner and validator wallets. A miner and validator have different exposure,
capacity, credentials, and recovery requirements; deploy separate instances, disks, service
identities, firewall rules, Compose projects, and backups.

| Profile | Herald minimum | AWS starting size | GCP starting size | Persistent data disk |
|---|---:|---|---|---:|
| Miner | 2 vCPU / 4 GB | `m7i-flex.large` (2 vCPU / 8 GiB) | `e2-standard-2` (2 vCPU / 8 GB) | 30 GB |
| Validator | 2 vCPU / 8 GB; 4 vCPU recommended | `m7i-flex.xlarge` (4 vCPU / 16 GiB) | `e2-standard-4` (4 vCPU / 16 GB) | 60 GB |

These are conservative CPU-only starting points, not performance guarantees. Herald validation is
network-I/O heavy and needs no GPU. Resize after measuring CPU, memory, disk growth, Axon latency,
claim volume, and provider API latency. AWS publishes current instance specifications in its
[general-purpose instance table](https://docs.aws.amazon.com/ec2/latest/instancetypes/gp.html);
GCP describes E2 and its other general-purpose families in the
[Compute Engine machine guide](https://cloud.google.com/compute/docs/general-purpose-machines).

## Shared architecture and security baseline

1. Use a dedicated VPC/project and one public subnet for each externally reachable neuron. Attach a
   reserved static address and set `AXON_EXTERNAL_IP` to it. Bittensor Axons are the servers that
   receive signed Synapse traffic, so the announced address and port must remain reachable; see
   [Understanding Neurons](https://docs.learnbittensor.org/learn/neurons) and the
   [Axon API](https://docs.learnbittensor.org/python-api/html/autoapi/bittensor/core/axon/).
2. Permit inbound TCP **8091** to a miner and TCP **8092** to a validator. Open no port range.
   Prefer provider-native session access (AWS Systems Manager or GCP IAP); if SSH is unavoidable,
   allow TCP 22 only from the operator's fixed `/32` or corporate VPN.
3. Validators initiate connections to miner Axons at their advertised ports and fetch public web
   evidence. Keep outbound TCP available to advertised Axon ports and TCP 80/443; do not impose a
   narrow egress rule without measuring the live metagraph. Permit DNS and platform time sync.
4. Put wallet/runtime state on a separate encrypted persistent disk. Snapshot it on a schedule and
   test restore into an isolated host. Never snapshot or upload a coldkey private file because it
   must never reach the neuron host.
5. Use a dedicated instance role/service account. Grant only logging, monitoring, and read access to
   the exact secrets needed by that role. Do not store long-lived cloud credentials on disk.
6. Deploy a reviewed image digest. `PYTHON_IMAGE` can also be set to a digest-pinned base during the
   build. Runtime automatic Git updates stay disabled; roll forward by deploying a new reviewed
   image and roll back by digest.

Bittensor documents that the coldkey is for high-security custody while the hotkey handles
operational mining/validation, and that hotkeys are not encrypted at rest by default. See
[Bittensor tools](https://docs.learnbittensor.org/concepts/tools),
[Wallet and Keyfile](https://docs.learnbittensor.org/keys/btwallet/wallet-class), and its
[multisig coldkey guidance](https://docs.learnbittensor.org/keys/multisig). Use a hardware-backed or
multisig coldkey workflow away from the VM.

## AWS profile

- Allocate an Elastic IP in the same network border group as the instance and associate it with the
  primary network interface. AWS notes that all public IPv4/Elastic IP addresses are charged; see
  [Associate an Elastic IP](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/working-with-eips.html).
- Create a role-specific security group. AWS recommends exact source ranges for SSH and avoiding
  broad port ranges; see [VPC security-group best practices](https://docs.aws.amazon.com/vpc/latest/userguide/vpc-security-groups.html).
- Use a gp3 EBS data volume, enable account-level EBS encryption by default, and select a KMS key
  whose policy is limited to the deployment role. Encrypted EBS protects volumes, snapshots, and
  data between the instance and volume; see [Amazon EBS encryption](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-encryption.html).
- Store API tokens and the first-boot hotkey/public files as separate Secrets Manager secrets. Give
  the instance role `GetSecretValue` only for those ARNs. AWS recommends IAM least privilege and
  rotation in [Secrets Manager best practices](https://docs.aws.amazon.com/secretsmanager/latest/userguide/best-practices.html).
- Materialize first-boot wallet files into a root-owned tmpfs directory, point
  `HERALD_HOTKEY_FILE`, `HERALD_HOTKEYPUB_FILE`, and `HERALD_COLDKEYPUB_FILE` at those files, and use
  `deploy/docker-compose.wallet-files.yml` once. Unmount the tmpfs after the named wallet volume is
  populated. Do not fetch or materialize the coldkey private file.
- Install the CloudWatch Agent through Systems Manager and use the EC2 instance role rather than
  access-key environment variables, following AWS's
  [CloudWatch credential guidance](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Credentials-Preference.html).

## GCP profile

- Reserve a regional static external IPv4 address, then attach it to the VM. Google documents the
  lifecycle and charges for unused addresses in
  [Configure static external IP addresses](https://cloud.google.com/compute/docs/ip-addresses/configure-static-external-ip-address).
- Use a custom VPC and target firewall rules through distinct miner/validator service accounts.
  Non-default VPCs deny ingress until explicitly allowed; see the
  [Compute Engine networking overview](https://cloud.google.com/compute/docs/networking/network-overview).
- Use `pd-balanced` for the separate data disk. Compute Engine encrypts disks by default; use a
  Cloud KMS CMEK when the organization requires control, rotation, and auditability. Do not start a
  new CSEK design—Google deprecated customer-supplied keys in favor of CMEK. See
  [disk encryption](https://cloud.google.com/compute/docs/disks/disk-encryption) and
  [Persistent Disk](https://cloud.google.com/compute/docs/disks/persistent-disks).
- Grant the VM service account Secret Manager access on individual secrets, not the project. Fetch
  first-boot files into a root-owned tmpfs and apply the same Compose override once. Google
  recommends least privilege and metadata-server credentials in
  [Secret Manager best practices](https://cloud.google.com/secret-manager/docs/best-practices).
- Install the Ops Agent during VM creation or through a VM Manager policy. It collects logs and
  metrics and can incur observability charges; see the
  [Ops Agent overview](https://cloud.google.com/monitoring/agent/ops-agent).

## Storage layout and first boot

Mount the encrypted data disk before starting Compose. Docker's data root and the named Herald
volumes must live on that disk so instance replacement does not discard wallet/runtime state.

- Miner volumes: `miner_wallet` and `miner_data`.
- Validator volumes: `validator_state` and `validator_cache`.
- The validator's signed outlet registry remains a read-only host bind mount.

Copy `deploy/miner.env.production.example` or `deploy/validator.env.production.example` to a
root-readable deployment config, fill the public/network settings, and keep provider/API tokens in
the cloud secret manager. The coldkey private key is never copied. Detailed first-boot Compose
commands are in `docs/miner.md` and `docs/validator.md`.

For operators who do not want a persistent runtime wallet, `docs/key-custody.md` documents a
cloud-identity/MFA custody boundary and `deploy/docker-compose.custodied-wallet.yml` replaces the
wallet volume with tmpfs. Codex login remains a workflow front door, not a cryptographic signer or
secret store.

Before any registration or mainnet startup, run:

```bash
./scripts/audit_launch_readiness.sh
```

The command parses source/configuration and deliberately builds separate `test` and `runtime`
targets (the build may read the configured image and package registries). It then runs the dedicated
test image with the Docker network disabled and `pytest-socket` enforced, checks the non-root runtime
policy, and performs a read-only/networkless package import. It never starts a neuron. After the
images are cached, `./scripts/audit_launch_readiness.sh --no-build` repeats every execution check
without registry access.

| Exit | Meaning |
|---:|---|
| 0 | Static checks, networkless tests, and runtime image policy passed |
| 2 | Static syntax, JSON, Compose, or Dockerfile validation failed |
| 3 | Dedicated test or runtime image build failed |
| 4 | Offline tests failed |
| 5 | Expected cached image is missing |
| 6 | Image user, entrypoint, or read-only import policy failed |
| 64 | Unsupported command-line option |

Only after exit 0 should an authorized operator perform a first boot, verify `docker compose ps`
reports `healthy`, confirm the announced IP/port, and separately authorize registration or weight
operations.

## Monitoring and recovery gates

Alert on container health/restart count, host CPU and memory saturation, disk utilization and inode
usage, Axon TCP reachability, stale validator epochs, failed snapshot publication, consensus
fingerprint mismatch, registry-anchor failures, provider error rate, and unexpected egress. Send
logs to CloudWatch or Cloud Logging with retention and redaction policies. Add budget alerts.

Back up encrypted data disks daily with retention appropriate to the value at risk. Quarterly,
restore a snapshot into a network-isolated instance and run the readiness gate. Replacement must
preserve the static IP or update the announced address deliberately.

## Cost caveat

Do not copy a dollar estimate into an approval without recalculating it. Monthly cost is roughly
`730 × current hourly VM rate`, plus persistent disk/snapshots, charged public IPv4, logging and
metrics ingestion, secrets/KMS operations, internet egress, provider APIs, taxes, and support.
Region, architecture, commitments, and prices change. Use the
[AWS Pricing Calculator](https://calculator.aws/) with current
[EC2 On-Demand pricing](https://aws.amazon.com/ec2/pricing/on-demand/) or the
[Google Cloud Pricing Calculator](https://cloud.google.com/products/calculator) immediately before
launch. Use On-Demand during burn-in; consider a commitment only after 30 days of stable utilization.
