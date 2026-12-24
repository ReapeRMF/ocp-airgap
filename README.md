# Bare-Metal Hardware Discovery & Telemetry (Air-Gapped)

> ### New to Git or Linux? Start here
>
> You do **not** need to know Git, Linux, or the command line to read and use this project. To get a copy:
>
> 1. On this GitHub page, click the green **Code** button near the top right of the file list.
> 2. Click **Download ZIP**. Your browser saves `ocp-airgap-main.zip`.
> 3. Unzip it. On Windows or macOS, double-click the ZIP file. On Linux, open a terminal in the folder where it was saved and run:
>
>    ```bash
>    unzip ocp-airgap-main.zip && cd ocp-airgap-main
>    ```
>
> 4. Open [`docs/FIELD_HANDBOOK.md`](docs/FIELD_HANDBOOK.md), the beginner-friendly **Operator & Field Handbook**. It walks you step by step, in plain English, from a prepared USB drive to discovered bare-metal servers and a running OpenShift cluster, with no internet required.
>
> **Both boot paths work.** If your servers have working iLO/iDRAC management controllers (BMCs), the pipeline can boot them for you automatically over Redfish virtual media. If the iLO/iDRAC is missing, locked, or broken, leave the BMC fields blank and boot each server yourself from the network (PXE/iPXE) or from a USB stick written from `agent.x86_64.iso`. See [No Working iLO / iDRAC?](docs/FIELD_HANDBOOK.md#no-working-ilo--idrac-manual--pxe-only-path) in the Field Handbook.
>
> If you already use Git, you can clone the repository instead:
>
> ```bash
> git clone https://github.com/ReapeRMF/ocp-airgap.git
> ```
>
> #### How these repos fit together
>
> | Repository | What it is for |
> | --- | --- |
> | [ReapeRMF/btb-public](https://github.com/ReapeRMF/btb-public) | Public, sanitized bastion/builder Ansible automation (site-overlay architecture): builds the offline bastion media and runs the OpenShift installer roles. |
> | [ReapeRMF/ocp-airgap](https://github.com/ReapeRMF/ocp-airgap) | This repo: PXE discovery, hardware collector, preflight/status (`reapermf.ocp_discovery` Ansible collection) and the beginner Field Handbook ([`docs/FIELD_HANDBOOK.md`](docs/FIELD_HANDBOOK.md)). |
> | [ReapeRMF/ocp-metal-ui](https://github.com/ReapeRMF/ocp-metal-ui) | Web UI and PostgreSQL single source of truth for discovered hardware and install jobs. |
> | [ReapeRMF/ocp-bastion-bootc](https://github.com/ReapeRMF/ocp-bastion-bootc) | Image Mode (`bootc`) + Podman Quadlets air-gapped bastion prototype. |
> | [ReapeRMF/ocp-virtual-metal-lab](https://github.com/ReapeRMF/ocp-virtual-metal-lab) | Virtual Bare-Metal Lab-in-a-Box (QEMU/KVM + `sushy-tools` Redfish + isolated PXE bridge). |

This repository automates a small, stateless hardware discovery setup for bare-metal servers. It builds a CentOS Stream 9 Ironic Python Agent (IPA) discovery image, serves it over PXE/iPXE from a bastion, and runs a token-protected Gunicorn/Flask collector that stores each server's hardware report and writes a per-server next-boot iPXE script. Use it on its own (standalone mode) or take only the reusable roles into a larger air-gapped builder pipeline (integrated mode). This repository does not configure DHCP or TFTP; a DHCP service on the bastion is managed outside these playbooks.

## Contents

- [New to Git or Linux? Start here](#new-to-git-or-linux-start-here)
- [Two ways to use this repository](#two-ways-to-use-this-repository)
- [Repository layout](#repository-layout)
- [Ansible collection (reapermf.ocp_discovery)](#ansible-collection-reapermfocp_discovery)
- [Quick start (standalone)](#quick-start-standalone)
- [Variables and inventory overview](#variables-and-inventory-overview)
- [Optional-component matrix](#optional-component-matrix)
- [Examples](#examples)
- [How discovery flows](#how-discovery-flows)
- [Troubleshooting](#troubleshooting)
- [Security](#security) and [CI](#ci)
- Operations details: [`OPERATIONS_GUIDE.md`](OPERATIONS_GUIDE.md)

## Two ways to use this repository

| Mode | When | What you run from this repository |
| --- | --- | --- |
| **Standalone** | You use `ocp-airgap` by itself to prepare, stage, and run the discovery bastion. | `playbooks/seed_airgap_bundle.yml`, `playbooks/deploy_airgap_bastion.yml`, `playbooks/setup_bastion.yml`, `playbooks/build_and_deploy_discovery_image.yml`, plus `playbooks/hw_process_discovered.yml` to view reports. |
| **Integrated pipeline** (for example an external air-gapped builder pipeline such as `build-the-builder`) | Another pipeline already seeds the online bundle, stages the bastion, and compiles the IPA discovery image. | Only the reusable roles `roles/hw_collector` and `roles/hw_discovery`, called from the pipeline's own playbooks. The three standalone-only playbooks below are **superseded** in this mode. |

### Standalone-only playbooks

> **Note for new users:** for building the offline bastion, new users should start with [ReapeRMF/btb-public](https://github.com/ReapeRMF/btb-public), which seeds the online bundle and stages the bastion as part of the full pipeline. The legacy standalone bastion-seeding plays below still work exactly as before and are kept unchanged for standalone use and for compatibility with the `v1.0.0` release.

These playbooks are for standalone mode. When an external builder pipeline handles the same job, they are **standalone-only / superseded**; do not run them alongside the pipeline, because both would write the same bastion paths.

| Playbook | Standalone purpose | In integrated mode |
| --- | --- | --- |
| `playbooks/seed_airgap_bundle.yml` | On an internet-connected host, downloads RPMs, Python wheels, pinned Ansible collections, iPXE binaries, and pinned RPM signing keys, then writes `airgap_bundle.tar.gz`, its checksum, and the out-of-band `airgap_sha256sums.sha256`. | Superseded when the pipeline does its own online bundle seeding. |
| `playbooks/deploy_airgap_bastion.yml` | On the offline bastion, verifies the extracted bundle against the out-of-band digest, installs the bundled collections and RPMs, creates `/var/lib/hardware-inventory` and `/var/www/html/ipxe`, and copies the iPXE boot binaries. | Superseded when the pipeline does its own bastion staging. |
| `playbooks/build_and_deploy_discovery_image.yml` | Builds the CentOS Stream 9 IPA image into `/var/www/html/discovery` and renders the iPXE boot menu through `hw_discovery` `tasks_from: build-ipa.yml`. | Superseded when the pipeline compiles the IPA discovery image itself. |

`playbooks/setup_bastion.yml` applies `hw_discovery` and then `hw_collector`. With defaults, `hw_discovery` does nothing in this play (both `build_ipa_image` and `inband_discovery` are `false`), so the play mainly installs the collector. `playbooks/hw_process_discovered.yml` prints a summary of reports in `/var/lib/hardware-inventory/`.

### Reusable standalone roles

`roles/hw_collector` and `roles/hw_discovery` are the pieces meant to be reused on their own, in either mode:

- **`roles/hw_collector`** installs the collector service (system user, virtualenv, Gunicorn/Flask app, systemd unit, firewalld limit). `tasks_from: token.yml` creates or reads the admin and enroll tokens. Reports go to `collector_data_dir` (`/var/lib/hardware-inventory` in the example inventory), and the collector writes next-boot scripts under `/var/www/html/nextboot/`.
- **`roles/hw_discovery`** builds the IPA image and deploys the iPXE menu when `build_ipa_image` is `true` or when a play calls `tasks_from: build-ipa.yml`. It can also probe the host it runs on and post the result to the collector when `inband_discovery` is `true`. The menu deploy (`deploy_ipxe_menu.yml`) uses `hw_collector` `tasks_from: token.yml`, so `hw_collector` must be available next to it.

Each role's own inputs are in its `defaults/main.yml` and README.

## Repository layout

```
ansible.cfg                 # default inventory environments/dev/hosts, roles_path roles
requirements.yml            # pinned collections: community.general, ansible.posix
environments/dev/
  hosts                     # localhost, local connection
  group_vars/all.yml        # example site values (network, addresses)
playbooks/                  # lifecycle and helper playbooks (see the table above)
  group_vars/all.yml        # pinned RPM key fingerprints, iPXE URLs and checksums, loaded with any inventory
roles/
  hw_collector/             # reusable role, with its tests in roles/hw_collector/tests/
  hw_discovery/             # reusable role, with its tests in roles/hw_discovery/tests/
docs/                       # security.md, lint-exceptions.md
OPERATIONS_GUIDE.md         # bastion operations and troubleshooting
```

Variables live in role `defaults/` or in the inventory (`environments/<env>/group_vars/`), and tests live under `roles/<role>/tests/`.

## Ansible collection (reapermf.ocp_discovery)

The repository root is also the root of the Ansible collection `reapermf.ocp_discovery` (`galaxy.yml`, `meta/runtime.yml`, `changelogs/changelog.yaml`). The roles stay in `roles/`, so nothing is copied and every `ansible-playbook playbooks/...` run keeps working with the short role names. The collection ships `hw_collector`, `hw_discovery`, and `preflight`, plus their tests under `roles/<role>/tests/`. Repository-only files (`playbooks/`, `environments/`, `docs/`, `OPERATIONS_GUIDE.md`, CI and lint configuration) are left out through `build_ignore` in `galaxy.yml`.

Build and install the collection:

```bash
ansible-galaxy collection build --output-path /tmp/ocp-discovery-dist
ansible-galaxy collection install /tmp/ocp-discovery-dist/reapermf-ocp_discovery-1.0.0.tar.gz
```

Install straight from git at a tag or commit, without building first:

```bash
ansible-galaxy collection install "git+https://github.com/ReapeRMF/ocp-airgap.git,<tag-or-commit>"
```

Pin it in a consumer's `requirements.yml`, for example in `build-the-builder` or for standalone use. Use a release tag, or a commit for an exact pin:

```yaml
---
collections:
  - name: https://github.com/ReapeRMF/ocp-airgap.git
    type: git
    version: <tag-or-commit>
  - name: community.general
    version: "11.4.10"
  - name: ansible.posix
    version: "2.1.0"
```

Listing `community.general` and `ansible.posix` there is optional. The collection
already declares both in its `galaxy.yml` `dependencies`, and installing
`reapermf.ocp_discovery` installs them too. List them only when you want to pin
exact versions yourself.

Then call the roles by their fully qualified names:

```yaml
---
- name: Discovery bastion from the installed collection
  hosts: localhost
  connection: local
  roles:
    - role: reapermf.ocp_discovery.preflight
    - role: reapermf.ocp_discovery.hw_collector
    - role: reapermf.ocp_discovery.hw_discovery
```

`hw_discovery` depends on `hw_collector`: the boot menu deploy and in-band probing run `hw_collector` `tasks_from: token.yml`. `roles/hw_discovery/tasks/resolve_collector_role.yml` picks `reapermf.ocp_discovery.hw_collector` when the role runs from the installed collection, and `hw_collector` when it runs from the repository `roles/` directory. It stops with a clear message if `hw_collector` is missing next to `hw_discovery`. The collection declares its collection dependencies (`community.general`, `ansible.posix`) in `galaxy.yml`, matching `requirements.yml`. `roles/preflight/tests/test_collection_packaging.py` builds and installs the collection and runs all three roles both by short name and by fully qualified name.

## Quick start (standalone)

You need two machines: an **online host** with internet access (steps 1-3) and the **air-gapped bastion** (steps 4-6). Both need Ansible (`ansible-core` 2.16 or newer, matching the pinned collections) and a checkout of this repository. Run every command from the repository root.

1. Install the pinned collections:
   ```bash
   ansible-galaxy collection install -r requirements.yml
   ```
2. Edit `environments/dev/group_vars/all.yml` for your network: `bastion_ip` and `pxe_subnet`. The committed values are lab examples. The pinned RPM key fingerprints and iPXE checksums are in `playbooks/group_vars/all.yml`; if yours differ, pass them with `-e` or set them in `host_vars`.
3. On an internet-connected host, seed the bundle:
   ```bash
   ansible-playbook playbooks/seed_airgap_bundle.yml -e seed_staging_dir="$HOME/airgap_shipment"
   ```
   This writes `airgap_bundle.tar.gz`, `airgap_bundle.tar.gz.sha256`, and `airgap_sha256sums.sha256` in the repository root. Carry the digest in `airgap_sha256sums.sha256` separately from the tarball.
4. Copy the tarball, its checksum, the digest, and this repository to the air-gapped bastion. Check the tarball, extract it to `~/ansible/airgap_payload` (the path `deploy_airgap_bastion.yml` reads), and deploy:
   ```bash
   sha256sum -c airgap_bundle.tar.gz.sha256
   mkdir -p ~/ansible/airgap_payload && tar -xzf airgap_bundle.tar.gz -C ~/ansible/airgap_payload
   ansible-playbook playbooks/deploy_airgap_bastion.yml --ask-become-pass \
     -e airgap_sha256sums_digest=<hex-from-airgap_sha256sums.sha256>
   ```
5. Install the collector, then build the discovery image:
   ```bash
   ansible-playbook -i environments/dev/hosts playbooks/setup_bastion.yml --ask-become-pass
   ansible-playbook -i environments/dev/hosts playbooks/build_and_deploy_discovery_image.yml --ask-become-pass
   ```
6. Point your PXE/DHCP service (managed outside this repository) at the iPXE binaries in `/var/www/html/ipxe/`, and boot a server on the provisioning network.

## Variables and inventory overview

`ansible.cfg` sets `inventory = environments/dev/hosts`, so `environments/dev/group_vars/all.yml` loads even without `-i`. Another environment needs its own `group_vars/all.yml` with its site values. The supply-chain pins load from `playbooks/group_vars/all.yml` with any inventory. That file overrides the same name set in an inventory's `group_vars/all.yml`, so change a pin with `-e` or in `host_vars`.

| Variable | Where set | Example / default | Description |
| --- | --- | --- | --- |
| `bastion_ip` | inventory | lab example | Address that discovery clients use to reach the collector and web server. |
| `pxe_subnet` | inventory | lab example | Limits the collector firewalld rule and the httpd `/ipxe` location. Required before the boot menu is written. |
| `pxe_dhcp_range` | inventory | lab example | Record of the lab DHCP range. Not applied to any DHCP daemon. |
| `pxe_http_root` | inventory, role default | `/var/www/html` | Web root for discovery assets. |
| `collector_port` | inventory, role defaults | `5000` | TCP port of the collector. |
| `collector_dir`, `collector_data_dir` | inventory, role defaults | `/opt/hw-collector`, `/var/lib/hardware-inventory` | Collector code and report directories. |
| `offline_artifacts_dir` | inventory | `/opt/offline-artifacts-x86_64` | Extracted offline artifacts location. |
| `offline_wheel_dir` | `hw_collector` default | `/opt/offline-artifacts/wheels` | If present, the collector virtualenv installs from these wheels instead of PyPI. |
| `rpm_gpg_key_fingerprints` | `playbooks/group_vars/all.yml` | CentOS official signing key | Primary fingerprints of RPM keys that may be bundled and imported. |
| `ipxe_pxe_url`, `ipxe_efi_url`, `ipxe_pxe_checksum`, `ipxe_efi_checksum` | `playbooks/group_vars/all.yml` | pinned boot.ipxe.org builds | iPXE binaries fetched by the seed playbook, verified by SHA256. |
| `airgap_disable_gpg_check` | inventory | `false` | Skip RPM signature checks on deploy only when the pinned keys cannot be imported. |
| `airgap_sha256sums_digest` | `-e` at deploy | none (required) | Out-of-band SHA256 of `SHA256SUMS`, from `airgap_sha256sums.sha256`. |
| `seed_staging_dir` | `-e` at seed | play default | Where the seed playbook builds the bundle. |
| `build_ipa_image` | `hw_discovery` default | `false` | Build the IPA image when the role runs normally. |
| `inband_discovery` | `hw_discovery` default | `false` | Probe the host the role runs on and post the result to the collector. |
| `collector_skip_firewalld` | `hw_collector` default | `false` | Allow collector setup when firewalld is inactive. |

Full per-role lists are in `roles/hw_collector/defaults/main.yml` and `roles/hw_discovery/defaults/main.yml`. Security-related settings are described in [`docs/security.md`](docs/security.md).

## Optional-component matrix

| Component | Switch | Default | When off |
| --- | --- | --- | --- |
| IPA discovery image build inside `hw_discovery` | `build_ipa_image` | `false` | No image is built. `build_and_deploy_discovery_image.yml` builds it directly, or an external pipeline supplies its own image. |
| In-band live probing | `inband_discovery` | `false` | The host running the role is not probed. |
| Online bundle seeding and offline bastion staging | run the seed and deploy playbooks | standalone only | An external pipeline provides packages, collections, and iPXE binaries instead. |
| Collector firewalld limit | `collector_skip_firewalld` | `false` | The limit is still applied whenever firewalld is active. The flag only matters when firewalld is inactive: setup then fails unless the flag is `true`, in which case the collector port is not limited to `pxe_subnet`. |
| RPM signature checks | `airgap_disable_gpg_check` | `false` | RPMs install without signature checks. Use only when the pinned keys cannot be imported. |
| iPXE checksum verification | `allow_unverified_ipxe` | unset (`false`) | Rolling iPXE binaries are accepted without a checksum. |

## Examples

Run one reusable role on its own from another playbook, with the roles directory on `roles_path`:

```yaml
- name: Install the hardware collector
  hosts: bastion
  become: true
  roles:
    - role: hw_collector
      vars:
        collector_port: 5000
```

Build only the discovery image and boot menu:

```yaml
- name: Build the discovery image
  hosts: bastion
  tasks:
    - name: Build the IPA image and deploy the iPXE menu
      ansible.builtin.include_role:
        name: hw_discovery
        tasks_from: build-ipa.yml
```

View discovered servers:

```bash
ansible-playbook -i environments/dev/hosts playbooks/hw_process_discovered.yml
```

## How discovery flows

1. A bare-metal server boots by PXE and loads the iPXE boot menu.
2. It boots the IPA image (`/var/www/html/discovery/vmlinuz` and `initrd.img`), which gathers hardware details.
3. The image POSTs the report to the collector on the bastion.
4. The collector stores `/var/lib/hardware-inventory/<PRIMARY_ID>.json` and writes `/var/www/html/nextboot/<PRIMARY_ID>.ipxe`.
5. On the next PXE boot, the server can chain to its next-boot script, which loads the OpenShift installer files served from the bastion's `/openshift/` directory, depending on how your PXE/DHCP service is configured.

## Troubleshooting

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| Seed fails: `ipxe_pxe_checksum and ipxe_efi_checksum are required` or `rpm_gpg_key_fingerprints is empty` | The inventory in use does not define the pinned values. | Use `environments/dev/hosts` or copy those values into your environment's `group_vars/all.yml`. |
| Seed fails on an iPXE checksum | boot.ipxe.org published a new build. | Verify the new file, then update the checksum in the inventory. |
| Deploy fails: `Pass -e airgap_sha256sums_digest=...` | The out-of-band digest was not passed. | Pass the hex from `airgap_sha256sums.sha256` carried from the online host. |
| Deploy fails: staging folder missing | The bundle was not extracted to `~/ansible/airgap_payload`. | Extract it there. |
| Collector setup fails because firewalld is inactive | The firewalld limit cannot be applied. | Start firewalld, or pass `-e collector_skip_firewalld=true` if you accept an unrestricted port. |
| Discovery gets HTTP 409 | That ID was already enrolled. | See [`docs/security.md`](docs/security.md). |
| PXE client shows `Exec format error` | The boot menu does not start with `#!ipxe`. | See [`OPERATIONS_GUIDE.md`](OPERATIONS_GUIDE.md). |

More bastion operations and diagnostics are in [`OPERATIONS_GUIDE.md`](OPERATIONS_GUIDE.md).

## Security

Collector authentication, RPM signature checks, and pinned iPXE checksums are described in [`docs/security.md`](docs/security.md).

## CI

Pull requests run yamllint, `ansible-lint --profile production`, playbook syntax-check, shellcheck, and gitleaks. Skipped rules and settings that still need an owner decision are listed in [`docs/lint-exceptions.md`](docs/lint-exceptions.md). Install collections with `ansible-galaxy collection install -r requirements.yml` before lint or a syntax-check.
