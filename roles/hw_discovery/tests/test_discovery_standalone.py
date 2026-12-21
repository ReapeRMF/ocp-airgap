"""Role-level tests for hw_discovery: argument specs, the default no-op,
optional components on and off, --check mode, template rendering, and
idempotent boot menu deployment.

Tests that run the role against the host need root and a running systemd, so
they skip otherwise. The module skips when ansible-playbook is not installed.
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

# The role installs the RPM-family package httpd. On other families the
# package has another name, so menu deployment cannot be exercised there.
def _httpd_package_available():
    return Path("/usr/sbin/httpd").exists() or bool(shutil.which("dnf") or shutil.which("yum"))


needs_httpd_package = pytest.mark.skipif(
    not _httpd_package_available(),
    reason="menu deployment installs the httpd package (RPM-family hosts)",
)


EXAMPLE = {"bastion_ip": "192.0.2.10", "pxe_subnet": "192.0.2.0/24"}


def run_play(tmp_path, tasks, extra=None, args=()):
    play = tmp_path / "play.yml"
    play.write_text(
        "---\n- name: role test\n  hosts: localhost\n  connection: local\n"
        "  gather_facts: true\n  tasks:\n" + tasks
    )
    cmd = [ANSIBLE, "-i", "localhost,", str(play), *args]
    for key, value in (extra or {}).items():
        cmd += ["-e", f"{key}={value}"]
    env = dict(os.environ, ANSIBLE_ROLES_PATH=str(ROLES_DIR), ANSIBLE_STDOUT_CALLBACK="default")
    return subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=900)


def output(result):
    return result.stdout + result.stderr


def recap(result):
    line = [ln for ln in output(result).splitlines() if re.match(r"^localhost\s+:\s+ok=", ln)][-1]
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}


DISCOVERY = "    - ansible.builtin.include_role:\n        name: hw_discovery\n"


def tasks_from(name):
    return DISCOVERY + f"        tasks_from: {name}\n"


@needs_ansible
def test_argument_specs_accept_valid_inputs(tmp_path):
    result = run_play(
        tmp_path, DISCOVERY, {**EXAMPLE, "build_ipa_image": "false", "inband_discovery": "false"}, ["--check"]
    )
    assert result.returncode == 0, output(result)
    assert "Validation of arguments failed" not in output(result)


@needs_ansible
@pytest.mark.parametrize(
    "extra, message",
    [
        ({"build_ipa_image": "maybe"}, "build_ipa_image"),
        ({"inband_discovery": "sometimes"}, "inband_discovery"),
        ({"collector_port": "http"}, "collector_port"),
    ],
)
def test_argument_specs_reject_invalid_inputs(tmp_path, extra, message):
    result = run_play(tmp_path, DISCOVERY, {**EXAMPLE, **extra}, ["--check"])
    text = output(result)
    assert result.returncode != 0
    assert "Validation of arguments failed" in text
    assert message in text


@needs_ansible
def test_defaults_change_nothing(tmp_path):
    result = run_play(tmp_path, DISCOVERY, EXAMPLE, ["--check", "--diff"])
    assert result.returncode == 0, output(result)
    summary = recap(result)
    assert summary["changed"] == 0, output(result)
    assert summary["failed"] == 0


@needs_ansible
@pytest.mark.parametrize(
    "template",
    ["templates/httpd/ipxe.conf.j2", "templates/ipxe/boot.ipxe.j2"],
)
def test_every_template_renders_with_example_vars(tmp_path, template):
    dest = tmp_path / Path(template).name
    tasks = (
        "    - ansible.builtin.template:\n"
        f"        src: {ROLE}/{template}\n"
        f"        dest: {dest}\n"
        "        mode: '0644'\n"
    )
    result = run_play(
        tmp_path,
        tasks,
        {**EXAMPLE, "pxe_http_root": "/var/www/html", "hw_collector_enroll_token": "example-enroll-token"},
    )
    assert result.returncode == 0, output(result)
    text = dest.read_text()
    assert "{{" not in text and "{%" not in text
    if template.endswith("boot.ipxe.j2"):
        assert "http://192.0.2.10/discovery/vmlinuz" in text
        assert "example-enroll-token" in text
    else:
        assert "Require ip 192.0.2.0/24" in text


def test_all_templates_are_covered():
    found = sorted(p.relative_to(ROLE).as_posix() for p in ROLE.rglob("*.j2"))
    assert found == ["templates/httpd/ipxe.conf.j2", "templates/ipxe/boot.ipxe.j2"]


@needs_host
def test_image_build_check_mode_on_fresh_host(tmp_path):
    fresh = not Path("/etc/hw-collector").exists()
    result = run_play(tmp_path, tasks_from("build-ipa.yml"), EXAMPLE, ["--check", "--diff"])
    text = output(result)
    # build-ipa.yml must still hand off to the boot menu deploy, which creates
    # or reads the enroll token through hw_collector token.yml, restricts /ipxe
    # in httpd, and writes boot.ipxe.
    for task in (
        "Automatically deploy/refresh iPXE boot menu to match new image paths",
        "Ensure the collector token is available to the boot menu",
        "Check whether the enroll token file exists",
        "Require the provisioning subnet before publishing the boot menu",
        "Install httpd",
    ):
        assert task in text, f"{task!r} did not run\n{text}"
    if _httpd_package_available():
        assert result.returncode == 0, text
        assert "Restrict discovery web directories" in text, text
        assert "Deploy iPXE boot menu" in text, text
    else:
        # Debian test hosts have no package named httpd. The menu deploy must
        # get as far as installing httpd and fail only there.
        failed = [ln for ln in text.splitlines() if ln.startswith("fatal:")]
        assert failed, text
        assert "httpd" in text
    if fresh:
        # Check mode predicts the token files but must not write them.
        assert not Path("/etc/hw-collector").exists()


@needs_httpd_package
@needs_host
def test_build_flag_on_in_check_mode(tmp_path):
    result = run_play(tmp_path, DISCOVERY, {**EXAMPLE, "build_ipa_image": "true"}, ["--check", "--diff"])
    assert result.returncode == 0, output(result)


@needs_host
def test_menu_deploy_requires_pxe_subnet(tmp_path):
    result = run_play(tmp_path, tasks_from("deploy_ipxe_menu.yml"), {"bastion_ip": "192.0.2.10"}, ["--check"])
    assert result.returncode != 0
    assert "Set pxe_subnet" in output(result)


@needs_httpd_package
@needs_host
def test_menu_deploy_is_idempotent(tmp_path):
    menu = tasks_from("deploy_ipxe_menu.yml")
    first = run_play(tmp_path, menu, EXAMPLE)
    assert first.returncode == 0, output(first)
    second = run_play(tmp_path, menu, EXAMPLE, ["--diff"])
    assert second.returncode == 0, output(second)
    assert recap(second)["changed"] == 0, output(second)
    check = run_play(tmp_path, menu, EXAMPLE, ["--check", "--diff"])
    assert check.returncode == 0, output(check)
    assert recap(check)["changed"] == 0, output(check)
    rendered = Path("/var/www/html/ipxe/boot.ipxe").read_text()
    assert "http://192.0.2.10/discovery/" in rendered


@needs_host
def test_inband_discovery_check_mode_is_safe(tmp_path):
    result = run_play(tmp_path, DISCOVERY, {**EXAMPLE, "inband_discovery": "true"}, ["--check"])
    assert result.returncode == 0, output(result)
