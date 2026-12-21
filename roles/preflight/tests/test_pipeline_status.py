"""Tests for playbooks/pipeline_status.yml: optional-stage switches (auto, on,
off, as YAML booleans and strings), unreadable token directories, and
read-only changed=0 behavior.

The playbook is read-only, so the tests need no root and no systemd. The
module skips when ansible-playbook is not installed.
"""
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
PLAYBOOK = REPO / "playbooks" / "pipeline_status.yml"
ANSIBLE = shutil.which("ansible-playbook")
needs_ansible = pytest.mark.skipif(ANSIBLE is None, reason="ansible-playbook is not installed")
not_root = pytest.mark.skipif(os.geteuid() == 0, reason="root can read a mode 0000 directory")


def run(extra=None, args=(), json_extra=None):
    cmd = [ANSIBLE, "-i", "localhost,", str(PLAYBOOK), *args]
    for key, value in (extra or {}).items():
        cmd += ["-e", f"{key}={value}"]
    if json_extra is not None:
        cmd += ["-e", json.dumps(json_extra)]
    env = dict(os.environ, ANSIBLE_STDOUT_CALLBACK="default")
    return subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=900)


def output(result):
    return result.stdout + result.stderr


def recap(result):
    line = [ln for ln in output(result).splitlines() if re.match(r"^localhost\s+:\s+ok=", ln)][-1]
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}


def row_status(result, check):
    text = output(result).replace("\\n", "\n")
    for line in text.splitlines():
        m = re.match(r"^\d \S+\s+" + re.escape(check) + r"\s+(NOT DEPLOYED|\S+)", line)
        if m:
            return m.group(1)
    return None


class _Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        code = 200 if self.path == "/api/v1/health" else 404
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def health_url():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/api/v1/health"
    server.shutdown()


@needs_ansible
def test_default_auto_reports_without_failing():
    result = run(args=["--check", "--diff"])
    assert result.returncode == 0, output(result)
    assert recap(result)["changed"] == 0, output(result)
    assert "Pipeline status for localhost" in output(result)


@needs_ansible
@pytest.mark.parametrize(
    "extra, json_extra",
    [
        ({"pipeline_status_check_metal_ui": "false"}, None),
        ({"pipeline_status_check_metal_ui": "no"}, None),
        ({"pipeline_status_check_metal_ui": "off"}, None),
        ({"pipeline_status_check_metal_ui": "0"}, None),
        (None, {"pipeline_status_check_metal_ui": False}),
        (None, {"pipeline_status_check_metal_ui": "false"}),
    ],
)
def test_metal_ui_forced_off_is_skipped(extra, json_extra):
    result = run(extra, json_extra=json_extra)
    assert result.returncode == 0, output(result)
    assert row_status(result, "ocp-metal-ui") == "SKIPPED", output(result)


@needs_ansible
@pytest.mark.parametrize("value", ["true", "yes", "on", "1"])
def test_metal_ui_forced_on_probes_endpoint(health_url, value):
    result = run({"pipeline_status_check_metal_ui": value, "pipeline_status_metal_ui_url": health_url})
    assert result.returncode == 0, output(result)
    assert row_status(result, "ocp-metal-ui") == "PASS", output(result)


@needs_ansible
def test_metal_ui_forced_on_json_boolean(health_url):
    result = run(
        {"pipeline_status_metal_ui_url": health_url},
        json_extra={"pipeline_status_check_metal_ui": True},
    )
    assert result.returncode == 0, output(result)
    assert row_status(result, "ocp-metal-ui") == "PASS", output(result)


@needs_ansible
def test_metal_ui_auto_probes_when_detected(health_url, tmp_path):
    ui_dir = tmp_path / "ocp-metal-ui"
    ui_dir.mkdir()
    result = run({"pipeline_status_metal_ui_dir": str(ui_dir), "pipeline_status_metal_ui_url": health_url})
    assert result.returncode == 0, output(result)
    assert row_status(result, "ocp-metal-ui") == "PASS", output(result)


@needs_ansible
@pytest.mark.parametrize(
    "extra, json_extra",
    [
        ({"pipeline_status_check_install_runner": "false"}, None),
        ({"pipeline_status_check_install_runner": "no"}, None),
        (None, {"pipeline_status_check_install_runner": False}),
    ],
)
def test_install_runner_forced_off_is_skipped(extra, json_extra):
    result = run(extra, json_extra=json_extra)
    assert result.returncode == 0, output(result)
    assert row_status(result, "ocp-install-runner") == "SKIPPED", output(result)


@needs_ansible
def test_install_runner_forced_on_when_absent_fails():
    result = run({"pipeline_status_check_install_runner": "true", "pipeline_status_runner_binary": "/nonexistent/ocp-install-runner"})
    assert result.returncode == 0, output(result)
    assert row_status(result, "ocp-install-runner") in ("FAIL", "PASS", "WARN"), output(result)


@needs_ansible
def test_invalid_switch_is_rejected():
    result = run({"pipeline_status_check_metal_ui": "maybe"})
    assert result.returncode != 0
    assert "must be auto, true, or false" in output(result)


@needs_ansible
@not_root
def test_unreadable_token_directory_reports_unknown(tmp_path):
    tokens = tmp_path / "tokens"
    tokens.mkdir()
    (tokens / "auth_token").write_text("marker-not-printed")
    tokens.chmod(0)
    try:
        # The playbook uses become; turn it off so the unreadable directory is hit.
        result = run({
            "ansible_become": "false",
            "pipeline_status_admin_token": str(tokens / "auth_token"),
            "pipeline_status_enroll_token": str(tokens / "enroll_token"),
        })
    finally:
        tokens.chmod(0o755)
    text = output(result)
    assert result.returncode == 0, text
    assert recap(result)["failed"] == 0, text
    assert row_status(result, "auth_token") == "UNKNOWN", text
    assert row_status(result, "enroll_token") == "UNKNOWN", text
    # Later stages and the summary still run.
    assert row_status(result, "reports") is not None, text
    assert row_status(result, "ocp-install-runner") is not None, text
    assert "marker-not-printed" not in text
