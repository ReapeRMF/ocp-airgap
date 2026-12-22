"""Collection packaging tests for reapermf.ocp_discovery.

The repository root is the collection root (galaxy.yml). These tests build the
collection tarball, check that it holds only the collection files, install it
into a temporary collections path, and run the three roles by FQCN
(reapermf.ocp_discovery.hw_collector, .hw_discovery, .preflight). They also
check that hw_discovery finds hw_collector's token.yml in both layouts: the
repository roles/ directory and the installed collection.

The tests live under roles/preflight/tests/ so that "pytest roles/" in CI runs
them. They need ansible-playbook and ansible-galaxy, and skip otherwise. Runs
that write tokens or install packages also need passwordless sudo.
"""
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROLE = Path(__file__).resolve().parents[1]
ROLES_DIR = ROLE.parent
REPO = ROLES_DIR.parent

ANSIBLE = shutil.which("ansible-playbook")
GALAXY = shutil.which("ansible-galaxy")
COLLECTION = "reapermf.ocp_discovery"
VERSION = "1.0.0"
ROLES = ("hw_collector", "hw_discovery", "preflight")

# Never copy git metadata, caches, or built tarballs. ".ansible" is the cache
# ansible-lint writes at the repository root; galaxy.yml build_ignore also
# excludes it, and test_root_ansible_lint_cache_is_excluded_from_tarball checks
# that on purpose.
COPY_IGNORE = shutil.ignore_patterns(".git", ".ansible", "__pycache__", ".pytest_cache", "*.tar.gz")

needs_ansible = pytest.mark.skipif(
    ANSIBLE is None or GALAXY is None, reason="ansible-playbook and ansible-galaxy are required"
)


def _can_sudo():
    sudo = shutil.which("sudo")
    if os.geteuid() == 0:
        return True
    if sudo is None:
        return False
    return subprocess.run([sudo, "-n", "true"], capture_output=True).returncode == 0


needs_sudo = pytest.mark.skipif(not _can_sudo(), reason="needs root or passwordless sudo")

EXAMPLE = {"bastion_ip": "192.0.2.10", "pxe_subnet": "192.0.2.0/24"}

# Top-level entries the collection tarball may contain.
ALLOWED_TOP_LEVEL = {"FILES.json", "MANIFEST.json", "README.md", "galaxy.yml", "meta", "requirements.yml", "roles", "changelogs"}


def output(result):
    return result.stdout + result.stderr


def run(cmd, cwd, env_extra=None, timeout=900):
    env = dict(os.environ, ANSIBLE_STDOUT_CALLBACK="default")
    env.update(env_extra or {})
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def write_play(path, tasks, collections=None):
    lines = ["---", "- name: collection test", "  hosts: localhost", "  connection: local", "  gather_facts: true"]
    if collections:
        lines += ["  collections:"] + [f"    - {c}" for c in collections]
    lines += ["  tasks:", tasks.rstrip("\n")]
    path.write_text("\n".join(lines) + "\n")
    return path


def extra_args(extra):
    args = []
    for key, value in (extra or {}).items():
        args += ["-e", f"{key}={value}"]
    return args


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """Build the collection from a copy of the repository, so the repository
    tree never gets a tarball or build leftovers."""
    if ANSIBLE is None or GALAXY is None:
        pytest.skip("ansible-playbook and ansible-galaxy are required")
    work = tmp_path_factory.mktemp("collection")
    src = work / "src"
    shutil.copytree(REPO, src, ignore=COPY_IGNORE, symlinks=True)
    dist = work / "dist"
    dist.mkdir()
    result = run([GALAXY, "collection", "build", "--output-path", str(dist)], cwd=src)
    assert result.returncode == 0, output(result)
    tarball = dist / f"reapermf-ocp_discovery-{VERSION}.tar.gz"
    assert tarball.is_file(), sorted(p.name for p in dist.iterdir())
    cols = work / "collections"
    install = run([GALAXY, "collection", "install", "--force", str(tarball), "-p", str(cols)], cwd=work)
    assert install.returncode == 0, output(install)
    installed = cols / "ansible_collections" / "reapermf" / "ocp_discovery"
    assert installed.is_dir(), output(install)
    return {"work": work, "tarball": tarball, "cols": cols, "installed": installed}


