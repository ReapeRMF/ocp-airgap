"""Role-level tests for preflight: argument specs, read-only changed=0 behavior,
--check mode, strict and non-strict reporting, fail-fast, optional checks on
and off, offline wheels, disk thresholds, and the optional ocp-metal-ui probe.

Every run is read-only, so the tests need no root and no systemd. The module
skips when ansible-playbook is not installed.
"""
import http.server
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

ROLE = Path(__file__).resolve().parents[1]
ROLES_DIR = ROLE.parent
REPO = ROLES_DIR.parent

ANSIBLE = shutil.which("ansible-playbook")
needs_ansible = pytest.mark.skipif(ANSIBLE is None, reason="ansible-playbook is not installed")

PREFLIGHT = "    - ansible.builtin.include_role:\n        name: preflight\n"
# Keep the host's own service state out of the result unless a test wants it.
QUIET = {
    "preflight_check_firewalld": "false",
    "preflight_check_httpd": "false",
    "bastion_ip": "198.51.100.10",
    "pxe_subnet": "198.51.100.0/24",
    "preflight_require_local_bastion_ip": "false",
}


def run_play(tmp_path, tasks=PREFLIGHT, extra=None, args=()):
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


def summary_row(result, check):
    # The debug callback prints the multi-line summary as one JSON string.
    for line in output(result).replace("\\n", "\n").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in ("PASS", "WARN", "FAIL") and " ".join(parts[1:]).startswith(check):
            return parts[0]
    return None


def wheels(tmp_path, count):
    d = tmp_path / "wheels"
    d.mkdir()
    for i in range(count):
        (d / f"pkg{i}-1.0-py3-none-any.whl").write_bytes(b"")
    return d


@needs_ansible
def test_argument_specs_accept_valid_inputs(tmp_path):
    result = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false", "preflight_disk_min_free_gib": "0"})
    assert result.returncode == 0, output(result)
    assert "Validation of arguments failed" not in output(result)


@needs_ansible
@pytest.mark.parametrize(
    "extra, message",
    [
        ({"preflight_check_network": "maybe"}, "preflight_check_network"),
        ({"preflight_strict": "sometimes"}, "preflight_strict"),
        ({"preflight_min_wheels": "many"}, "preflight_min_wheels"),
        ({"preflight_check_metal_ui": "later"}, "preflight_check_metal_ui"),
    ],
)
def test_argument_specs_reject_invalid_inputs(tmp_path, extra, message):
    result = run_play(tmp_path, extra={**QUIET, **extra}, args=["--check"])
    text = output(result)
    assert result.returncode != 0
    assert "Validation of arguments failed" in text
    assert message in text


@needs_ansible
@pytest.mark.parametrize("args", [(), ("--check", "--diff")])
def test_role_is_read_only(tmp_path, args):
    result = run_play(tmp_path, extra={"preflight_strict": "false"}, args=args)
    assert result.returncode == 0, output(result)
    summary = recap(result)
    assert summary["changed"] == 0, output(result)
    assert summary["failed"] == 0
    assert "Preflight summary for localhost" in output(result)


@needs_ansible
def test_example_playbook_is_read_only(tmp_path):
    cmd = [ANSIBLE, "-i", str(ROLE / "tests" / "inventory"), str(ROLE / "tests" / "test.yml"),
           "-e", "preflight_strict=false", "--check"]
    env = dict(os.environ, ANSIBLE_ROLES_PATH=str(ROLES_DIR))
    result = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, output(result)
    assert recap(result)["changed"] == 0, output(result)


@needs_ansible
def test_non_strict_reports_failures_without_failing(tmp_path):
    result = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false", "preflight_disk_min_free_gib": "99999999"})
    assert result.returncode == 0, output(result)
    assert summary_row(result, "disk /var/lib") == "FAIL", output(result)


@needs_ansible
def test_strict_fails_at_the_end_after_the_summary(tmp_path):
    result = run_play(tmp_path, extra={**QUIET, "preflight_disk_min_free_gib": "99999999"})
    text = output(result)
    assert result.returncode != 0
    assert "Preflight summary for localhost" in text
    assert "failed. See the preflight summary above" in text
    # Every disk path is still reported: the run did not stop at the first FAIL.
    for path in ("/var/www", "/var/lib", "/opt"):
        assert summary_row(result, f"disk {path}") == "FAIL", text


@needs_ansible
def test_fail_fast_stops_at_the_first_failure(tmp_path):
    result = run_play(
        tmp_path,
        extra={**QUIET, "pxe_subnet": "not-a-subnet", "preflight_fail_fast": "true"},
    )
    text = output(result)
    assert result.returncode != 0
    assert "preflight_fail_fast is true and pxe_subnet failed" in text
    assert "Preflight summary for localhost" not in text


