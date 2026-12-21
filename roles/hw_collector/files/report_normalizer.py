#!/usr/bin/env python3
"""Normalize hardware discovery reports to schema 1.0.

Standard library only. Legacy producers send no schema_version:

- ocp-airgap IPA image: dash-form MACs, disks_detailed[], nics_detailed[],
  cpu_count as a string, memory as a human string such as "31Gi".
- ocp-airgap in-band probe: serial_number, ram_total_mb, management_ip,
  management_mac, discovery_method.
- build-the-builder discovery script: lsblk disks[] tree and ip -j nics[].

normalize(report) returns a new dict in schema 1.0 and never changes its
input. The legacy top-level keys are kept alongside the new ones, so older
readers keep working. A report that is already 1.0 (or a later 1.x) is
returned as a copy. An unsupported major version raises ValueError.

process(report) is the entry point for the collector. It returns
(normalized_or_None, errors, kind) and never raises.
"""
import copy
import datetime
import importlib.util
import os
import re
import sys
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_validator():
    path = os.path.join(_HERE, "schemas", "validate_report.py")
    spec = importlib.util.spec_from_file_location("hw_collector_validate_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _load_validator()

SCHEMA_VERSION = "1.0"
COLLECTOR_VERSION = "ocp-airgap-hw_collector/1.0"

# Namespace for derived identifiers. NAMESPACE_URL matches the adapter rule
# used by build-the-builder, so existing nodes keep their identity.
_NAMESPACE = uuid.NAMESPACE_URL

# Placeholder strings firmware puts in identity fields. Compared lowercase.
UNUSABLE_IDENTIFIERS = {
    "",
    "unknown",
    "none",
    "null",
    "n/a",
    "na",
    "not specified",
    "not available",
    "to be filled by o.e.m.",
    "default string",
    "system serial number",
    "chassis serial number",
    "0123456789",
    "0",
}
_UNUSABLE_UUIDS = {
    "00000000-0000-0000-0000-000000000000",
    "ffffffff-ffff-ffff-ffff-ffffffffffff",
}

_MAC_RE = re.compile(r"([0-9a-f]{2}:){5}[0-9a-f]{2}\Z")
_SIZE_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*([kmgtpe]?)(i?)b?\Z", re.IGNORECASE)
_UNIT_POWER = {"": 0, "k": 1, "m": 2, "g": 3, "t": 4, "p": 5, "e": 6}


def clean_text(value):
    """Return a stripped string, or None for empty and placeholder values."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.lower() in UNUSABLE_IDENTIFIERS:
        return None
    return text


def clean_uuid(value):
    text = clean_text(value)
    if text is None:
        return None
    text = text.lower().strip("{}")
    if text.startswith("urn:uuid:"):
        text = text[len("urn:uuid:"):]
    if not validator.is_uuid(text) or text in _UNUSABLE_UUIDS:
        return None
    return text


def normalize_mac(value):
    """Lowercase colon-form MAC, or None. Dash, dot, and bare forms are accepted."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace("-", ":").replace(".", "")
    if ":" not in text and len(text) == 12:
        text = ":".join(text[i:i + 2] for i in range(0, 12, 2))
    if not _MAC_RE.fullmatch(text) or text == "00:00:00:00:00:00":
        return None
    return text


def to_int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"-?[0-9]+", text):
            return int(text)
    return None


def to_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "yes", "1"):
            return True
        if text in ("false", "no", "0"):
            return False
    return None


def memory_to_mb(value):
    """MiB from an integer MiB count or a human string such as 31Gi, 512M, 16G."""
    number = to_int(value)
    if number is not None:
        return number if number >= 0 else None
    if not isinstance(value, str):
        return None
    match = _SIZE_RE.fullmatch(value.strip())
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2).lower()
    binary = bool(match.group(3))
    power = _UNIT_POWER[unit]
    if binary or unit == "":
        mib = amount * (1024 ** (power - 2)) if power >= 2 else amount / (1024 ** (2 - power))
    else:
        mib = amount * (1000 ** power) / (1024 ** 2)
    return int(round(mib))


