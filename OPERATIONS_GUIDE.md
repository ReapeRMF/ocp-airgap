# Bare-Metal Hardware Discovery & Telemetry Pipeline

Ansible in this repository does not configure DHCP or TFTP. `setup_bastion.yml` installs the collector. `build_and_deploy_discovery_image.yml` builds the IPA image and writes the iPXE menu. A DHCP daemon on the bastion, if you run one, is administered outside these playbooks.

## Bastion Infrastructure & Operations Guide

This guide covers day-to-day bastion administration, operating procedures, and troubleshooting for the air-gapped bare-metal hardware discovery setup. For the purpose of the repository, the two ways to use it, and the standalone quick start, start with [`README.md`](README.md). Run every command below from the repository root, where `ansible.cfg` lives, unless noted otherwise.

---

## 1. Architecture & Data Flow

When a bare-metal server is powered on, it initiates a stateless discovery loop that interfaces with the bastion services in a precise sequence:

```
[Target Server]                                                       [Bastion Host]
      │                                                                     │
      │─── 1. DHCP / PXE Boot Request ─────────────────────────────────────>│ (DHCP outside Ansible)
      │<── 2. Serves iPXE Boot Menu (/ipxe/boot.ipxe) ─────────────────────│ (Apache)
      │─── 3. Pulls RAMdisk (/discovery/vmlinuz & initrd.img) ─────────────>│ (Apache)
      │                                                                     │
  (Boots RAMdisk)                                                           │
  (Gathers metrics)                                                         │
      │                                                                     │
      │─── 4. POSTs Hardware Telemetry (JSON) ─────────────────────────────>│ (Gunicorn / Flask)
      │                                                                     │
      │                                             (Writes <PRIMARY_ID>.json to /var/lib/hardware-inventory/)
      │                                             (Writes <PRIMARY_ID>.ipxe to /var/www/html/nextboot/)
      │                                                                     │
      │<── 5. Sends API Response ("openshift_installer") ───────────────────│
      │                                                                     │
  (Reboots node)                                                            │
      │                                                                     │
      │─── 6. DHCP / PXE (Stage 2) ────────────────────────────────────────>│
      │<── 7. Serves Dynamic Next-Boot Script (/nextboot/<PRIMARY_ID>.ipxe) ─│ (Boots Target Installer)
```

`PRIMARY_ID` is the system serial number, or the system UUID, or the first MAC address (with `-` instead of `:`) if neither is available. It is stored in lowercase. See [`docs/security.md`](docs/security.md) for the allowed characters and the enroll/admin token rules.

---

## 2. Operating Modes and Handoffs