def configured_collections_paths():
    """Collections paths the installed Ansible searches, from its own config.

    ansible-config honours ANSIBLE_COLLECTIONS_PATH, ansible.cfg, and the
    version's defaults, so dependencies installed in a non-standard location
    are still found. Falls back to ANSIBLE_COLLECTIONS_PATH from the
    environment when ansible-config is missing or its output cannot be read.
    """
    config = shutil.which("ansible-config")
    if config:
        result = subprocess.run([config, "dump", "--format", "json"], capture_output=True, text=True)
        start = result.stdout.find("[")
        try:
            entries = json.loads(result.stdout[start:]) if result.returncode == 0 and start >= 0 else []
        except ValueError:
            entries = []
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and entry.get("name") == "COLLECTIONS_PATHS":
                value = entry.get("value") or []
                if isinstance(value, str):
                    value = value.split(os.pathsep)
                return [os.path.expanduser(str(p)) for p in value if p]
    raw = os.environ.get("ANSIBLE_COLLECTIONS_PATH", "")
    return [os.path.expanduser(p) for p in raw.split(os.pathsep) if p]


def fqcn_env(built):
    # Only the installed collection is on the roles path, so a short role name
    # cannot resolve by accident.
    # Keep the configured collections paths after the temporary one, so the
    # collection dependencies (community.general, ansible.posix) still resolve.
    paths = [str(built["cols"])] + [p for p in configured_collections_paths() if p != str(built["cols"])]
    return {
        "ANSIBLE_COLLECTIONS_PATH": os.pathsep.join(paths),
        "ANSIBLE_ROLES_PATH": str(built["work"] / "no-roles"),
    }


def local_env():
    return {"ANSIBLE_ROLES_PATH": str(ROLES_DIR)}


def test_galaxy_metadata_declares_collection_and_dependencies():
    text = (REPO / "galaxy.yml").read_text()
    assert re.search(r"^namespace: reapermf$", text, re.M)
    assert re.search(r"^name: ocp_discovery$", text, re.M)
    assert re.search(rf"^version: {re.escape(VERSION)}$", text, re.M)
    requirements = (REPO / "requirements.yml").read_text()
    for dep in ("community.general", "ansible.posix"):
        assert dep in text and dep in requirements
    runtime = (REPO / "meta" / "runtime.yml").read_text()
    assert 'requires_ansible: ">=2.16.0"' in runtime


@needs_ansible
def test_tarball_contains_only_collection_files(built):
    with tarfile.open(built["tarball"]) as tar:
        names = [n[2:] if n.startswith("./") else n for n in tar.getnames()]
        member = next(m for m in tar.getmembers() if m.name.lstrip("./") == "MANIFEST.json")
        manifest = json.load(tar.extractfile(member))
    top = {n.split("/")[0] for n in names if n}
    assert top <= ALLOWED_TOP_LEVEL, sorted(top - ALLOWED_TOP_LEVEL)
    for role in ROLES:
        assert f"roles/{role}/tasks/main.yml" in names
        assert f"roles/{role}/meta/argument_specs.yml" in names
    assert "roles/hw_collector/tasks/token.yml" in names
    assert "roles/hw_discovery/tasks/resolve_collector_role.yml" in names
    assert "roles/hw_collector/files/schemas/hardware-report-1.0.schema.json" in names
    assert manifest["collection_info"]["namespace"] == "reapermf"
    assert manifest["collection_info"]["name"] == "ocp_discovery"
    assert manifest["collection_info"]["version"] == VERSION
    stray = [n for n in names if "__pycache__" in n or n.endswith((".pyc", ".tar.gz", ".retry"))]
    assert not stray, stray
    repo_only = [n for n in names if n.split("/")[0] in {"playbooks", "environments", "docs", ".github"}]
    assert not repo_only, repo_only
    # No hidden files or caches (for example the .ansible/ ansible-lint cache).
    hidden = [n for n in names if any(part.startswith(".") for part in n.split("/") if part)]
    assert not hidden, hidden


def _tarball_names(tarball):
    with tarfile.open(tarball) as tar:
        return [n[2:] if n.startswith("./") else n for n in tar.getnames()]


@needs_ansible
def test_root_ansible_lint_cache_is_excluded_from_tarball(tmp_path):
    """A .ansible/ cache at the repository root never ships in the tarball.

    ansible-lint creates .ansible/collections/ansible_collections/<ns>/<name>/
    when run at the collection root. Build a copy that has such a cache, and
    copy it without the test's own ignore list, so this checks galaxy.yml
    build_ignore itself.
    """
    src = tmp_path / "src"
    shutil.copytree(REPO, src, ignore=shutil.ignore_patterns(".git", ".ansible", "__pycache__", "*.tar.gz"),
                    symlinks=True)
    cache = src / ".ansible" / "collections" / "ansible_collections" / "reapermf" / "ocp_discovery" / "roles"
    shutil.copytree(src / "roles", cache)
    (src / ".ansible" / "collections" / "marker.txt").write_text("ansible-lint cache\n")
    dist = tmp_path / "dist"
    dist.mkdir()
    result = run([GALAXY, "collection", "build", "--output-path", str(dist)], cwd=src)
    assert result.returncode == 0, output(result)
    names = _tarball_names(dist / f"reapermf-ocp_discovery-{VERSION}.tar.gz")
    leaked = [n for n in names if ".ansible" in n.split("/") or n.endswith("marker.txt")]
    assert not leaked, leaked[:10]
    for role in ROLES:
        assert f"roles/{role}/tasks/main.yml" in names


