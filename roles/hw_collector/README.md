# hw_collector role

```hw_collector``` installs the service that receives hardware inventory reports from machines booted into the discovery image. It creates a dedicated system user, a Python virtualenv with gunicorn and Flask, and a systemd unit, writes the admin and enroll bearer tokens, and (when firewalld is active) limits the collector port to the provisioning subnet. Each report is stored as a JSON file named after the machine in ```collector_data_dir```, and the collector writes a per-machine next-boot iPXE script under ```pxe_http_root/nextboot/```.

The role is standalone: copy ```roles/hw_collector/``` into any playbook tree and run it with ```bastion_ip``` set. In an integrated air-gapped pipeline, the pipeline's own playbooks call this role (or only ```tasks_from: token.yml```) instead of this repository's standalone bastion playbooks. The role does not depend on anything else in this repository.

## Requirements

- ```ansible-core``` 2.16 or newer.
- Collections: ```ansible.posix``` (```ansible.posix.firewalld```), pinned in the repository ```requirements.yml```.
- Target: an RPM-based host with systemd (RHEL, CentOS Stream, Rocky, Alma). Run as root or with ```become```.
- Python wheels in ```offline_wheel_dir``` for air-gapped installs. Without that directory the role installs from PyPI.

## Quick start

Example inventory (```inventory```):

```ini
[bastion]
bastion.example.com ansible_connection=local

[bastion:vars]
# TEST-NET example values (RFC 5737). Replace them with your network.
bastion_ip=192.0.2.10
pxe_subnet=192.0.2.0/24
```

Example playbook (```collector.yml```):

```yaml
---
- name: Install the hardware collector
  hosts: bastion
  become: true
  roles:
    - hw_collector
```

Run it:

```sh
ansible-galaxy collection install ansible.posix
ansible-playbook -i inventory collector.yml --check --diff   # preview
ansible-playbook -i inventory collector.yml
```

Tokens only, without installing the service:

```yaml
- name: Create or read the collector tokens
  hosts: bastion
  become: true
  tasks:
    - ansible.builtin.include_role:
        name: hw_collector
        tasks_from: token.yml
```

After ```token.yml```, the fact ```hw_collector_enroll_token``` holds the enroll token. It is marked ```no_log```.

## Variables

| Name | Default | Required | Description |
| --- | --- | --- | --- |
| ```bastion_ip``` | none | yes | Address the collector binds to and clients use to reach it. |
| ```pxe_subnet``` | none | yes, unless ```collector_skip_firewalld``` is true | Provisioning subnet (CIDR) allowed to reach ```collector_port```. |
| ```collector_skip_firewalld``` | ```false``` | no | Skip the firewalld check and the rule that limits the collector port to ```pxe_subnet```. It matters when firewalld is inactive: with ```false``` the role then fails closed, with ```true``` it continues without a firewalld rule. When ```true```, the rule is skipped even if firewalld is active, so use it only when another firewall already restricts the port. |
| ```collector_user``` | ```hwcollector``` | no | System user that runs the collector. |
| ```collector_group``` | ```hwcollector``` | no | System group that runs the collector and can read the token files. |
| ```collector_dir``` | ```/opt/hw-collector``` | no | Directory that holds the collector application. |
| ```collector_venv``` | ```/opt/hw-collector/venv``` | no | Virtualenv for gunicorn and Flask. |
| ```collector_port``` | ```5000``` | no | TCP port the collector listens on. |
| ```collector_data_dir``` | ```/var/lib/hardware-inventory``` | no | Directory where reports are stored. |
| ```pxe_http_root``` | ```/var/www/html``` | no | Web root. Next-boot scripts go under ```nextboot/```. |
| ```offline_wheel_dir``` | ```/opt/offline-artifacts/wheels``` | no | Wheels for offline install. Used only when the directory exists. |
| ```collector_token_path``` | ```/etc/hw-collector/auth_token``` | no | Admin token file (full create and update). |
| ```collector_enroll_token_path``` | ```/etc/hw-collector/enroll_token``` | no | Enroll token file (create-only), rendered into the boot menu. |
| ```collector_auth_token``` | unset | no | Admin token to install. Secret. When unset, an existing file is kept or a random token is generated. |
| ```collector_enroll_token``` | unset | no | Enroll token to install. Secret. Same behavior as the admin token. |
| ```collector_max_body_bytes``` | ```1048576``` | no | Largest report body accepted, in bytes. |
| ```collector_overwrite_nextboot``` | ```false``` | no | Let a new report replace an existing next-boot script. |
| ```collector_schema_validation``` | ```false``` | no | Optional. Also store a schema 1.0 copy of each report under ```collector_data_dir/normalized/```. See Hardware report schema 1.0. |

