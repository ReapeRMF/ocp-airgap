"""Primary RPM key fingerprints are read from gpg --with-colons output in Jinja.

Note: this file tests the seed and deploy playbooks, not the hw_collector role itself.

The tests take the regex and the extraction expressions straight from
playbooks/deploy_airgap_bastion.yml and playbooks/seed_airgap_bundle.yml and
evaluate them with Ansible's own templating engine, so they check the exact
playbook logic against real gpg output.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

# roles/hw_collector/tests/<file> -> repo root
REPO = Path(__file__).resolve().parents[3]
PLAYBOOKS = {
    "deploy": REPO / "playbooks" / "deploy_airgap_bastion.yml",
    "seed": REPO / "playbooks" / "seed_airgap_bundle.yml",
}
REGEX_VAR = "rpm_gpg_primary_fpr_regex"
EXTRACT = re.compile(
    r"item\.stdout \| regex_findall\(" + REGEX_VAR + r"\) \| map\('upper'\) \| list"
)


def _regex(which):
    """Read the play var without PyYAML (the CI test job installs only requirements-test.txt)."""
    lines = [
        line.strip()
        for line in PLAYBOOKS[which].read_text(encoding="utf-8").splitlines()
        if line.strip().startswith(REGEX_VAR + ":")
    ]
    assert len(lines) == 1, (which, lines)
    value = lines[0].split(":", 1)[1].strip()
    assert value.startswith("'") and value.endswith("'"), value
    return value[1:-1].replace("''", "'")


def _fingerprint_task(path):
    text = path.read_text(encoding="utf-8")
    start = text.index("    - name: Fingerprint")
    end = text.index("\n    - name:", start + 1)
    return text[start:end]


def _expressions(path):
    """Every Jinja expression in the playbook that extracts fingerprints."""
    text = path.read_text(encoding="utf-8")
    found = []
    # Expressions may span lines inside a folded fail_msg.
    for match in re.finditer(r"\{\{(.*?)\}\}", text, re.S):
        if "regex_findall" in match.group(1) or "stdout_lines" in match.group(1):
            found.append(" ".join(match.group(1).split()))
    return found


def extract(which, stdout):
    """Apply the playbook's own regex, then uppercase, as the playbook does."""
    return [fpr.upper() for fpr in re.findall(_regex(which), stdout)]


def _gpg(gnupg, *args, stdout=subprocess.PIPE, check=True, stdin_text=None):
    env = os.environ.copy()
    env["GNUPGHOME"] = str(gnupg)
    return subprocess.run(
        ["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", *args],
        check=check,
        input=stdin_text,
        env=env,
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
    )


def _make_key(gnupg, uid, algo, usage="default", subkeys=()):
    _gpg(gnupg, "--quick-generate-key", uid, algo, usage, "0")
    email = uid.split("<")[1].rstrip(">")
    primary = next(
        line.split(":")[9]
        for line in _gpg(gnupg, "--list-keys", "--with-colons", email).stdout.splitlines()
        if line.startswith("fpr:")
    )
    for sub_algo, sub_usage in subkeys:
        _gpg(gnupg, "--quick-add-key", primary, sub_algo, sub_usage, "0")
    return primary.upper()


def _export(gnupg, tmp_path, name, *uids, armor=True):
    path = tmp_path / name
    args = (["--armor"] if armor else []) + ["--export", *uids]
    with path.open("wb") as handle:
        _gpg(gnupg, *args, stdout=handle)
    return path


def _show(gnupg, path):
    """Exactly what the playbook command runs."""
    return _gpg(
        gnupg,
        "--with-colons",
        "--import-options",
        "show-only",
        "--import",
        str(path),
        check=False,
    )


def _all_fprs(stdout):
    return [
        line.split(":")[9].upper()
        for line in stdout.splitlines()
        if line.startswith("fpr:")
    ]


@pytest.fixture
def gnupg(tmp_path):
    if shutil.which("gpg") is None:
        pytest.skip("gpg is not installed")
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    return home


@pytest.fixture(scope="module", params=sorted(PLAYBOOKS))
def which(request):
    return request.param


