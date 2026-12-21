# preflight role

`preflight` runs read-only readiness checks on an air-gapped discovery bastion and prints one PASS / WARN / FAIL summary. It checks the network inputs (`bastion_ip`, `pxe_subnet`), the `firewalld` and `httpd` services, the offline Python wheels directory, free disk space on key paths, and optionally the `ocp-metal-ui` health endpoint. It never installs, writes, or changes anything, so it reports `changed=0` and is safe in `--check` mode. By default every enabled check runs before the summary, so you see all problems in one run.

The role is standalone and optional. Copy `roles/preflight/` into any playbook tree and run it on its own. It does not depend on `hw_collector` or `hw_discovery`, and it needs no database. When the inventory already sets `bastion_ip`, `pxe_subnet`, or `offline_wheel_dir`, the role reuses those values.

## Requirements

- `ansible-core` 2.16 or newer.
- Collections: none beyond `ansible.builtin`.
- Target: a Linux host with `df`. Service checks use `systemctl`; when systemd is not reachable, those checks report WARN instead of failing.
- No root is needed for the default checks. Reading root-only paths is not required.

## Quick start

Example inventory (`inventory`):

```ini
[bastion]
bastion.example.com ansible_connection=local

[bastion:vars]
# TEST-NET example values (RFC 5737). Replace them with your network.
bastion_ip=192.0.2.10
pxe_subnet=192.0.2.0/24
```

Example playbook (`preflight.yml`):

```yaml
---
- name: Run the read-only preflight checks
  hosts: bastion
  gather_facts: true
  roles:
    - preflight
```

```sh
ansible-playbook -i inventory preflight.yml
```

From this repository, the bundled example is `roles/preflight/tests/test.yml`:

```sh
ansible-playbook -i environments/dev/hosts roles/preflight/tests/test.yml
```

## Variables

| Name | Default | Description |
| --- | --- | --- |
| `preflight_bastion_ip` | `bastion_ip`, else this host's primary IPv4 address | IPv4 address clients use to reach the bastion. Invalid is FAIL. A TEST-NET address (`192.0.2.x`) or an address not on this host is WARN. |
| `preflight_pxe_subnet` | `pxe_subnet`, else empty | Provisioning subnet in CIDR form. Invalid is FAIL. Empty or TEST-NET is WARN. |
| `preflight_require_local_bastion_ip` | `true` | Warn when `preflight_bastion_ip` is not assigned to an interface on this host. |
| `preflight_offline_wheel_dir` | `offline_wheel_dir`, else `/opt/offline-artifacts/wheels` | Directory of pre-downloaded Python wheels. |
| `preflight_min_wheels` | `1` | Fewer `.whl` files than this is WARN. |
| `preflight_disk_paths` | `[/var/www, /var/lib, /opt]` | Paths whose filesystems are checked. A missing path is measured on its nearest existing parent. |
| `preflight_disk_min_free_gib` | `10` | Minimum free space in GiB. Less is FAIL. |
| `preflight_metal_ui_url` | `https://127.0.0.1:3003/api/v1/health` | `ocp-metal-ui` health endpoint, used only when `preflight_check_metal_ui` is true. |
| `preflight_metal_ui_validate_certs` | `false` | Verify the TLS certificate. The UI certificate is issued for its hostname, not for loopback. |
| `preflight_metal_ui_ca_path` | empty | CA bundle used when certificate verification is on. Empty uses the system trust store. |
| `preflight_metal_ui_timeout` | `5` | Seconds to wait for the health endpoint. |
| `preflight_check_network` | `true` | Run the network input checks. |
| `preflight_check_firewalld` | `true` | Check that `firewalld` is installed, running, and enabled. |
| `preflight_check_httpd` | `true` | Check that `httpd` is installed, running, and enabled. |
| `preflight_check_offline_wheels` | `true` | Check the offline wheels directory and count `.whl` files. |
| `preflight_check_disk` | `true` | Check free disk space. |
| `preflight_check_metal_ui` | `false` | Optional. Probe the `ocp-metal-ui` health endpoint. |
| `preflight_fail_fast` | `false` | Stop at the first FAIL. When false, all enabled checks run and the summary lists every result. |
| `preflight_strict` | `true` | Fail the play at the end when any check is FAIL. When false, print the summary and succeed. |

