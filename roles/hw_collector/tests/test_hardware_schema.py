"""Schema 1.0 checks for hardware discovery reports.

Covers the canonical schema and its recorded SHA256, the stdlib validator and
the optional jsonschema path, normalization of legacy reports, and the
collector's optional schema copies (collector_schema_validation).
"""
import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

FILES = Path(__file__).resolve().parents[1] / "files"
SCHEMAS = FILES / "schemas"
SCHEMA = SCHEMAS / "hardware-report-1.0.schema.json"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reports"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validate_report = _load("validate_report", SCHEMAS / "validate_report.py")
normalizer = _load("report_normalizer", FILES / "report_normalizer.py")
collector_app = _load("collector_app", FILES / "collector_app.py")

try:
    import jsonschema  # noqa: F401
    HAVE_JSONSCHEMA = True
except ImportError:
    HAVE_JSONSCHEMA = False

PATHS = [False] + ([True] if HAVE_JSONSCHEMA else [])


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def normalized(name):
    report, errors, _ = normalizer.process(fixture(name))
    assert errors == [], errors
    return report


def errors_for(report, prefer_jsonschema):
    return validate_report.validate(report, prefer_jsonschema=prefer_jsonschema)


def test_schema_is_draft_2020_12_and_matches_the_design():
    schema = json.loads(SCHEMA.read_text())
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "urn:ocp-airgap:hardware-report:1.0"
    assert schema["required"] == ["schema_version", "primary_id", "identity", "collected_at", "provenance"]
    assert schema["properties"]["schema_version"] == {"const": "1.0"}
    for key in ("report_id", "primary_id", "collected_at", "identity", "system", "cpu", "memory",
                "disks", "nics", "bmc", "network", "boot", "discovery", "provenance"):
        assert key in schema["properties"], key
    assert schema["additionalProperties"] is True
    mac = schema["$defs"]["macOrNull"]["anyOf"][0]["pattern"]
    assert mac == "^([0-9a-f]{2}:){5}[0-9a-f]{2}$"


def test_recorded_sha256_matches_the_schema():
    recorded = (SCHEMAS / "hardware-report-1.0.schema.json.sha256").read_text().split()
    assert recorded[1] == "hardware-report-1.0.schema.json"
    assert recorded[0] == hashlib.sha256(SCHEMA.read_bytes()).hexdigest()
    subprocess.run(["sha256sum", "-c", "hardware-report-1.0.schema.json.sha256"], cwd=SCHEMAS, check=True)


def test_a_changed_schema_fails_the_integrity_check(tmp_path):
    shutil.copy(SCHEMA, tmp_path / SCHEMA.name)
    shutil.copy(SCHEMAS / (SCHEMA.name + ".sha256"), tmp_path / (SCHEMA.name + ".sha256"))
    with (tmp_path / SCHEMA.name).open("a") as handle:
        handle.write(" ")
    result = subprocess.run(["sha256sum", "-c", SCHEMA.name + ".sha256"], cwd=tmp_path, capture_output=True)
    assert result.returncode != 0


@pytest.mark.parametrize("name", ["legacy-ipa.json", "legacy-inband.json", "legacy-btb.json"])
@pytest.mark.parametrize("prefer_jsonschema", PATHS)
def test_legacy_reports_normalize_to_valid_1_0(name, prefer_jsonschema):
    report = normalized(name)
    assert report["schema_version"] == "1.0"
    assert errors_for(report, prefer_jsonschema) == []


