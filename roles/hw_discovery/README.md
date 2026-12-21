# hw_discovery role

```hw_discovery``` prepares a bastion to discover bare-metal hardware. It builds the CentOS Stream 9 IPA discovery image, publishes the kernel and initramfs under ```ipa_output_dir```, and deploys the iPXE boot menu (```templates/ipxe/boot.ipxe.j2```) behind an httpd rule that serves ```/ipxe``` only to the provisioning subnet. It can also probe the host it runs on and post that host's inventory to the collector. It does not configure DHCP or TFTP.

Both features are optional and off by default. With defaults, running the role changes nothing. The role is standalone: copy ```roles/hw_discovery/``` together with ```roles/hw_collector/``` (a hard dependency, see below) into any playbook tree. In an integrated air-gapped pipeline, the pipeline may compile the discovery image itself; this role then only needs to deploy the boot menu, or can be left out.

## Requirements

- ```ansible-core``` 2.16 or newer.
- Collections: ```community.general``` (```community.general.modprobe```, in-band probing only), pinned in the repository ```requirements.yml```.
- ```roles/hw_collector``` next to this role. The boot menu deploy and in-band probing call ```hw_collector``` ```tasks_from: token.yml``` to create or read the tokens.
- Target: an RPM-based host with systemd and httpd available (RHEL, CentOS Stream, Rocky, Alma). Run as root or with ```become```.
- Image builds need ```ironic-python-agent-builder``` and network access to the CentOS Stream repositories, or a mirror.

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

Example playbook (```discovery.yml```) that builds the image and deploys the boot menu:

```yaml
---
- name: Build the discovery image and deploy the boot menu
  hosts: bastion
  become: true
  roles:
    - role: hw_discovery
      vars:
        build_ipa_image: true
```

Run it:

```sh
ansible-playbook -i inventory discovery.yml --check --diff   # preview
ansible-playbook -i inventory discovery.yml
```

Deploy only the boot menu, using an image built elsewhere:

```yaml
- name: Deploy the iPXE boot menu
  hosts: bastion
  become: true
  tasks:
    - ansible.builtin.include_role:
        name: hw_discovery
        tasks_from: deploy_ipxe_menu.yml
```

## Variables

| Name | Default | Required | Description |
| --- | --- | --- | --- |
| ```pxe_subnet``` | none | yes, when the boot menu is deployed | Provisioning subnet (CIDR) that httpd allows to download the boot menu. |
| ```bastion_ip``` | this host's primary IPv4 address, else ```192.0.2.10``` | no | Address clients use to reach this bastion. The fallback is a TEST-NET example address (RFC 5737). |
| ```build_ipa_image``` | ```false``` | no | Build the discovery image and deploy the boot menu when the role runs normally. |
| ```inband_discovery``` | ```false``` | no | Probe the host the role runs on and post the result to the collector. |
| ```pxe_http_root``` | ```/var/www/html``` | no | Web root. The boot menu goes under ```ipxe/```. |
| ```ipa_output_dir``` | ```{{ pxe_http_root }}/discovery``` | no | Where the built ```vmlinuz``` and ```initrd.img``` are published. |
| ```collector_port``` | ```5000``` | no | Collector port baked into the discovery image and used by in-band probing. |
| ```collector_auth_token``` | unset | no | Admin token for in-band probing. Secret. When unset, it is read from ```collector_token_path```. |
| ```collector_token_path``` | ```/etc/hw-collector/auth_token``` | no | Admin token file read by in-band probing. |
| ```hw_discovery_build_cache``` | ```/var/cache/ipa-build``` | no | Working directory for the IPA image build. An explicit path keeps the build independent of the HOME of the user who runs Ansible and of become -H. |
| ```hw_discovery_force_rebuild``` | ```false``` | no | Rebuild even when the published image exists and was built from the same settings. |

Output: the fact ```hw_collector_enroll_token``` comes from ```hw_collector``` ```token.yml``` and is rendered into the boot menu.

Ansible checks these inputs against ```meta/argument_specs.yml``` when the role runs through ```roles:``` or ```include_role``` without ```tasks_from```. A play that calls ```tasks_from: build-ipa.yml``` skips that check; the boot menu deploy still asserts ```pxe_subnet```.

