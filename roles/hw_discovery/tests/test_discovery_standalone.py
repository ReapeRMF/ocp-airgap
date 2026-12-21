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



# --- Discovery image rebuild guard -------------------------------------------
#
# build-ipa.yml rebuilds only when asked (hw_discovery_force_rebuild), when a
# published file is missing, or when the generated element changed since the
# stamp of the last successful build. These tests run the real build tasks
# with a stub ironic-python-agent-builder and stop before the boot menu deploy
# (--skip-tags hw_discovery_menu), so they need neither httpd nor systemd.
# The builder runs through become with sudo's secure_path, so the stub goes in
# /usr/local/bin. The build cache and output directory point at tmp_path.

STUB_BUILDER = Path("/usr/local/bin/ironic-python-agent-builder")
MENU_TASK = "Automatically deploy/refresh iPXE boot menu to match new image paths"
BUILD_TASK = "changed: [localhost]"
BUILD_HEADER = "TASK [hw_discovery : Build custom IPA Image (CentOS Stream 9 framework)]"
SKIP_MENU = ("--skip-tags", "hw_discovery_menu")


def _sudo(args):
    prefix = [] if ROOT else ["sudo", "-n"]
    return subprocess.run([*prefix, *args], capture_output=True, text=True)


def _can_sudo():
    return ROOT or (
        shutil.which("sudo") is not None
        and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
    )


needs_stub_builder = pytest.mark.skipif(
    ANSIBLE is None or not _can_sudo(),
    reason="needs ansible-playbook and root or passwordless sudo",
)


@pytest.fixture
def stub_builder(tmp_path):
    if STUB_BUILDER.exists() or STUB_BUILDER.is_symlink():
        pytest.skip(f"{STUB_BUILDER} already exists; not replacing it")
    # The build runs as root, so hand root-owned output back before pytest
    # removes tmp_path.
    yield_cleanup = tmp_path
    log = tmp_path / "builder-calls.log"
    script = tmp_path / "stub-builder.sh"
    script.write_text(
        "#!/bin/sh\n"
        "# Stub ironic-python-agent-builder: records the call and writes the artifacts.\n"
        f"echo call >> '{log}'\n"
        "out=\n"
        "while [ $# -gt 0 ]; do\n"
        '  if [ "$1" = -o ]; then out=$2; shift; fi\n'
        "  shift\n"
        "done\n"
        '[ -n "$out" ] || exit 3\n'
        'echo stub-kernel > "$out.kernel"\n'
        'echo stub-initramfs > "$out.initramfs"\n'
    )
    installed = _sudo(["install", "-m", "0755", str(script), str(STUB_BUILDER)])
    assert installed.returncode == 0, installed.stderr
    try:
        yield log
    finally:
        _sudo(["rm", "-f", str(STUB_BUILDER)])
        if not ROOT:
            _sudo(["chown", "-R", str(os.geteuid()), str(yield_cleanup)])


def builder_calls(log):
    return len(log.read_text().splitlines()) if log.exists() else 0


def build_paths(tmp_path):
    cache = tmp_path / "cache"
    out = tmp_path / "out"
    _sudo(["chmod", "0755", str(tmp_path)])
    return {
        "hw_discovery_build_cache": str(cache),
        "ipa_output_dir": str(out),
    }, cache, out


def built(result):
    """True when the builder task ran and reported a change. A skipped task
    still prints its header, so look at the result line after the header."""
    text = output(result)
    if BUILD_HEADER not in text:
        return False
    rest = text.split(BUILD_HEADER, 1)[1]
    after = rest.split("\n", 1)[1].lstrip() if "\n" in rest else ""
    return after.startswith(BUILD_TASK)


def run_build(tmp_path, extra, args=SKIP_MENU):
    return run_play(tmp_path, tasks_from("build-ipa.yml"), {**EXAMPLE, **extra}, list(args))


def read_root(path):
    return _sudo(["cat", str(path)]).stdout


def exists_root(path):
    return _sudo(["test", "-e", str(path)]).returncode == 0