@needs_ansible
def test_build_fixture_copy_skips_root_ansible_lint_cache(tmp_path):
    """The build fixture's copy ignores a .ansible/ cache left by ansible-lint."""
    repo = tmp_path / "repo"
    (repo / ".ansible" / "collections").mkdir(parents=True)
    (repo / ".ansible" / "collections" / "marker.txt").write_text("cache\n")
    (repo / "galaxy.yml").write_text("namespace: reapermf\n")
    dst = tmp_path / "copy"
    shutil.copytree(repo, dst, ignore=COPY_IGNORE, symlinks=True)
    assert (dst / "galaxy.yml").is_file()
    assert not (dst / ".ansible").exists()


def test_configured_collections_paths_follow_ansible_config(monkeypatch, tmp_path):
    """Dependency collections are looked up where Ansible is configured to find them."""
    if shutil.which("ansible-config") is None:
        pytest.skip("ansible-config is required")
    custom = tmp_path / "custom-collections"
    monkeypatch.setenv("ANSIBLE_COLLECTIONS_PATH", str(custom))
    assert str(custom) in configured_collections_paths()


@needs_ansible
def test_installed_collection_lists_three_roles(built):
    result = run([GALAXY, "collection", "list", COLLECTION], cwd=built["work"], env_extra=fqcn_env(built))
    # ansible-galaxy collection list has no role listing; check the files instead.
    for role in ROLES:
        assert (built["installed"] / "roles" / role / "tasks" / "main.yml").is_file()
    doc = run([shutil.which("ansible-doc"), "-t", "role", "-l", COLLECTION], cwd=built["work"],
              env_extra=fqcn_env(built))
    assert doc.returncode == 0, output(doc) + output(result)
    for role in ROLES:
        assert f"{COLLECTION}.{role}" in output(doc), output(doc)


def role_task(role, tasks_from=None):
    text = f"    - ansible.builtin.include_role:\n        name: {role}\n"
    if tasks_from:
        text += f"        tasks_from: {tasks_from}\n"
    return text


@needs_ansible
@pytest.mark.parametrize("role", ROLES)
def test_fqcn_syntax_check(built, tmp_path, role):
    play = write_play(tmp_path / "play.yml", role_task(f"{COLLECTION}.{role}"))
    result = run([ANSIBLE, "-i", "localhost,", str(play), "--syntax-check"], cwd=tmp_path, env_extra=fqcn_env(built))
    assert result.returncode == 0, output(result)


@needs_ansible
def test_repo_playbooks_still_syntax_check(tmp_path):
    env = local_env()
    plays = sorted((REPO / "playbooks").glob("*.yml")) + sorted(ROLES_DIR.glob("*/tests/*.yml"))
    assert plays
    for play in plays:
        if play.parent.name in {"group_vars", "host_vars"}:
            continue
        result = run([ANSIBLE, "--syntax-check", str(play)], cwd=REPO, env_extra=env)
        assert result.returncode == 0, f"{play}\n{output(result)}"


@needs_ansible
@pytest.mark.parametrize("mode", ["fqcn", "local"])
def test_preflight_check_mode_by_fqcn_and_short_name(built, tmp_path, mode):
    if mode == "fqcn":
        role, env = f"{COLLECTION}.preflight", fqcn_env(built)
    else:
        role, env = "preflight", local_env()
    play = write_play(tmp_path / "play.yml", role_task(role))
    result = run(
        [ANSIBLE, "-i", "localhost,", str(play), "--check", "--diff", *extra_args({"bastion_ip": "192.0.2.10"})],
        cwd=tmp_path,
        env_extra=env,
    )
    text = output(result)
    assert "could not be found" not in text and "was not found" not in text, text
    recap = [ln for ln in text.splitlines() if re.match(r"^localhost\s+:\s+ok=", ln)]
    assert recap, text
    summary = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", recap[-1])}
    assert summary["changed"] == 0, text