def test_legacy_ipa_fields_are_normalized():
    raw = fixture("legacy-ipa.json")
    before = copy.deepcopy(raw)
    report, errors, kind = normalizer.process(raw)
    assert raw == before, "normalize must not change its input"
    assert kind == "legacy" and errors == []
    assert report["identity"]["primary_mac"] == "52:54:00:12:34:56"
    assert report["identity"]["boot_mac"] == "52:54:00:12:34:56"
    assert report["mac"] == "52-54-00-12-34-56", "legacy keys are kept"
    assert report["disks_detailed"] == raw["disks_detailed"]
    assert [d["device"] for d in report["disks"]] == ["/dev/sda"]
    assert report["disks"][0]["size_bytes"] == 447 * 1024 ** 3
    assert report["disks"][0]["physical_sector_bytes"] == 4096
    assert report["disks"][0]["ssd_life_remaining_pct"] == 97
    assert [n["name"] for n in report["nics"]] == ["eno1", "eno2"]
    assert report["nics"][1]["mac"] == "52:54:00:12:34:57"
    assert report["cpu"]["count"] == 16
    assert report["memory"]["total_mb"] == 31 * 1024
    assert report["system"]["baseboard_serial"] is None, "firmware placeholder becomes null"
    assert report["collected_at"] == "2026-12-21T15:15:30Z"
    assert report["provenance"]["normalized_from"] == "legacy"
    assert report["provenance"]["discovery_mode"] == "ipa-pxe"
    assert report["primary_id"] == "abc1234"


def test_legacy_inband_and_btb_fields_are_normalized():
    inband = normalized("legacy-inband.json")
    assert inband["provenance"]["discovery_mode"] == "inband"
    assert inband["bmc"] == {"address": "192.0.2.61", "mac": "52:54:00:aa:bb:cc", "source": "ipmi-inband"}
    assert inband["memory"]["total_mb"] == 16384
    assert inband["identity"]["node_uuid"]

    btb = normalized("legacy-btb.json")
    assert btb["provenance"]["producer"] == "build-the-builder"
    assert [d["device"] for d in btb["disks"]] == ["/dev/vda"]
    assert btb["disks"][0]["size_bytes"] == 21474836480
    assert [n["name"] for n in btb["nics"]] == ["eth0"]
    assert btb["identity"]["node_uuid"] == "11111111-2222-3333-4444-555555555555"


def test_normalization_is_deterministic():
    first = normalized("legacy-ipa.json")
    second = normalized("legacy-ipa.json")
    assert first == second
    assert first["report_id"]


def test_valid_1_0_report_passes_through_unchanged():
    report = normalized("legacy-ipa.json")
    again, errors, kind = normalizer.process(report)
    assert kind == "1.0" and errors == [] and again == report


@pytest.mark.parametrize("prefer_jsonschema", PATHS)
def test_invalid_reports_are_rejected(prefer_jsonschema):
    base = normalized("legacy-ipa.json")

    bad_mac = copy.deepcopy(base)
    bad_mac["identity"]["primary_mac"] = "52-54-00-12-34-56"
    assert any("identity.primary_mac" in e for e in errors_for(bad_mac, prefer_jsonschema))

    missing_identity = copy.deepcopy(base)
    del missing_identity["identity"]
    assert any("identity" in e and "required" in e for e in errors_for(missing_identity, prefer_jsonschema))

    bad_time = copy.deepcopy(base)
    bad_time["collected_at"] = "yesterday"
    assert errors_for(bad_time, prefer_jsonschema)

    bad_count = copy.deepcopy(base)
    bad_count["cpu"]["count"] = "16"
    assert errors_for(bad_count, prefer_jsonschema)

    bad_mode = copy.deepcopy(base)
    bad_mode["provenance"]["discovery_mode"] = "pxe"
    assert errors_for(bad_mode, prefer_jsonschema)


@pytest.mark.parametrize("prefer_jsonschema", PATHS)
def test_unknown_minor_is_accepted_and_unknown_major_is_not(prefer_jsonschema):
    base = normalized("legacy-ipa.json")
    minor = dict(base, schema_version="1.1", future_field={"x": 1})
    assert validate_report.classify(minor) == "1.x"
    assert errors_for(minor, prefer_jsonschema) == []
    report, errors, kind = normalizer.process(minor)
    assert errors == [] and report["schema_version"] == "1.1"

    for version in ("2.0", "0.9", 1, None):
        major = dict(base, schema_version=version)
        assert validate_report.classify(major) == "unsupported", version
        assert errors_for(major, prefer_jsonschema), version
        report, errors, kind = normalizer.process(major)
        assert report is None and errors, version


