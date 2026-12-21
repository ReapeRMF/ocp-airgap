"""Role-level tests for hw_collector: argument specs, standalone and --check
runs, the firewalld flag, template rendering, and idempotency.

Tests that only render templates run anywhere ansible-playbook is installed.
Tests that run the role against the host need root and a running systemd, so
they skip otherwise. Nothing here needs ansible when ansible is not installed:
the module skips instead, so the CI test job stays green without ansible-core.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROLE = Path(__file__).resolve().parents[1]
ROLES_DIR = ROLE.parent
REPO = ROLES_DIR.parent

ANSIBLE = shutil.which("ansible-playbook")
SYSTEMD = Path("/run/systemd/system").is_dir()
ROOT = os.geteuid() == 0

needs_ansible = pytest.mark.skipif(ANSIBLE is None, reason="ansible-playbook is not installed")
needs_host = pytest.mark.skipif(
    ANSIBLE is None or not ROOT or not SYSTEMD,
    reason="needs ansible-playbook, root, and a running systemd",
)

EXAMPLE = {"bastion_ip": "192.0.2.10", "pxe_subnet": "192.0.2.0/24"}


def run_play(tmp_path, tasks, extra=None, args=()):
    """Run a localhost play whose tasks are given as YAML text."""
    play = tmp_path / "play.yml"
    play.write_text(
        "---\n- name: role test\n  hosts: localhost\n  connection: local\n"
        "  gather_facts: true\n  tasks:\n" + tasks
    )
    cmd = [ANSIBLE, "-i", "localhost,", str(play), *args]
    for key, value in (extra or {}).items():
        cmd += ["-e", f"{key}={value}"]
    env = dict(os.environ, ANSIBLE_ROLES_PATH=str(ROLES_DIR), ANSIBLE_STDOUT_CALLBACK="default")
    return subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=600)


def output(result):
    return result.stdout + result.stderr


def changed_count(result):
    line = [ln for ln in output(result).splitlines() if re.match(r"^localhost\s+:\s+ok=", ln)][-1]
    return int(re.search(r"changed=(\d+)", line).group(1))


COLLECTOR = "    - ansible.builtin.include_role:\n        name: hw_collector\n"


@needs_ansible
def test_argument_specs_accept_valid_inputs(tmp_path):
    result = run_play(tmp_path, COLLECTOR, EXAMPLE, ["--check", "--syntax-check"])
    assert result.returncode == 0, output(result)
    result = run_play(tmp_path, COLLECTOR, {**EXAMPLE, "collector_port": "5001"}, ["--check"])
    assert "Validation of arguments failed" not in output(result)


@needs_ansible
@pytest.mark.parametrize(
    "extra, message",
    [
        ({"pxe_subnet": "192.0.2.0/24"}, "bastion_ip"),
        ({**EXAMPLE, "collector_port": "not-a-port"}, "collector_port"),
        ({**EXAMPLE, "collector_skip_firewalld": "maybe"}, "collector_skip_firewalld"),
        ({**EXAMPLE, "collector_max_body_bytes": "lots"}, "collector_max_body_bytes"),
    ],
)
def test_argument_specs_reject_invalid_inputs(tmp_path, extra, message):
    result = run_play(tmp_path, COLLECTOR, extra, ["--check"])
    text = output(result)
    assert result.returncode != 0
    assert "Validation of arguments failed" in text
    assert message in text


@needs_ansible
def test_missing_bastion_ip_fails_with_clear_message_before_changes(tmp_path):
    # include_role without tasks_from validates the spec. tasks_from skips it,
    # so the role's own assert is checked through the full role here.
    result = run_play(tmp_path, COLLECTOR, {}, ["--check"])
    assert result.returncode != 0
    assert "bastion_ip" in output(result)


@needs_ansible
def test_service_template_renders_with_example_vars(tmp_path):
    dest = tmp_path / "hw_collector.service"
    tasks = (
        "    - ansible.builtin.template:\n"
        f"        src: {ROLE}/templates/hw_collector.service.j2\n"
        f"        dest: {dest}\n"
        "        mode: '0644'\n"
    )
    values = {
        **EXAMPLE,
        "collector_user": "hwcollector",
        "collector_group": "hwcollector",
        "collector_dir": "/opt/hw-collector",
        "collector_venv": "/opt/hw-collector/venv",
        "collector_port": 5000,
        "collector_token_path": "/etc/hw-collector/auth_token",
        "collector_enroll_token_path": "/etc/hw-collector/enroll_token",
        "collector_max_body_bytes": 1048576,
        "collector_overwrite_nextboot": False,
    }
    result = run_play(tmp_path, tasks, {k: str(v) for k, v in values.items()})
    assert result.returncode == 0, output(result)
    text = dest.read_text()
    assert "-b 192.0.2.10:5000" in text
    assert "COLLECTOR_INVENTORY_DIR=/var/lib/hardware-inventory" in text
    assert "COLLECTOR_NEXTBOOT_DIR=/var/www/html/nextboot" in text
    assert "{{" not in text


@needs_host
def test_check_mode_on_fresh_host_does_not_fail_or_write_tokens(tmp_path):
    fresh = not Path("/etc/hw-collector").exists()
    result = run_play(
        tmp_path, COLLECTOR, {**EXAMPLE, "collector_skip_firewalld": "true"}, ["--check", "--diff"]
    )
    assert result.returncode == 0, output(result)
    if fresh:
        assert not Path("/etc/hw-collector").exists()


@needs_host
def test_standalone_run_is_idempotent(tmp_path):
    extra = {**EXAMPLE, "collector_skip_firewalld": "true"}
    first = run_play(tmp_path, COLLECTOR, extra)
    assert first.returncode == 0, output(first)
    second = run_play(tmp_path, COLLECTOR, extra, ["--diff"])
    assert second.returncode == 0, output(second)
    assert changed_count(second) == 0, output(second)
    third = run_play(tmp_path, COLLECTOR, extra, ["--check", "--diff"])
    assert third.returncode == 0, output(third)
    assert changed_count(third) == 0, output(third)


@needs_host
def test_firewalld_flag_off_fails_closed_when_firewalld_is_inactive(tmp_path):
    active = subprocess.run(
        ["systemctl", "is-active", "firewalld"], capture_output=True, text=True
    ).stdout.strip() == "active"
    if active:
        pytest.skip("firewalld is active on this host")
    result = run_play(tmp_path, COLLECTOR, EXAMPLE, ["--check"])
    assert result.returncode != 0
    assert "firewalld is not active or pxe_subnet is unset" in output(result)
    skipped = run_play(tmp_path, COLLECTOR, {**EXAMPLE, "collector_skip_firewalld": "true"}, ["--check"])
    assert skipped.returncode == 0, output(skipped)


@needs_host
def test_token_tasks_from_is_check_mode_safe(tmp_path):
    tasks = (
        "    - ansible.builtin.include_role:\n"
        "        name: hw_collector\n"
        "        tasks_from: token.yml\n"
    )
    result = run_play(tmp_path, tasks, {}, ["--check"])
    assert result.returncode == 0, output(result)