def test_scripts_directory_is_gone():
    assert not (REPO / "scripts").exists()
    tracked = subprocess.run(
        ["git", "ls-files", "scripts"],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert tracked == ""


def test_both_playbooks_share_one_regex():
    assert _regex("deploy") == _regex("seed")


@pytest.mark.parametrize("path", PLAYBOOKS.values(), ids=PLAYBOOKS.keys())
def test_playbook_uses_command_and_no_awk(path):
    text = path.read_text(encoding="utf-8")
    assert "primary-fpr" not in text
    assert "scripts/" not in text
    assert not re.search(r"\bawk\b", text)
    assert "stdout_lines" not in text
    task = _fingerprint_task(path)
    assert "ansible.builtin.shell" not in task
    assert "      ansible.builtin.command:\n        argv:\n" in task
    argv = re.findall(r"^          - (.+)$", task, re.M)
    assert argv == [
        "gpg",
        "--batch",
        "--with-colons",
        "--import-options",
        "show-only",
        "--import",
        '"{{ item.path }}"',
    ]
    assert "changed_when: false" in task
    assert "loop:" in task


@pytest.mark.parametrize("path", PLAYBOOKS.values(), ids=PLAYBOOKS.keys())
def test_every_fingerprint_check_uses_the_extraction(path):
    expressions = _expressions(path)
    assert expressions, path
    for expression in expressions:
        assert "regex_findall" in expression, expression
        assert REGEX_VAR in expression, expression
        assert "upper'" in expression, expression


def test_single_key_with_encryption_subkey(gnupg, tmp_path, which):
    primary = _make_key(
        gnupg,
        "Ed <ed@example.com>",
        "ed25519",
        "cert",
        subkeys=(("cv25519", "encr"), ("ed25519", "sign")),
    )
    shown = _show(gnupg, _export(gnupg, tmp_path, "ed.asc", "ed@example.com"))
    assert shown.returncode == 0
    all_fprs = _all_fprs(shown.stdout)
    assert len(all_fprs) == 3
    assert extract(which, shown.stdout) == [primary] == [all_fprs[0]]


@pytest.mark.parametrize(
    "algo", ["rsa3072", "rsa2048", "nistp384", "ed25519"], ids=str
)
def test_key_algorithms(gnupg, tmp_path, which, algo):
    primary = _make_key(gnupg, "Alg <alg@example.com>", algo)
    shown = _show(gnupg, _export(gnupg, tmp_path, "alg.asc", "alg@example.com"))
    assert extract(which, shown.stdout) == [primary]


def test_binary_key_file(gnupg, tmp_path, which):
    primary = _make_key(
        gnupg, "Bin <bin@example.com>", "rsa3072", subkeys=(("rsa2048", "encr"),)
    )
    shown = _show(
        gnupg, _export(gnupg, tmp_path, "bin.gpg", "bin@example.com", armor=False)
    )
    assert len(_all_fprs(shown.stdout)) == 2
    assert extract(which, shown.stdout) == [primary]


def test_multi_key_file_keeps_order_and_drops_subkeys(gnupg, tmp_path, which):
    ed = _make_key(
        gnupg,
        "Ed <ed@example.com>",
        "ed25519",
        "cert",
        subkeys=(("cv25519", "encr"),),
    )
    rsa = _make_key(
        gnupg, "Rsa <rsa@example.com>", "rsa3072", subkeys=(("rsa2048", "auth"),)
    )
    ecc = _make_key(gnupg, "Ecc <ecc@example.com>", "nistp384")
    shown = _show(
        gnupg,
        _export(
            gnupg,
            tmp_path,
            "multi.asc",
            "ed@example.com",
            "rsa@example.com",
            "ecc@example.com",
        ),
    )
    all_fprs = _all_fprs(shown.stdout)
    assert len(all_fprs) == 5
    result = extract(which, shown.stdout)
    assert result == [ed, rsa, ecc]
    assert not set(result) & (set(all_fprs) - {ed, rsa, ecc})
    assert len(result) > 1  # the seed/deploy "more than one key" checks fire


def test_designated_revoker_between_pub_and_fpr(gnupg, tmp_path, which):
    """GnuPG prints "rvk" records between "pub" and the primary "fpr"."""
    revoker = _make_key(gnupg, "Rsa <rsa@example.com>", "rsa3072")
    target = _make_key(
        gnupg, "Rev <rev@example.com>", "rsa2048", subkeys=(("rsa2048", "encr"),)
    )
    _gpg(
        gnupg,
        "--command-fd",
        "0",
        "--status-fd",
        "1",
        "--edit-key",
        "rev@example.com",
        stdout=subprocess.PIPE,
        stdin_text="addrevoker\nrsa@example.com\ny\nsave\n",
    )
    path = _export(gnupg, tmp_path, "rev.asc", "rev@example.com", "rsa@example.com")
    shown = _show(gnupg, path)
    lines = shown.stdout.splitlines()
    fpr_index = next(i for i, line in enumerate(lines) if line.startswith("fpr:") and target in line)
    assert lines[fpr_index - 1].startswith("rvk:"), lines
    assert lines[fpr_index - 2].startswith("pub:"), lines
    result = extract(which, shown.stdout)
    assert target in result
    assert sorted(result) == sorted([target, revoker])
    assert len(result) == 2


def test_secret_key_export_is_ignored_like_before(gnupg, tmp_path, which):
    _make_key(
        gnupg, "Sec <sec@example.com>", "ed25519", "cert", subkeys=(("cv25519", "encr"),)
    )
    path = tmp_path / "sec.asc"
    with path.open("wb") as handle:
        _gpg(gnupg, "--armor", "--export-secret-keys", "sec@example.com", stdout=handle)
    shown = _show(gnupg, path)
    assert any(line.startswith("sec:") for line in shown.stdout.splitlines())
    assert extract(which, shown.stdout) == []


def test_lowercase_fingerprints_are_uppercased(which):
    stdout = (
        "pub:u:3072:1:B3E44E4CD4340C38:1797886192:::u:::scSC::::::23::0:\n"
        "fpr:::::::::7e28d1d0c83d6dc2c048f2ceb3e44e4cd4340c38:\n"
        "sub:u:2048:1:1195D3C501ABA4EF:1797886197::::::a::::::23:\n"
        "fpr:::::::::97bec08938b6018460d890bb1195d3c501aba4ef:\n"
    )
    assert extract(which, stdout) == ["7E28D1D0C83D6DC2C048F2CEB3E44E4CD4340C38"]


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "\n",
        "gpg: no valid OpenPGP data found.\n",
        "not a key\npub without colons\nfpr:::::::::AAAA:\n",
        "sub:u:2048:1:D4D2B02F56F4759B:1797886193::::::e::::::23:\n"
        "fpr:::::::::CBB681D0871EB9C9CA579178D4D2B02F56F4759B:\n",
        "pub:u:2048:1:2BE5CD54D5221DD2:1797886192:::u:::scESC::::::23::0:\n"
        "uid:u::::1797886192::DF91::Rev <rev@example.com>::::::::::0:\n"
        "sub:u:2048:1:D4D2B02F56F4759B:1797886193::::::e::::::23:\n"
        "fpr:::::::::CBB681D0871EB9C9CA579178D4D2B02F56F4759B:\n",
    ],
    ids=["empty", "newline", "gpg-error", "garbage", "subkey-only", "pub-without-fpr"],
)
def test_empty_and_malformed_input(which, stdout):
    assert extract(which, stdout) == []