@needs_stub_builder
def test_rebuild_guard_builds_once_then_skips(tmp_path, stub_builder):
    paths, cache, out = build_paths(tmp_path)
    first = run_build(tmp_path, paths)
    assert first.returncode == 0, output(first)
    assert built(first), output(first)
    assert builder_calls(stub_builder) == 1
    assert read_root(out / "vmlinuz").strip() == "stub-kernel"
    assert read_root(out / "initrd.img").strip() == "stub-initramfs"
    stamp = read_root(cache / ".hw-discovery-element.sha256").strip()
    assert re.fullmatch(r"[0-9a-f]{64}", stamp), stamp

    second = run_build(tmp_path, paths, [*SKIP_MENU, "--diff"])
    text = output(second)
    assert second.returncode == 0, text
    assert "Report that the published discovery image is current" in text, text
    assert not built(second), text
    assert builder_calls(stub_builder) == 1
    assert recap(second)["changed"] == 0, text
    assert read_root(cache / ".hw-discovery-element.sha256").strip() == stamp

    check = run_build(tmp_path, paths, [*SKIP_MENU, "--check", "--diff"])
    assert check.returncode == 0, output(check)
    assert recap(check)["changed"] == 0, output(check)
    assert builder_calls(stub_builder) == 1


@needs_stub_builder
def test_rebuild_guard_force_rebuild(tmp_path, stub_builder):
    paths, _, _ = build_paths(tmp_path)
    assert run_build(tmp_path, paths).returncode == 0
    forced = run_build(tmp_path, {**paths, "hw_discovery_force_rebuild": "true"})
    assert forced.returncode == 0, output(forced)
    assert builder_calls(stub_builder) == 2, output(forced)
    again = run_build(tmp_path, paths)
    assert again.returncode == 0, output(again)
    assert builder_calls(stub_builder) == 2
    assert recap(again)["changed"] == 0, output(again)


@needs_stub_builder
def test_rebuild_guard_rebuilds_when_settings_change(tmp_path, stub_builder):
    paths, cache, _ = build_paths(tmp_path)
    assert run_build(tmp_path, paths).returncode == 0
    stamp = read_root(cache / ".hw-discovery-element.sha256").strip()
    changed = run_build(tmp_path, {**paths, "bastion_ip": "192.0.2.20"})
    assert changed.returncode == 0, output(changed)
    assert builder_calls(stub_builder) == 2, output(changed)
    assert read_root(cache / ".hw-discovery-element.sha256").strip() != stamp


@needs_stub_builder
@pytest.mark.parametrize("missing", ["vmlinuz", "initrd.img"])
def test_rebuild_guard_rebuilds_when_published_image_is_missing(tmp_path, stub_builder, missing):
    paths, _, out = build_paths(tmp_path)
    assert run_build(tmp_path, paths).returncode == 0
    assert _sudo(["rm", "-f", str(out / missing)]).returncode == 0
    rebuilt = run_build(tmp_path, paths)
    assert rebuilt.returncode == 0, output(rebuilt)
    assert builder_calls(stub_builder) == 2, output(rebuilt)
    assert read_root(out / missing).strip().startswith("stub-")


@needs_stub_builder
def test_menu_deploy_runs_when_rebuild_is_skipped(tmp_path, stub_builder):
    paths, _, _ = build_paths(tmp_path)
    assert run_build(tmp_path, paths).returncode == 0
    # Without --skip-tags the menu deploy follows the build decision. On hosts
    # without the httpd package it stops at "Install httpd", which is still
    # after the menu deploy started.
    second = run_build(tmp_path, paths, args=())
    text = output(second)
    assert "Report that the published discovery image is current" in text, text
    assert not built(second), text
    assert builder_calls(stub_builder) == 1
    assert MENU_TASK in text, text
    assert "Ensure the collector token is available to the boot menu" in text, text


@needs_stub_builder
def test_failed_build_leaves_no_stamp(tmp_path, stub_builder):
    paths, cache, out = build_paths(tmp_path)
    # Replace the stub with one that fails, so nothing is published.
    failing = tmp_path / "failing-builder.sh"
    failing.write_text("#!/bin/sh\nexit 1\n")
    assert _sudo(["install", "-m", "0755", str(failing), str(STUB_BUILDER)]).returncode == 0
    failed = run_build(tmp_path, paths)
    assert failed.returncode != 0, output(failed)
    assert not exists_root(cache / ".hw-discovery-element.sha256")
    assert not exists_root(out / "vmlinuz")