Output: the fact `preflight_results`, a list of `{check, status, detail}` entries, is available to later tasks in the same play.

Statuses: PASS, WARN (worth a look, does not fail the play), FAIL (a required check failed).

## Optional components

| Component | Switch | Default | When off |
| --- | --- | --- | --- |
| Network inputs | `preflight_check_network` | `true` | `bastion_ip` and `pxe_subnet` are not checked. |
| firewalld | `preflight_check_firewalld` | `true` | The firewalld service is not checked. Use this when `collector_skip_firewalld` is true or another firewall is used. |
| httpd | `preflight_check_httpd` | `true` | The httpd service is not checked. |
| Offline wheels | `preflight_check_offline_wheels` | `true` | The wheels directory is not checked. Use this on an online host that installs from PyPI. |
| Disk space | `preflight_check_disk` | `true` | Free space is not checked. |
| ocp-metal-ui | `preflight_check_metal_ui` | `false` | The UI is not contacted. A standalone `ocp-airgap` bastion passes without it. |

The role has no hard dependencies.

## Examples

Report without failing the play:

```sh
ansible-playbook -i inventory preflight.yml -e preflight_strict=false
```

Only disk space, with a 20 GiB minimum:

```sh
ansible-playbook -i inventory preflight.yml --tags preflight_disk -e preflight_disk_min_free_gib=20
```

Also check `ocp-metal-ui` on a full pipeline bastion:

```sh
ansible-playbook -i inventory preflight.yml -e preflight_check_metal_ui=true
```

Stop at the first failure:

```sh
ansible-playbook -i inventory preflight.yml -e preflight_fail_fast=true
```

Tags: `preflight` (every task), `preflight_network`, `preflight_services` (firewalld and httpd), `preflight_wheels`, `preflight_disk`, and `preflight_metal_ui`. The summary always runs with any of these tags.

For an end-to-end view of the whole pipeline, see `playbooks/pipeline_status.yml` in this repository.

## Check mode

`--check` and `--diff` are safe. Every command the role runs only reads state and is allowed to run in check mode.

## Tests

```sh
pytest roles/preflight/tests/
ansible-playbook -i roles/preflight/tests/inventory roles/preflight/tests/test.yml -e preflight_strict=false
```

`test_preflight_standalone.py` checks argument validation, `changed=0`, `--check` mode, strict and non-strict reporting, fail-fast, each optional check on and off, the offline wheels count, disk thresholds, and the optional `ocp-metal-ui` probe.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `pxe_subnet not set` (WARN) | `pxe_subnet` is not in inventory. | Set `pxe_subnet` in inventory. |
| `... is TEST-NET (RFC 5737)` (WARN) | An example value from RFC 5737 is still in use. | Set the real `bastion_ip` or `pxe_subnet`. |
| `systemd not reachable; cannot check <service>` (WARN) | The host has no running systemd, for example a container. | Run the role on the bastion. |
| `firewalld installed but inactive` (FAIL) | firewalld is stopped. | Start and enable firewalld, or set `preflight_check_firewalld=false` if you skip firewalld on purpose. |
| `<dir> missing; hw_collector falls back to PyPI ...` (WARN) | Wheels were not staged. | Copy the bundled wheels into `offline_wheel_dir` before an air-gapped install. |
| `... GiB free, below the minimum of N` (FAIL) | A filesystem is nearly full. | Free space, or lower the threshold if it is too high for this host. |
| `ocp-metal-ui ... did not answer HTTP 200` (FAIL) | The UI is down or on another URL. | Check the UI service, or set `preflight_metal_ui_url`. |