@needs_ansible
@pytest.mark.parametrize("mode", ["fqcn", "local"])
def test_hw_collector_check_mode_by_fqcn_and_short_name(built, tmp_path, mode):
    if mode == "fqcn":
        role, env = f"{COLLECTION}.hw_collector", fqcn_env(built)
    else:
        role, env = "hw_collector", local_env()
    play = write_play(tmp_path / "play.yml", role_task(role))
    result = run(
        [ANSIBLE, "-i", "localhost,", str(play), "--check", "--diff", *extra_args(EXAMPLE)], cwd=tmp_path, env_extra=env
    )
    text = output(result)
    assert "was not found" not in text, text
    assert "Validation of arguments failed" not in text, text
    assert re.search(r"^TASK \[.*hw_collector : ", text, re.M), text


MENU_REACHED = "Ensure the collector token is available to the boot menu"


@needs_ansible
@needs_sudo
@pytest.mark.parametrize("mode", ["fqcn", "local"])
def test_hw_discovery_resolves_collector_token_in_both_layouts(built, tmp_path, mode):
    if mode == "fqcn":
        role, env, prefix = f"{COLLECTION}.hw_discovery", fqcn_env(built), f"{COLLECTION}.hw_collector"
    else:
        role, env, prefix = "hw_discovery", local_env(), "hw_collector"
    play = write_play(tmp_path / "play.yml", role_task(role, "deploy_ipxe_menu.yml"))
    result = run(
        [ANSIBLE, "-i", "localhost,", str(play), "--check", *extra_args(EXAMPLE)], cwd=tmp_path, env_extra=env
    )
    text = output(result)
    assert "Find the hw_collector role that provides the tokens" in text, text
    assert "Require hw_collector next to hw_discovery" in text, text
    assert MENU_REACHED in text, text
    # token.yml ran from the expected copy of hw_collector.
    assert f"TASK [{prefix} : " in text, text
    assert "was not found" not in text, text
    assert "needs hw_collector" not in text, text


@needs_ansible
@needs_sudo
def test_fqcn_hw_discovery_ignores_unrelated_local_hw_collector(built, tmp_path):
    shadow = tmp_path / "shadow-roles" / "hw_collector" / "tasks"
    shadow.mkdir(parents=True)
    (shadow / "token.yml").write_text(
        "---\n- name: SHADOW local hw_collector ran\n  ansible.builtin.debug:\n    msg: shadow\n"
    )
    env = dict(fqcn_env(built), ANSIBLE_ROLES_PATH=str(tmp_path / "shadow-roles"))
    play = write_play(tmp_path / "play.yml", role_task(f"{COLLECTION}.hw_discovery", "deploy_ipxe_menu.yml"))
    result = run([ANSIBLE, "-i", "localhost,", str(play), "--check", *extra_args(EXAMPLE)], cwd=tmp_path, env_extra=env)
    text = output(result)
    assert "SHADOW local hw_collector ran" not in text, text
    assert f"TASK [{COLLECTION}.hw_collector : " in text, text


@needs_ansible
def test_missing_hw_collector_fails_with_clear_message(built, tmp_path):
    # Copy the installed collection and remove hw_collector from the copy.
    cols = tmp_path / "collections"
    shutil.copytree(built["cols"], cols)
    shutil.rmtree(cols / "ansible_collections" / "reapermf" / "ocp_discovery" / "roles" / "hw_collector")
    env = dict(fqcn_env(built), ANSIBLE_COLLECTIONS_PATH=str(cols), ANSIBLE_ROLES_PATH=str(tmp_path / "no-roles"))
    play = write_play(tmp_path / "play.yml", role_task(f"{COLLECTION}.hw_discovery", "deploy_ipxe_menu.yml"))
    result = run([ANSIBLE, "-i", "localhost,", str(play), "--check", *extra_args(EXAMPLE)], cwd=tmp_path, env_extra=env)
    text = output(result)
    assert result.returncode != 0
    assert "hw_discovery needs hw_collector (tasks/token.yml) next to it" in text, text

    roles = tmp_path / "roles"
    shutil.copytree(ROLES_DIR / "hw_discovery", roles / "hw_discovery")
    play = write_play(tmp_path / "local.yml", role_task("hw_discovery", "deploy_ipxe_menu.yml"))
    result = run(
        [ANSIBLE, "-i", "localhost,", str(play), "--check", *extra_args(EXAMPLE)],
        cwd=tmp_path,
        env_extra={"ANSIBLE_ROLES_PATH": str(roles)},
    )
    text = output(result)
    assert result.returncode != 0
    assert "hw_discovery needs hw_collector (tasks/token.yml) next to it" in text, text