## Optional components

| Component | Switch | Default | When off |
| --- | --- | --- | --- |
| IPA image build and boot menu | ```build_ipa_image``` | ```false``` | No image is built and the role does not deploy the menu. Build with a play that calls ```tasks_from: build-ipa.yml```, deploy the menu with ```tasks_from: deploy_ipxe_menu.yml```, or let an external pipeline supply the image. |
| In-band probing | ```inband_discovery``` | ```false``` | The host is not probed and nothing is posted to the collector. Use the PXE discovery image, or a static inventory, instead. |

Hard dependency: ```roles/hw_collector``` must be available next to this role whenever the boot menu is deployed or in-band probing reads the token from disk. The role declares this in its README because Ansible role metadata cannot declare a dependency on part of another role. `tasks/resolve_collector_role.yml` checks that `hw_collector/tasks/token.yml` is next to this role and picks the role name for the layout in use: `hw_collector` from the repository `roles/` directory, or `reapermf.ocp_discovery.hw_collector` from the installed collection (see the collection section of the repository README).

## Examples

Probe this host and post its inventory:

```sh
ansible-playbook -i inventory discovery.yml -e inband_discovery=true
```

Publish the image to another directory:

```sh
ansible-playbook -i inventory discovery.yml -e build_ipa_image=true -e ipa_output_dir=/srv/www/discovery
```

The image build rebuilds only when ```hw_discovery_force_rebuild``` is true, when the published ```vmlinuz``` or ```initrd.img``` is missing, or when the generated build element changed (for example after ```bastion_ip``` or ```collector_port``` changed). Otherwise it skips the build, so a second run reports no changes. The boot menu is still refreshed. Deploying the boot menu is idempotent.

Tags: ```hw_discovery``` (every task), ```hw_discovery_image``` (image build), ```hw_discovery_menu``` (boot menu deploy, including the deploy that follows the image build), and ```hw_discovery_inband``` (in-band probing). For example, ```--tags hw_discovery_menu``` deploys only the boot menu.

## Check mode

```--check``` works on a fresh host. The build command is skipped, so the copy of the kernel and initramfs is skipped when those files do not exist yet. When the token files do not exist yet, the role uses placeholder tokens for the rest of the check-mode run and never writes them.

## Tests

```sh
pytest roles/hw_discovery/tests/ roles/hw_collector/tests/
```

```test_discovery_standalone.py``` checks argument validation, the default no-op, each optional component on and off, ```--check``` mode, rendering of every template against TEST-NET example values, and idempotent menu deployment. Runs that change the host need root and systemd, and skip otherwise.

Any change to ```templates/ipxe/boot.ipxe.j2``` also needs a real PXE boot test under BIOS and UEFI before merge.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| ```Set pxe_subnet``` | The boot menu deploy needs the provisioning subnet. | Set ```pxe_subnet``` in inventory. |
| ```role 'hw_collector' was not found``` | ```hw_collector``` is not next to this role. | Copy both roles into ```roles/```. |
| ```ironic-python-agent-builder: command not found``` | The IPA builder is not installed. | Install it, or supply an image built elsewhere and deploy only the menu. |
| Boot menu returns HTTP 403 | The client is outside ```pxe_subnet```. | Check the client address and ```pxe_subnet```. |
| Machines download the menu but not the image | ```vmlinuz``` or ```initrd.img``` missing from ```ipa_output_dir```. | Build the image, or copy it into ```ipa_output_dir```. |
| ```No admin token at ...``` | In-band probing found no token file. | Run ```hw_collector``` first, or pass ```collector_auth_token```. |
| Boot menu points at ```192.0.2.10``` | No address was detected and ```bastion_ip``` is unset. | Set ```bastion_ip``` in inventory. |

## Removed defaults

```collector_dir``` and ```offline_artifacts_dir``` were defaults of this role that no task read. ```collector_dir``` also collided with the ```hw_collector``` variable of the same name, which is the collector application directory (default ```/opt/hw-collector```). Both are gone from this role. Setting either one in inventory is harmless and has no effect on ```hw_discovery```.