Ansible checks these inputs against ```meta/argument_specs.yml``` when the role runs through ```roles:``` or ```include_role``` without ```tasks_from```.

## Optional components

| Component | Switch | Default | When off |
| --- | --- | --- | --- |
| Offline wheel install | ```offline_wheel_dir``` exists | directory absent | Packages are installed from PyPI, which needs internet access. |
| firewalld limit | ```collector_skip_firewalld``` | ```false``` | With the flag ```false``` and firewalld inactive, the role stops with a message. With the flag ```true```, the role continues and the port is not limited to ```pxe_subnet```. Limit the port with another firewall in that case. |
| Supplied tokens | ```collector_auth_token```, ```collector_enroll_token``` | unset | Tokens are generated on the host, or kept if the files already exist. |

Hard dependency: none on other roles. ```hw_discovery``` depends on this role for ```token.yml```.

## Examples

Keep tokens from a vault file instead of generating them:

```sh
ansible-playbook -i inventory collector.yml -e @secrets/collector.vault.yml
```

Preview changes on a host without firewalld:

```sh
ansible-playbook -i inventory collector.yml --check --diff -e collector_skip_firewalld=true
```

On a fresh host, ```--check``` predicts the token files but does not write them. The role then uses a placeholder enroll token for the rest of that check-mode run, and reports that the service would be enabled and started.

Tags: ```hw_collector``` (all tasks), ```hw_collector_tokens```, ```hw_collector_install```, ```hw_collector_firewall```.

## Tests

```sh
pytest roles/hw_collector/tests/ roles/hw_discovery/tests/
ansible-playbook roles/hw_collector/tests/bundle_allowlist.yml
```

```test_collector_standalone.py``` checks argument validation, standalone runs, ```--check``` mode, the firewalld flag, template rendering, and a second run with no changes. It needs root and systemd, and skips otherwise.

```bundle_allowlist.yml``` and ```test_primary_fpr.py``` live here but test the seed and deploy playbooks, not ```hw_collector```. ```test_collector_security.py``` tests the collector application in ```files/collector_app.py```.


## Hardware report schema 1.0

```files/schemas/hardware-report-1.0.schema.json``` is the canonical, versioned JSON schema for hardware discovery reports (JSON Schema draft 2020-12). Its SHA256 is recorded in the sibling ```.sha256``` file, so vendored copies in other repositories can be checked against it.

- ```files/schemas/validate_report.py``` validates a report. It uses only the standard library, and uses the ```jsonschema``` package when that is installed. Run ```python3 roles/hw_collector/files/schemas/validate_report.py report.json```.
- ```files/report_normalizer.py``` converts legacy reports (no ```schema_version```, such as the IPA image report with ```disks_detailed``` and ```nics_detailed```, or the in-band probe report) into schema 1.0. Dash-form MACs become lowercase colon-form MACs, and the legacy keys are kept alongside the new ones.

Optional component: set ```collector_schema_validation: true``` to have the collector write a schema 1.0 copy of every stored report to ```<collector_data_dir>/normalized/<primary_id>.json```. A report that fails validation, or that uses an unsupported major version such as ```2.0```, gets ```<primary_id>.errors.json``` there instead, plus a warning in the collector log. A later 1.x minor version, such as ```1.1```, is accepted. The raw report in ```<collector_data_dir>/<primary_id>.json``` and the POST response never change, and validation never rejects a report. With the default ```false```, the collector stores reports exactly as before.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| ```Set bastion_ip``` or argument ```bastion_ip``` is required | ```bastion_ip``` is not set. | Set it in inventory. |
| ```firewalld is not active or pxe_subnet is unset``` | firewalld is stopped, or ```pxe_subnet``` is missing. | Start firewalld and set ```pxe_subnet```, or pass ```-e collector_skip_firewalld=true```. |
| ```No matching distribution found``` during pip | ```offline_wheel_dir``` exists but lacks a pinned wheel. | Add the wheels, or remove the directory to use PyPI. |
| ```The enroll token was not written``` | The token directory is not writable. | Check ownership ```root:hwcollector``` and mode ```0750``` on the token directory. |
| Service does not start | Port in use, or bad bind address. | ```journalctl -u hw_collector```; check ```bastion_ip``` is an address on this host. |
| Reports rejected with HTTP 401 | Wrong or missing bearer token. | Use the admin token, or the enroll token for first-time enrollment. |