@needs_ansible
@pytest.mark.parametrize(
    "value, expected",
    [
        ("192.0.2.0/24", "WARN"),
        ("198.51.100.0/24", "PASS"),
        ("198.51.100.0/33", "FAIL"),
        ("198.51.100.0", "FAIL"),
        ("", "WARN"),
    ],
)
def test_pxe_subnet_validation(tmp_path, value, expected):
    extra = {**QUIET, "preflight_strict": "false", "pxe_subnet": value}
    result = run_play(tmp_path, extra=extra)
    assert result.returncode == 0, output(result)
    assert summary_row(result, "pxe_subnet") == expected, output(result)


@needs_ansible
@pytest.mark.parametrize(
    "value, expected",
    [("192.0.2.10", "WARN"), ("999.1.1.1", "FAIL"), ("198.51.100.10", "PASS")],
)
def test_bastion_ip_validation(tmp_path, value, expected):
    result = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false", "bastion_ip": value})
    assert result.returncode == 0, output(result)
    assert summary_row(result, "bastion_ip") == expected, output(result)


@needs_ansible
def test_offline_wheels_count(tmp_path):
    missing = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false",
                                        "preflight_offline_wheel_dir": str(tmp_path / "nope")})
    assert summary_row(missing, "offline_wheels") == "WARN", output(missing)
    empty = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false",
                                      "preflight_offline_wheel_dir": str(wheels(tmp_path, 0))})
    assert summary_row(empty, "offline_wheels") == "WARN", output(empty)
    full_dir = tmp_path / "full"
    full_dir.mkdir()
    stocked = wheels(full_dir, 3)
    full = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false",
                                     "preflight_offline_wheel_dir": str(stocked)})
    assert summary_row(full, "offline_wheels") == "PASS", output(full)
    assert "holds 3 .whl" in output(full)


@needs_ansible
def test_disk_threshold_and_missing_path(tmp_path):
    ok = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false", "preflight_disk_min_free_gib": "0"})
    assert summary_row(ok, "disk /opt") == "PASS", output(ok)


@needs_ansible
def test_missing_disk_path_uses_nearest_parent(tmp_path):
    play_vars = tmp_path / "vars.yml"
    play_vars.write_text("---\npreflight_disk_paths:\n  - /no/such/preflight/path\n")
    result = run_play(
        tmp_path,
        extra={**QUIET, "preflight_strict": "false", "preflight_disk_min_free_gib": "0"},
        args=["-e", f"@{play_vars}"],
    )
    assert result.returncode == 0, output(result)
    assert summary_row(result, "disk /no/such/preflight/path") == "PASS", output(result)
    assert "nearest existing parent" in output(result)


@needs_ansible
def test_optional_checks_off_are_not_reported(tmp_path):
    result = run_play(
        tmp_path,
        extra={
            "preflight_strict": "false",
            "preflight_check_network": "false",
            "preflight_check_firewalld": "false",
            "preflight_check_httpd": "false",
            "preflight_check_offline_wheels": "false",
            "preflight_check_disk": "false",
        },
    )
    text = output(result)
    assert result.returncode == 0, text
    assert "PASS=0  WARN=0  FAIL=0" in text
    assert "ocp-metal-ui" not in text.split("Preflight summary")[1]


class _Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        code = 200 if self.path == "/api/v1/health" else 404
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def health_server():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


@needs_ansible
def test_metal_ui_probe_when_enabled(tmp_path, health_server):
    up = run_play(tmp_path, extra={**QUIET, "preflight_check_metal_ui": "true",
                                   "preflight_metal_ui_url": f"http://127.0.0.1:{health_server}/api/v1/health"})
    assert up.returncode == 0, output(up)
    assert summary_row(up, "ocp-metal-ui") == "PASS", output(up)
    down = run_play(tmp_path, extra={**QUIET, "preflight_strict": "false", "preflight_check_metal_ui": "true",
                                     "preflight_metal_ui_url": "http://127.0.0.1:9/api/v1/health"})
    assert summary_row(down, "ocp-metal-ui") == "FAIL", output(down)


@needs_ansible
def test_tags_limit_the_checks_but_keep_the_summary(tmp_path):
    play = tmp_path / "roles_play.yml"
    play.write_text("---\n- name: role test\n  hosts: localhost\n  connection: local\n  gather_facts: true\n  roles:\n    - preflight\n")
    cmd = [ANSIBLE, "-i", "localhost,", str(play), "--tags", "preflight_disk"]
    for key, value in {**QUIET, "preflight_strict": "false"}.items():
        cmd += ["-e", f"{key}={value}"]
    env = dict(os.environ, ANSIBLE_ROLES_PATH=str(ROLES_DIR), ANSIBLE_STDOUT_CALLBACK="default")
    result = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=900)
    text = output(result)
    assert result.returncode == 0, text
    assert summary_row(result, "disk /opt") is not None, text
    assert summary_row(result, "pxe_subnet") is None, text
    assert "Preflight summary for localhost" in text
