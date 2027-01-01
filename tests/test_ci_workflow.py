"""CI의 보안 검사 — 읽기 전용 토큰, 고정된 액션과 컨테이너, 비밀 스캔 규칙, 취약점 예외."""

from __future__ import annotations

import re
import secrets
import tomllib
from datetime import date
from pathlib import Path

import pytest
import yaml
from cryptography.fernet import Fernet

GITHUB = Path(__file__).resolve().parents[1] / ".github"
TEXT = (GITHUB / "workflows" / "ci.yml").read_text(encoding="utf-8")
CI = yaml.safe_load(TEXT)


def test_ci_token_is_read_only():
    assert CI["permissions"] == {"contents": "read"}
    assert not any("permissions" in job for job in CI["jobs"].values())
    checkouts = [
        step["with"]["persist-credentials"]
        for job in CI["jobs"].values()
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkouts == [False] * len(CI["jobs"])


def test_actions_and_scanners_are_pinned():
    uses = re.findall(r"uses: (.*)", TEXT)
    assert uses
    for line in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", line), line
    images = re.findall(r"ghcr\.io/\S+", TEXT)
    assert len(images) == 2
    for image in images:
        assert re.search(r":v\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$", image), image
    (s3,) = re.findall(r"S3_IMAGE: (.*)", TEXT)
    assert re.fullmatch(r"motoserver/moto:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", s3)


def test_backup_is_restored_on_the_same_postgres_as_production():
    job = CI["jobs"]["migrations"]
    assert "bash ops/backup/ci_test.sh" in [step.get("run") for step in job["steps"]]
    dockerfile = GITHUB.parent / "ops" / "backup" / "Dockerfile"
    (base,) = re.findall(r"^FROM (.+)$", dockerfile.read_text(encoding="utf-8"), re.M)
    assert base.split("@")[0] == job["services"]["postgres"]["image"] == "postgres:18"


@pytest.mark.parametrize("path", ["Dockerfile", "ops/backup/Dockerfile"])
def test_base_images_are_pinned(path):
    text = (GITHUB.parent / path).read_text(encoding="utf-8")
    bases = re.findall(r"^FROM (.+)$", text, re.M)
    bases += re.findall(r"^COPY --from=(\S+)", text, re.M)
    assert bases
    for base in bases:
        assert re.fullmatch(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", base), base


def test_uv_image_names_its_version():
    # 버전이 없는 태그는 어느 날부터 올라오지 않아도 알 수 없다
    text = (GITHUB.parent / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(
        r"^FROM ghcr\.io/astral-sh/uv:\d+\.\d+\.\d+-python3\.12-", text, re.M
    )


def test_secrets_run_on_every_event_and_deps_only_on_pull_requests():
    assert "if" not in CI["jobs"]["secrets"]
    assert CI["jobs"]["secrets"]["steps"][0]["with"]["fetch-depth"] == 0
    assert CI["jobs"]["deps"]["if"] == "github.event_name == 'pull_request'"


@pytest.mark.parametrize("name", ["secrets", "deps"])
def test_security_scans_cannot_fail_quietly(name):
    job = CI["jobs"][name]
    assert not any("continue-on-error" in part for part in (job, *job["steps"]))


def test_secret_scan_does_not_take_exceptions_from_the_scanned_files():
    (history,) = [
        step["run"]
        for step in CI["jobs"]["secrets"]["steps"]
        if "git /repo" in step.get("run", "")
    ]
    assert "--ignore-gitleaks-allow" in history


def secret_rules() -> dict[str, str]:
    config = tomllib.loads((GITHUB / "gitleaks.toml").read_text(encoding="utf-8"))
    assert config["extend"]["useDefault"] is True
    return {rule["id"]: rule["regex"] for rule in config["rules"]}


@pytest.mark.parametrize(
    ("rule", "secret"),
    [
        ("nexon-api-key", f"live_{secrets.token_hex(48)}"),
        ("nexon-api-key", f"test_{secrets.token_hex(48)}"),
        ("fernet-key", Fernet.generate_key().decode()),
    ],
    ids=["live", "test", "fernet"],
)
@pytest.mark.parametrize("line", ["KEY={}", 'key = "{}"', "{}"])
def test_secret_rules_catch_our_keys(rule, secret, line):
    found = re.search(secret_rules()[rule], line.format(secret))
    assert found and found[1] == secret


@pytest.mark.parametrize("lock", ["uv.lock", "site/package-lock.json"])
def test_secret_rules_ignore_package_hashes(lock):
    text = (GITHUB.parent / lock).read_text(encoding="utf-8")
    for rule in secret_rules().values():
        assert not re.search(rule, text)


def test_vulnerability_exceptions_have_a_reason_and_an_end():
    config = tomllib.loads((GITHUB / "osv-scanner.toml").read_text(encoding="utf-8"))
    assert set(config) == {"IgnoredVulns"}  # 패키지를 통째로 빼지 않는다
    for item in config["IgnoredVulns"]:
        assert set(item) == {"id", "effectiveUntil", "reason"}
        assert item["reason"].strip()
        assert isinstance(item["effectiveUntil"], date)


def test_dependabot_covers_every_lock_file_and_image():
    config = yaml.safe_load((GITHUB / "dependabot.yml").read_text(encoding="utf-8"))
    covered = {(u["package-ecosystem"], u["directory"]) for u in config["updates"]}
    assert covered == {
        ("uv", "/"),
        ("npm", "/site"),
        ("github-actions", "/"),
        ("docker", "/"),
        ("docker", "/ops/backup"),
    }
    assert all(u["schedule"]["interval"] == "weekly" for u in config["updates"])


def test_local_containers_listen_on_this_computer_only():
    text = (GITHUB.parent / "docker-compose.yml").read_text(encoding="utf-8")
    services = yaml.safe_load(text)["services"].values()
    ports = [port for service in services for port in service["ports"]]
    assert ports and all(port.startswith("127.0.0.1:") for port in ports), ports


def test_image_check_runs_without_secrets():
    runs = [step.get("run", "") for step in CI["jobs"]["migrations"]["steps"]]
    assert "docker build -t maple-mate ." in runs
    assert not re.search(r"\$\{\{[^}]*(secrets|github\.token)", TEXT)


def test_database_tests_run_in_ci():
    # 기본 실행에서 빠지므로, 이 줄이 없어지면 아무도 돌리지 않는다
    runs = [step.get("run", "") for step in CI["jobs"]["migrations"]["steps"]]
    assert 'TEST_DATABASE_URL="$DATABASE_URL" uv run pytest -m db' in runs


def test_container_does_not_run_as_root():
    dockerfile = (GITHUB.parent / "Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r"^USER (.+)$", dockerfile, re.M)[-1:] == ["mate"]