def test_legacy_report_without_primary_id_fails_validation_cleanly():
    report, errors, kind = normalizer.process({"serial_number": "X"})
    assert report is None and errors


@pytest.mark.skipif(not HAVE_JSONSCHEMA, reason="jsonschema is not installed")
def test_stdlib_and_jsonschema_agree():
    base = normalized("legacy-ipa.json")
    cases = [base, dict(base, schema_version="1.3"), dict(base, schema_version="2.0"), fixture("legacy-ipa.json")]
    for mutate in (
        lambda r: r["identity"].__setitem__("boot_mac", "bad"),
        lambda r: r.pop("provenance"),
        lambda r: r.__setitem__("collected_at", "2026-13-01T00:00:00Z"),
        lambda r: r.__setitem__("primary_id", "bad id"),
        lambda r: r["disks"].append({"size_bytes": 1}),
        lambda r: r["memory"].__setitem__("total_mb", -1),
        lambda r: r["identity"].__setitem__("node_uuid", "not-a-uuid"),
    ):
        case = copy.deepcopy(base)
        mutate(case)
        cases.append(case)
    for case in cases:
        stdlib = bool(errors_for(case, False))
        library = bool(errors_for(case, True))
        assert stdlib == library, (case.get("schema_version"), errors_for(case, False), errors_for(case, True))


def test_command_line_validator(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(normalized("legacy-ipa.json")))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(fixture("legacy-ipa.json")))
    script = str(SCHEMAS / "validate_report.py")
    assert subprocess.run([sys.executable, script, str(good)], capture_output=True).returncode == 0
    assert subprocess.run([sys.executable, script, str(bad)], capture_output=True).returncode == 1


def _client(tmp_path, schema_validation):
    inventory = tmp_path / "inventory"
    nextboot = tmp_path / "nextboot"
    inventory.mkdir()
    nextboot.mkdir()
    app = collector_app.create_app(
        str(inventory), str(nextboot), "admin-token", "192.0.2.10",
        enroll_token="enroll-token", schema_validation=schema_validation,
    )
    return app.test_client(), inventory


def _post(client, payload, token="admin-token"):
    return client.post(
        "/api/inventory", data=json.dumps(payload), content_type="application/json",
        headers={"Authorization": "Bearer " + token},
    )


def test_collector_default_stores_only_the_raw_report(tmp_path):
    client, inventory = _client(tmp_path, False)
    response = _post(client, fixture("legacy-ipa.json"))
    assert response.status_code == 200
    assert sorted(p.name for p in inventory.iterdir()) == ["abc1234.json"]


def test_collector_schema_validation_writes_normalized_copy(tmp_path):
    client, inventory = _client(tmp_path, True)
    raw = fixture("legacy-ipa.json")
    response = _post(client, raw, token="enroll-token")
    assert response.status_code == 200
    assert response.get_json() == {
        "status": "ok", "primary_id": "abc1234", "next": "openshift_installer", "nextboot": "written",
    }
    stored = json.loads((inventory / "abc1234.json").read_text())
    assert stored["mac"] == "52-54-00-12-34-56" and "schema_version" not in stored
    copy_ = json.loads((inventory / "normalized" / "abc1234.json").read_text())
    assert copy_["schema_version"] == "1.0"
    assert copy_["identity"]["primary_mac"] == "52:54:00:12:34:56"
    assert (inventory / "normalized" / "abc1234.json").stat().st_mode & 0o777 == 0o640


def test_collector_schema_validation_records_errors_without_rejecting(tmp_path):
    client, inventory = _client(tmp_path, True)
    response = _post(client, {"primary_id": "node2", "schema_version": "2.0"})
    assert response.status_code == 200
    assert (inventory / "node2.json").is_file()
    errors = json.loads((inventory / "normalized" / "node2.errors.json").read_text())
    assert errors["kind"] == "unsupported"
    assert not (inventory / "normalized" / "node2.json").exists()

    response = _post(client, {"primary_id": "node2", "schema_version": "1.0"})
    assert response.status_code == 200
    assert (inventory / "normalized" / "node2.errors.json").is_file()
    assert (inventory / "node2.json").is_file()