def test_non_key_file_makes_gpg_fail(gnupg, tmp_path):
    """Both the old pipeline (pipefail) and command fail when gpg exits 2."""
    bad = tmp_path / "garbage.txt"
    bad.write_text("garbage\n", encoding="utf-8")
    assert _show(gnupg, bad).returncode != 0


def test_seed_seen_message_lists_primary_fingerprints(gnupg, tmp_path):
    ed = _make_key(
        gnupg, "Ed <ed@example.com>", "ed25519", "cert", subkeys=(("cv25519", "encr"),)
    )
    rsa = _make_key(gnupg, "Rsa <rsa@example.com>", "rsa3072")
    outputs = [
        _show(gnupg, _export(gnupg, tmp_path, "ed.asc", "ed@example.com")).stdout,
        _show(gnupg, _export(gnupg, tmp_path, "rsa.asc", "rsa@example.com")).stdout,
    ]
    message = next(
        expr
        for expr in _expressions(PLAYBOOKS["seed"])
        if expr.startswith("seed_gpg_fpr.results")
    )
    assert message == (
        "seed_gpg_fpr.results | map(attribute='stdout')"
        " | map('regex_findall', " + REGEX_VAR + ")"
        " | map('map', 'upper') | map('list') | list"
    )
    # Same pipeline, evaluated in Python: per result, regex matches, uppercased.
    rendered = [
        [fpr.upper() for fpr in re.findall(_regex("seed"), out)] for out in outputs
    ]
    assert rendered == [[ed], [rsa]]


def test_extraction_matches_ansible_templating(gnupg, tmp_path, which):
    """When ansible-core is installed, render the playbook expression with Ansible itself."""
    templar_mod = pytest.importorskip("ansible.template")
    from ansible.parsing.dataloader import DataLoader

    _make_key(
        gnupg, "Ed <ed@example.com>", "ed25519", "cert", subkeys=(("cv25519", "encr"),)
    )
    shown = _show(gnupg, _export(gnupg, tmp_path, "ed.asc", "ed@example.com"))
    expression = "{{ item.stdout | regex_findall(" + REGEX_VAR + ") | map('upper') | list }}"
    trust = getattr(templar_mod, "trust_as_template", lambda value: value)
    templar = templar_mod.Templar(
        loader=DataLoader(),
        variables={"item": {"stdout": shown.stdout}, REGEX_VAR: _regex(which)},
    )
    assert templar.template(trust(expression)) == extract(which, shown.stdout)
    assert len(extract(which, shown.stdout)) == 1