The repository can be used in two modes, as described in [`README.md`](README.md#two-ways-to-use-this-repository):

| Mode | Who prepares the bastion | What this guide covers |
| --- | --- | --- |
| **Standalone** | This repository: `playbooks/seed_airgap_bundle.yml` on an online host, then `playbooks/deploy_airgap_bastion.yml`, `playbooks/setup_bastion.yml`, and `playbooks/build_and_deploy_discovery_image.yml` on the bastion (README quick start, steps 1-6). | Everything below. |
| **Integrated pipeline** (for example an external air-gapped builder pipeline such as `build-the-builder`) | The external pipeline seeds the bundle, stages the bastion, and compiles the IPA image, calling `roles/hw_collector` and `roles/hw_discovery` from its own playbooks. The three standalone-only playbooks are superseded in this mode. | The bastion paths, SOPs, and diagnostics below, as long as the pipeline uses the same default paths. |

### Handoff to the install step (`ocp-metal-ui`)

Discovery ends when each server has a report in `/var/lib/hardware-inventory/<PRIMARY_ID>.json` and a next-boot script in `/var/www/html/nextboot/<PRIMARY_ID>.ipxe`. The next-boot script points at the OpenShift installer files under the bastion's `/openshift/` directory, if your PXE/DHCP service chains to it. A downstream tool such as `ocp-metal-ui` can read the JSON reports to plan the install. This repository does not push reports anywhere; it only writes them on the bastion.

### Offline Python wheels

`playbooks/seed_airgap_bundle.yml` downloads the pinned collector wheels (gunicorn, Flask, and dependencies) into `python_wheels/` inside the bundle. After you extract the bundle to `~/ansible/airgap_payload`, they are at `~/ansible/airgap_payload/python_wheels/`.

`roles/hw_collector` installs from local wheels only when `offline_wheel_dir` (default `/opt/offline-artifacts/wheels`) exists; otherwise it installs from PyPI, which fails on an air-gapped bastion. No playbook in this repository copies `python_wheels/` to that directory today, so on a standalone air-gapped bastion place the wheels before running `setup_bastion.yml`:

```bash
sudo mkdir -p /opt/offline-artifacts/wheels
sudo cp ~/ansible/airgap_payload/python_wheels/* /opt/offline-artifacts/wheels/
```

Or point the role at the extracted directory: `-e offline_wheel_dir="$HOME/ansible/airgap_payload/python_wheels"`. In integrated mode, the external pipeline is responsible for placing the wheels where `hw_collector` reads them.

---

## 3. Directory Layout Baseline

### Playbooks (in the repository checkout)

| Playbook | Purpose | Mode |
| --- | --- | --- |
| `playbooks/seed_airgap_bundle.yml` | Online utility to download dependencies and wheels. | Standalone only (superseded in integrated mode) |
| `playbooks/deploy_airgap_bastion.yml` | Offline baseline package setup (pip, dnf) and iPXE binaries. | Standalone only (superseded in integrated mode) |
| `playbooks/setup_bastion.yml` | Installs the hardware collector. Does not configure DHCP or TFTP. | Standalone |
| `playbooks/build_and_deploy_discovery_image.yml` | Compiles the CentOS Stream 9 IPA image and deploys the iPXE menu. | Standalone only (superseded in integrated mode) |
| `playbooks/hw_process_discovered.yml` | Administrative console helper to print a summary of stored reports. | Either |

The repository checkout and the playbooks run as the operator account (`<user>`), not as a fixed username.

### Bastion paths

| Path | Purpose | Owner / Perms |
| --- | --- | --- |
| `/opt/hw-collector/` | Collector code (`collector_app.py`) and virtualenv. | `hwcollector:hwcollector` (0755) |
| `/var/lib/hardware-inventory/` | Stored hardware reports, `<PRIMARY_ID>.json`. | `hwcollector:hwcollector` (0755); files 0640 |
| `/var/www/html/ipxe/` | iPXE boot binaries (`ipxe.pxe`, `ipxe.efi`) and the boot menu `boot.ipxe`. Served only to `pxe_subnet`. | `root:root` (0755) |
| `/var/www/html/discovery/` | IPA discovery kernel and initramfs (`vmlinuz`, `initrd.img`). | `root:root` (0755) |
| `/var/www/html/nextboot/` | Per-server iPXE scripts written by the collector. | `hwcollector:hwcollector` (0755) |
| `/etc/hw-collector/` | Admin and enroll tokens. Never under the web root. | see [`docs/security.md`](docs/security.md) |
| `/opt/offline-artifacts/wheels/` | Offline collector wheels, if placed there (`offline_wheel_dir`). | operator's choice |

The collector user and group come from `collector_user` and `collector_group`, both `hwcollector` by default.

---

## 4. Standard Operating Procedures (SOPs)

### SOP 101: Adding a New Target Server to Discovery

To discover a brand-new physical host in the air-gapped lab:

1. Ensure the target host's network management interface is wired to the provisioning network switch.
2. Power on the target machine and enter the system BIOS/UEFI configuration.
3. Configure the primary boot interface to **Network Boot / PXE First**.
4. Save and reboot. The machine will load the iPXE menu and automatically timeout to run the **Safe Discovery** RAMdisk.

### SOP 102: Fetching the Discovered Inventory

Once the node completes its collection loop, it will gracefully reboot. To view the parsed hardware report:

* **Direct Filesystem Access:**
```bash
sudo cat /var/lib/hardware-inventory/<PRIMARY_ID>.json
```
Reports are mode 0640 and owned by the collector user, so reading them needs root (or membership in `hwcollector`).

* **Unified Console Summary:**
```bash
ansible-playbook -i environments/dev/hosts playbooks/hw_process_discovered.yml
```

### SOP 103: Garbage Collection (Clearing the Database)

Over time, retired hardware or stale test records will clutter the telemetry directories. To flush the active database and next-boot files to start a clean discovery cycle:

```bash
# Delete all archived hardware reports
sudo rm -rf /var/lib/hardware-inventory/*.json

# Delete all generated dynamic target-specific iPXE scripts
sudo rm -rf /var/www/html/nextboot/*.ipxe
```

A server whose report still exists gets HTTP 409 on its next enroll, so remove a stale record (both files) before re-discovering that server. See [`docs/security.md`](docs/security.md).

---

## 5. Diagnostics & Troubleshooting

Before troubleshooting a single symptom, run the read-only checks. `roles/preflight` checks bastion readiness (network inputs, firewalld, httpd, offline wheels, disk space) and prints one PASS / WARN / FAIL summary. `playbooks/pipeline_status.yml` reports every pipeline stage, from bastion services and PXE discovery to collector reports, ocp-metal-ui, and install readiness. Neither changes the host:
```bash
ansible-playbook -i environments/dev/hosts roles/preflight/tests/test.yml --ask-become-pass
ansible-playbook -i environments/dev/hosts playbooks/pipeline_status.yml --ask-become-pass
```

> **Operational Warning on SELinux:**
> If you are running SELinux in `Enforcing` mode, Apache (`httpd`) might be blocked from reading your dynamic next-boot directory or Gunicorn might be blocked from writing to `/var/www/html/nextboot/`.
> Check your security context logs using: `sudo sealert -a /var/log/audit/audit.log`

### Issue 1: PXE Client Displays `Exec format error` during Boot

* **Root Cause:** The `boot.ipxe` file on the web server contains a shell format signature instead of the native iPXE magic header.
* **Verification:** Run `head -n 1 /var/www/html/ipxe/boot.ipxe`. If it reads `#!/ipxe` or `#!/bin/bash`, it is invalid.
* **Correction:** Ensure the template has exactly `#!ipxe` (no forward slash) as its first line, and redeploy the menu using:
```bash
ansible-playbook -i environments/dev/hosts playbooks/build_and_deploy_discovery_image.yml --ask-become-pass
```
If the discovery image is already built and only `boot.ipxe` needs to be re-rendered, add `--tags hw_discovery_menu` to redeploy just the menu without rebuilding the IPA image:
```bash
ansible-playbook -i environments/dev/hosts playbooks/build_and_deploy_discovery_image.yml --tags hw_discovery_menu --ask-become-pass
```
(In integrated mode, re-run the pipeline step that deploys the iPXE menu through `roles/hw_discovery` instead.)

### Issue 2: Gunicorn Collector Logs Permission Failures (`Permission denied`)

* **Root Cause:** Gunicorn runs as the isolated service user `hwcollector` and lacks permissions to write to either `/var/lib/hardware-inventory/` or `/var/www/html/nextboot/`.
* **Correction:** Re-run `ansible-playbook -i environments/dev/hosts playbooks/setup_bastion.yml --ask-become-pass`, which recreates those directories with the right owner, or apply permissions manually:
```bash
sudo chown -R hwcollector:hwcollector /var/lib/hardware-inventory /var/www/html/nextboot
sudo chmod -R 0755 /var/lib/hardware-inventory /var/www/html/nextboot
```

### Issue 3: Collector Install Tries to Reach PyPI

* **Root Cause:** `offline_wheel_dir` (`/opt/offline-artifacts/wheels`) did not exist, so `hw_collector` fell back to PyPI.
* **Correction:** Place the bundled wheels as described in [Offline Python wheels](#offline-python-wheels) and re-run `setup_bastion.yml`.

### Issue 4: Target Server Boot Loops Repeatedly Back into Discovery

* **Root Cause:** After discovery finishes, the node reboots and hits PXE again. If your default TFTP configuration is set to loop back to discovery, the target will loop endlessly.
* **Verification:** Verify if a specialized next-boot file has been successfully written to `/var/www/html/nextboot/<PRIMARY_ID>.ipxe`.
* **Correction:** Configure your primary DHCP/PXE router to inspect this next-boot chain path, allowing the host to boot its dynamic next-stage payload instead of falling back to discovery.

See also the [README troubleshooting table](README.md#troubleshooting).

---

## 6. System Daemon Administration Reference

Keep these core management commands handy when maintaining the backend bastion services:

```bash
# View live application logs for the Flask telemetry receiver
sudo journalctl -u hw_collector -f --no-tail

# Restart the multi-worker Gunicorn web engine
sudo systemctl restart hw_collector

# DHCP and TFTP are not managed by these playbooks.

# Check Apache web server health
sudo systemctl status httpd
```