def to_utc(value, fallback=None):
    """RFC 3339 UTC string from a timestamp, or fallback (default: now)."""
    parsed = None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.datetime.fromisoformat(text)
        except ValueError:
            parsed = None
    if parsed is None:
        parsed = fallback or datetime.datetime.now(datetime.timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def node_uuid_for(system_uuid, serial, primary_id, mac):
    """The UI node key: a real system UUID, else uuid5 of serial, id, or MAC."""
    if system_uuid:
        return system_uuid
    seed = serial or primary_id or mac or "unknown"
    return str(uuid.uuid5(_NAMESPACE, "urn:hw-discovery:" + str(seed)))


def _first(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _disk_from_detailed(item):
    size_bytes = to_int(item.get("size_bytes"))
    if size_bytes is None:
        # lsblk -b reports bytes in "size".
        size_bytes = to_int(item.get("size"))
    if size_bytes is None:
        gib = to_int(item.get("size_gib"))
        size_bytes = gib * 1024 ** 3 if gib is not None else None
    life = to_int(item.get("ssd_life_remaining_pct", item.get("ssd_life_remaining")))
    if life is not None and not 0 <= life <= 100:
        life = None
    return {
        "device": str(item.get("device") or item.get("path") or item.get("name") or ""),
        "by_path": clean_text(item.get("by_path")),
        "by_id": clean_text(item.get("by_id")),
        "model": clean_text(item.get("model")),
        "vendor": clean_text(item.get("vendor")),
        "serial": clean_text(item.get("serial")),
        "wwn": clean_text(item.get("wwn")),
        "transport": clean_text(item.get("transport", item.get("tran"))),
        "size_bytes": size_bytes,
        "rotational": to_bool(item.get("rotational", item.get("rota"))),
        "hctl": clean_text(item.get("hctl")),
        "physical_sector_bytes": to_int(item.get("physical_sector_bytes", item.get("sector_size"))),
        "ssd_life_remaining_pct": life,
    }


def _walk_lsblk(nodes, out):
    for node in nodes:
        if not isinstance(node, dict):
            continue
        kind = node.get("type")
        if kind in (None, "disk"):
            disk = _disk_from_detailed(node)
            if disk["device"] and not disk["device"].startswith("/"):
                disk["device"] = "/dev/" + disk["device"]
            out.append(disk)
        children = node.get("children")
        if isinstance(children, list) and kind not in (None, "disk"):
            _walk_lsblk(children, out)


def normalize_disks(report):
    detailed = report.get("disks_detailed")
    if isinstance(detailed, list):
        return [_disk_from_detailed(d) for d in detailed if isinstance(d, dict)]
    disks = report.get("disks")
    if isinstance(disks, dict):
        disks = disks.get("blockdevices")
    if isinstance(disks, list):
        if any(isinstance(d, dict) and "blockdevices" in d for d in disks):
            pass
        out = []
        looks_like_lsblk = any(
            isinstance(d, dict) and ("path" in d or "rota" in d or "children" in d or "kname" in d)
            and "size_bytes" not in d
            for d in disks
        )
        if looks_like_lsblk:
            _walk_lsblk(disks, out)
            return out
        return [_disk_from_detailed(d) for d in disks if isinstance(d, dict)]
    return []


def _nic_from(item):
    mac = normalize_mac(_first(item.get("mac"), item.get("address"), item.get("mac_address")))
    ipv4 = item.get("ipv4")
    if ipv4 is None and isinstance(item.get("addr_info"), list):
        for addr in item["addr_info"]:
            if isinstance(addr, dict) and addr.get("family") == "inet" and addr.get("scope") == "global":
                ipv4 = addr.get("local")
                break
    speed = to_int(item.get("speed_mbps", item.get("speed")))
    if speed is not None and speed < 0:
        speed = None
    return {
        "name": str(_first(item.get("name"), item.get("ifname"), "")),
        "mac": mac,
        "speed_mbps": speed,
        "state": clean_text(item.get("state", item.get("operstate"))),
        "driver": clean_text(item.get("driver")),
        "pci_address": clean_text(item.get("pci_address")),
        "is_boot_interface": to_bool(item.get("is_boot_interface")),
        "ipv4": clean_text(ipv4),
    }


def normalize_nics(report):
    source = report.get("nics_detailed")
    if not isinstance(source, list):
        source = report.get("nics", report.get("interfaces"))
    if not isinstance(source, list):
        return []
    nics = []
    for item in source:
        if not isinstance(item, dict):
            continue
        name = _first(item.get("name"), item.get("ifname"))
        if name in (None, "lo"):
            continue
        nics.append(_nic_from(item))
    return nics


def _discovery_mode(report):
    method = str(report.get("discovery_method") or "").lower()
    source = str(report.get("source") or "").lower()
    if method or "management_ip" in report or "serial_number" in report and "system" not in report:
        return "inband"
    if "virtual" in source:
        return "virtual-media"
    if source.startswith("hw-discovery"):
        return "ipa-pxe"
    return "legacy"


def normalize(report, received_at=None):
    """Return a schema 1.0 copy of report. Raises ValueError for unsupported versions."""
    if not isinstance(report, dict):
        raise ValueError("report must be a JSON object")
    kind = validator.classify(report)
    if kind in (validator.CURRENT, validator.COMPATIBLE):
        return copy.deepcopy(report)
    if kind == validator.UNSUPPORTED:
        raise ValueError(f"unsupported schema_version {report.get('schema_version')!r}")

    out = copy.deepcopy(report)
    system = report.get("system") if isinstance(report.get("system"), dict) else {}
    cpu = report.get("cpu") if isinstance(report.get("cpu"), dict) else {}

    primary_id = report.get("primary_id")
    primary_id = str(primary_id).strip().lower() if primary_id is not None else ""

    serial = _first(clean_text(system.get("serial")), clean_text(report.get("serial_number")))
    system_uuid = clean_uuid(system.get("uuid"))
    primary_mac = _first(normalize_mac(report.get("mac")), normalize_mac(report.get("management_mac")))
    boot_mac = normalize_mac(report.get("boot_mac"))
    mode = _discovery_mode(report)

    nics = normalize_nics(report)
    if primary_mac is None:
        for nic in nics:
            if nic["mac"]:
                primary_mac = nic["mac"]
                break
    if boot_mac is None and mode == "ipa-pxe":
        for nic in nics:
            if nic["is_boot_interface"] and nic["mac"]:
                boot_mac = nic["mac"]
                break

    out["schema_version"] = SCHEMA_VERSION
    out["primary_id"] = primary_id
    out["collected_at"] = to_utc(report.get("timestamp"), fallback=received_at)
    out["identity"] = {
        "serial": serial,
        "uuid": system_uuid,
        "hostname": clean_text(report.get("hostname")),
        "primary_mac": primary_mac,
        "boot_mac": boot_mac,
        "node_uuid": node_uuid_for(system_uuid, serial, primary_id, primary_mac),
    }
    boot_mode = clean_text(system.get("boot_mode"))
    if boot_mode is not None:
        lowered = boot_mode.lower()
        boot_mode = "UEFI" if lowered in ("uefi", "efi") else "Legacy" if lowered in ("legacy", "bios") else None
    out["system"] = {
        "manufacturer": _first(clean_text(system.get("manufacturer")), clean_text(report.get("manufacturer"))),
        "product": clean_text(system.get("product")),
        "version": clean_text(system.get("version")),
        "sku": clean_text(system.get("sku")),
        "chassis_serial": clean_text(system.get("chassis_serial")),
        "baseboard_serial": clean_text(system.get("baseboard_serial")),
        "boot_mode": boot_mode,
        "architecture": clean_text(report.get("os_architecture")),
    }
    model = clean_text(cpu.get("model"))
    if model is None and isinstance(cpu.get("lscpu"), list):
        for row in cpu["lscpu"]:
            if isinstance(row, dict) and str(row.get("field", "")).startswith("Model name"):
                model = clean_text(row.get("data"))
                break
    out["cpu"] = {
        "count": _first(to_int(report.get("cpu_count")), to_int(cpu.get("count"))),
        "model": model,
        "microcode": clean_text(report.get("cpu_microcode")),
    }
    memory = report.get("memory")
    total_mb = to_int(report.get("ram_total_mb"))
    if total_mb is None:
        total_mb = memory_to_mb(memory.get("total_mb") if isinstance(memory, dict) else memory)
    out["memory"] = {"total_mb": total_mb}
    out["disks"] = normalize_disks(report)
    out["nics"] = nics
    bmc_mac = normalize_mac(report.get("management_mac")) if mode == "inband" else None
    out["bmc"] = {
        "address": clean_text(report.get("management_ip")) if mode == "inband" else None,
        "mac": bmc_mac,
        "source": "ipmi-inband" if mode == "inband" and clean_text(report.get("management_ip")) else None,
    }
    lldp = report.get("lldp_neighbors", report.get("lldp"))
    out["network"] = {
        "current_ip": clean_text(report.get("current_ip")),
        "boot_interface": clean_text(report.get("boot_interface")),
        "lldp_neighbors": copy.deepcopy(lldp) if isinstance(lldp, (dict, list)) else None,
    }
    out["boot"] = {
        "boot_sequence": clean_text(report.get("boot_sequence")),
        "active_boot_target": clean_text(report.get("active_boot_target")),
    }
    wipe = clean_text(report.get("wipe_mode"))
    chain = clean_text(report.get("chain_mode"))
    out["discovery"] = {
        "wipe_mode": wipe if wipe in ("none", "strong") else None,
        "chain_mode": chain if chain in ("yes", "no") else None,
    }
    out["provenance"] = {
        "collector_version": COLLECTOR_VERSION,
        "discovery_mode": mode,
        "source": _first(clean_text(report.get("source")), clean_text(report.get("discovery_method")), "unknown"),
        "producer": producer_of(report),
        "normalized_from": "legacy",
    }
    seed = "|".join([primary_id, out["collected_at"], out["identity"]["node_uuid"]])
    out["report_id"] = str(uuid.uuid5(_NAMESPACE, "urn:hw-discovery:report:" + seed))
    return out


def producer_of(report):
    source = str(report.get("source") or "")
    if source == "hw-discovery-element" or "discovery_method" in report:
        return "ocp-airgap"
    if source == "hw-discovery":
        return "build-the-builder"
    return "unknown"


def process(report, received_at=None):
    """Normalize and validate one report.

    Returns (normalized, errors, kind). normalized is None when the report
    cannot be normalized or fails validation. Never raises.
    """
    kind = validator.classify(report)
    try:
        if kind == validator.UNSUPPORTED:
            return None, [f"schema_version: unsupported version {report.get('schema_version')!r}"], kind
        normalized = normalize(report, received_at=received_at)
        errors = validator.validate(normalized)
    except Exception as exc:  # a malformed report must never break storage
        return None, [f"normalize: {type(exc).__name__}: {exc}"], kind
    if errors:
        return None, errors, kind
    return normalized, [], kind
