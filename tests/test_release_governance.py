"""Release governance contract: one mainline, one version, one publish SHA."""
from __future__ import annotations

import fnmatch
import pathlib
import re
import shlex

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
BUILD = ROOT / ".github" / "workflows" / "build.yml"
CONTAINER = ROOT / ".github" / "workflows" / "container.yml"
COMPOSE = ROOT / "compose.yaml"
AGENTS = ROOT / "AGENTS.md"
PREFLIGHT = ROOT / "tools" / "release_preflight.py"


def _read(path):
    return path.read_text(encoding="utf-8")


def _push_tags(text: str) -> list[str]:
    match = re.search(
        r"^  push:\s*$\n    tags:\s*$\n((?:      - .*\n)+)", text, re.M)
    assert match, "工作流缺少 push.tags 触发"
    return [
        line.split("-", 1)[1].strip().strip("\"'")
        for line in match.group(1).splitlines()
    ]


def test_ci_no_longer_listens_on_retired_branch():
    text = _read(CI)
    assert "v2.5-dev" not in text, "ci.yml 不得继续监听已废弃的 v2.5-dev"
    assert re.search(r"push:\s*\n\s*branches:\s*\n\s*-\s*main", text), (
        "ci.yml push 触发必须只保留 main")
    assert re.search(r"pull_request:\s*\n\s*branches:\s*\n\s*-\s*main", text), (
        "ci.yml PR 触发必须只保留 main")


def test_workflow_yaml_is_parseable():
    """语法错误的 workflow 不会产生检查结果，必须在 CI 里直接失败。"""
    yaml = pytest.importorskip("yaml")
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert workflows, "未找到 workflow 文件"
    for path in workflows:
        with path.open(encoding="utf-8") as handle:
            doc = yaml.safe_load(handle)
        assert isinstance(doc, dict), f"{path.name} 不是有效的 YAML 映射"
        # YAML 1.1 会把裸 on: 解析成布尔 True，两种键都接受。
        triggers = doc.get("on", doc.get(True))
        assert isinstance(triggers, dict), f"{path.name} 缺少 on 触发定义"
        assert isinstance(doc.get("jobs"), dict), f"{path.name} 缺少 jobs"


def test_packaging_pull_request_is_validation_only():
    from tools.release_preflight import plan_build
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load(_read(BUILD))
    assert not plan_build("pull_request", sha="a" * 40).publish
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["release"]
    publish = "needs.preflight.outputs.publish == 'true'"
    manual_opt_in = "github.event_name == 'workflow_dispatch' && inputs.publish_dev == true"
    assert job["if"] == "${{ " + publish + " || (" + manual_opt_in + ") }}"

    triggers = workflow.get("on", workflow.get(True))
    opt_in = triggers["workflow_dispatch"]["inputs"]["publish_dev"]
    assert opt_in["type"] == "boolean" and opt_in["default"] is False
    dev_release = next(step for step in job["steps"] if "Create pre-release" in step.get("name", ""))
    assert dev_release["if"] == (
        "${{ " + manual_opt_in + " && needs.preflight.outputs.publish != 'true' }}"
    )


def test_windows_release_build_installs_qr_renderer():
    yaml = pytest.importorskip("yaml")
    steps = yaml.safe_load(_read(BUILD))["jobs"]["build"]["steps"]
    install = next(step for step in steps if step.get("name") == "Install deps (Windows GUI)")
    assert "requirements-desktop-windows-lock.txt" in shlex.split(install["run"])
    lock = ROOT / "requirements-desktop-windows-lock.txt"
    assert re.search(r"^segno==1[.]\d+[^ \n]* ", _read(lock), re.M), (
        "Windows GUI 发布构建必须安装扫码登录所需的 segno")


def test_container_release_tag_pattern_covers_every_major():
    tags = _push_tags(_read(CONTAINER))
    assert tags == ["v*"], f"container 正式 Tag 触发应为 v*，实际 {tags}"
    for candidate in ("v2.5.2", "v3.0.0"):
        assert any(fnmatch.fnmatchcase(candidate, p) for p in tags), (
            f"container 必须能由 {candidate} 触发")
    assert not any(fnmatch.fnmatchcase("main", p) for p in tags)
    assert _push_tags(_read(BUILD)) == tags, (
        "桌面端与 Docker 的 Tag 触发范围必须一致")


def _container_workflow():
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(_read(CONTAINER))


def test_container_builds_once_and_hands_off_only_after_both_platforms_pass():
    workflow = _container_workflow()
    jobs = workflow["jobs"]
    assert jobs["validate"]["needs"] == "preflight"
    for name in ("publish", "rehearse"):
        assert jobs[name]["needs"] == ["preflight", "validate"]
        download = next(step for step in jobs[name]["steps"]
                        if step.get("uses", "").startswith("actions/download-artifact@"))
        assert download["with"]["artifact-ids"] == "${{ needs.validate.outputs.artifact_id }}"
        assert "run-id" not in download["with"]
        assert download["with"]["merge-multiple"] is True  # ID selection otherwise adds a directory.
    builds = [(job, step) for job, data in jobs.items() for step in data["steps"]
              if step.get("uses", "").startswith("docker/build-push-action@")]
    assert len(builds) == 1 and builds[0][0] == "validate"
    inputs = builds[0][1]["with"]
    assert inputs["platforms"] == "linux/amd64,linux/arm64"
    assert inputs["outputs"].startswith("type=oci,")
    assert "push" not in inputs and "load" not in inputs
    assert "TGDL_BUILD=${{ needs.preflight.outputs.short_sha }}" in inputs["build-args"]
    steps = jobs["validate"]["steps"]
    smoke = next(i for i, step in enumerate(steps)
                 if "tools/check_container_promotion.sh" in step.get("run", ""))
    upload = next(i for i, step in enumerate(steps)
                  if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert smoke < upload
    assert "for arch in amd64 arm64" in _read(ROOT / "tools/check_container_promotion.sh")


def test_container_registry_write_is_isolated_and_explicit():
    from tools.release_preflight import plan_container
    workflow = _container_workflow()
    triggers = workflow.get("on", workflow.get(True))
    assert "pull_request_target" not in triggers
    assert triggers["workflow_dispatch"]["inputs"]["publish"]["default"] is False
    assert not plan_container("pull_request", publish=True, release_tag="v3.0.0").publish
    assert not plan_container("workflow_dispatch", release_tag="v3.0.0").publish
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert jobs["rehearse"]["if"] == "needs.preflight.outputs.publish == 'false'"
    live = jobs["publish"]
    for requirement in ("needs.preflight.outputs.publish == 'true'", "refs/tags/v",
                        "github.ref == format('refs/heads/{0}', needs.preflight.outputs.branch)", "inputs.publish == true"):
        assert requirement in live["if"]
    assert live["permissions"] == {"contents": "read", "packages": "write"}
    for job, data in jobs.items():
        if job != "publish":
            assert data.get("permissions", workflow["permissions"]) == {"contents": "read"}
            assert not any("login-action" in step.get("uses", "") for step in data["steps"])
    assert live["steps"][-1]["env"]["VERSION"] == "${{ needs.preflight.outputs.tag }}"
    assert "needs.validate.outputs.receipt_hash" in live["steps"][-1]["env"]["RECEIPT"]
    assert 'git ls-remote --exit-code origin' in _read(ROOT / "tools/promote_container.sh")


def test_build_locks_source_commit_from_preflight():
    text = _read(BUILD)
    assert re.search(r"preflight:\s*\n\s*runs-on:", text), "build.yml 缺少 preflight job"
    assert "--workflow build" in text and "--rebuild-existing" in text, (
        "build.yml 必须用 preflight 规则校验手动重建参数")
    assert "ref: ${{ needs.preflight.outputs.source_ref }}" in text, (
        "构建 checkout 必须使用 preflight 解析出的提交")
    assert 'test "$sha" = "${{ needs.preflight.outputs.source_sha }}"' in text, (
        "构建前必须断言 HEAD 与 preflight 锁定提交一致")
    assert "TGDL_BUILD: ${{ needs.preflight.outputs.source_sha }}" in text, (
        "构建号必须来自 preflight 的源码 SHA")


def test_build_refuses_to_overwrite_assets_from_another_commit():
    text = _read(BUILD)
    assert "Assert tag still points at the built commit" in text, (
        "上传前必须再次核对远端 Tag 指向")
    assert re.search(r'git ls-remote origin "refs/tags/\$\{TAG\}\^\{\}"', text), (
        "必须解析 annotated tag 指向的提交")
    assert "拒绝覆盖正式资产" in text
    assert text.count("if: needs.preflight.outputs.publish == 'true'") >= 3, (
        "写 Release、打标签与上传都必须由 publish 输出放行")


def test_release_job_checkout_is_pinned_to_built_source():
    text = _read(BUILD)
    release = text.split("\n  release:\n", 1)[1]
    assert "uses: actions/checkout@v4" in release, "release job 必须 checkout 仓库"
    pinned = "ref: ${{ needs.preflight.outputs.source_sha }}"
    assert pinned in release, (
        "release job 的 checkout 必须锁定到六平台构建的同一提交，"
        "否则 Release Notes 与发布脚本可能来自另一个提交")
    assert release.index(pinned) < release.index("Download release binary artifacts"), (
        "checkout 必须发生在读取 release-notes 与处理资产之前")


def test_release_download_selects_only_the_six_platform_artifacts():
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load(_read(BUILD))
    jobs = workflow["jobs"]
    steps = jobs["release"]["steps"]
    download = next(step for step in steps if step.get("uses") == "actions/download-artifact@v4")
    pattern = download["with"]["pattern"]
    assert pattern == "{windows-x64,windows-arm64,linux-x64,linux-arm64,macos-x64,macos-arm64}"
    declared = {item["target"] for item in jobs["build"]["strategy"]["matrix"]["include"]}
    assert set(pattern[1:-1].split(",")) == declared
    assert download["with"]["path"] == "artifacts"
    audit = next(step for step in jobs["preflight"]["steps"]
                 if step.get("name") == "Keep release dependency scan evidence")
    assert audit["with"]["name"].startswith("release-dependency-security-")
    assert audit["with"]["if-no-files-found"] == "error"
    assert audit["with"]["path"].endswith("/dependency-security.json")
    assert "release-dependency-security-" not in pattern
    release_step = next(step for step in steps if step.get("name") == "Create or update release (tag)")
    assert "diff -u" in release_step["run"]
    assert "gh release view" in release_step["run"] and "gh release create" in release_step["run"]


def test_release_upload_verifies_asset_digests():
    text = _read(BUILD)
    assert "Verify uploaded asset digests" in text, (
        "重建后必须核对远端资产 digest，避免中断留下新旧混合的 Release")
    assert "sha256sum" in text and "|.digest" in text


def test_macos_command_assets_have_labels():
    text = _read(BUILD)
    assert 'set_label "TGVideoDownloader_mac_x64.command"' in text, (
        "macOS Intel 的 .command 资产缺少中文标签")
    assert 'set_label "TGVideoDownloader_mac_arm64.command"' in text, (
        "macOS Apple Silicon 的 .command 资产缺少中文标签")


def test_build_release_runs_are_serialized_per_tag():
    text = _read(BUILD)
    block = re.search(r"^concurrency:\n((?:  .*\n)+)", text, re.M)
    assert block, "build.yml 缺少 concurrency 配置"
    body = block.group(1)
    assert "group: release-${{ inputs.release_tag || github.ref_name }}" in body, (
        "同一 Tag 的发布必须进入同一个并发组")
    assert "cancel-in-progress: false" in body, (
        "不得取消正在进行的正式发布，只能排队")


def test_container_release_runs_are_serialized_per_tag():
    text = _read(CONTAINER)
    assert (
        "group: container-${{ github.event_name == 'pull_request' && "
        "format('pr-{0}', github.ref) || "
        "format('release-{0}', inputs.tag || github.ref_name) }}"
    ) in text, "container 缺少按 Tag 串行的并发组"
    assert _container_workflow()["jobs"]["publish"]["concurrency"] == {
        "group": "container-live-publish", "cancel-in-progress": False
    }
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in text, (
        "只有 PR 验证可以取消旧运行，正式发布不得被取消")


def test_build_dispatch_dev_release_uses_resolved_sha():
    text = _read(BUILD)
    assert 'TAG="dev-${SRC:0:7}"' in text, (
        "开发预发布必须用 preflight 解析出的 SHA，而不是分支 HEAD")
    assert 'TAG="dev-${GITHUB_SHA::7}"' not in text


def test_release_job_repairs_prerelease_state_on_existing_release():
    text = _read(BUILD)
    assert "gh release view" in text and "gh release edit" in text, (
        "Release 已存在时必须显式 edit 修正 prerelease/latest，而不是只 upload")
    assert "--prerelease=false" in text, "正式 tag 必须清除历史 prerelease 状态"


def test_preflight_rules_live_in_tested_module():
    assert PREFLIGHT.is_file(), "tools/release_preflight.py 必须存在"
    assert (ROOT / "tests" / "test_release_preflight.py").is_file(), (
        "preflight 规则必须有对应单元测试")


def test_container_preflight_maps_release_tag_output():
    """container 的 preflight 必须映射脚本输出的 release_tag。

    历史上写成 steps.resolve.outputs.tag，脚本从未输出该键，导致
    正式 Tag 的 GHCR 发布在「Record publish target」处拿到空 tag 失败。
    """
    text = _read(CONTAINER)
    assert "tag: ${{ steps.resolve.outputs.release_tag }}" in text, (
        "container preflight 输出 tag 必须来自 release_preflight.py 的 release_tag")
    assert "steps.resolve.outputs.tag }}" not in text


def test_compose_default_image_matches_current_stable():
    text = _read(COMPOSE)
    stable = re.search(r"^## \[([0-9]+\.[0-9]+\.[0-9]+)\]", _read(ROOT / "CHANGELOG.md"), re.M)
    assert stable and f"ghcr.io/xmiqz/tg-video-downloader:v{stable.group(1)}" in text, (
        "compose 默认镜像必须指向更新日志的当前稳定版")
    assert ":latest" not in text


def test_agents_file_has_release_guardrails():
    assert AGENTS.is_file(), "仓库根目录必须有 AGENTS.md"
    text = _read(AGENTS)
    for needle in ("main", "Tag", "SHA", "测试", "数据卷"):
        assert needle in text, f"AGENTS.md 缺少「{needle}」相关约束"

@pytest.mark.parametrize(("workflow_path", "changed_files"), (
    (CONTAINER, ["host.py", "wallpaper.py", "telegram_login.py", "LICENSE"]),
    (BUILD, ["gui.py", "host.py", "host_pywebview.py", "wv2_native.py",
             "telegram_login.py", "folderpicker.cs", "lib/windows/loader.dll",
             "requirements-server.txt"]),
))
def test_packaging_pr_validation_covers_direct_inputs(workflow_path, changed_files):
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load(_read(workflow_path))
    triggers = workflow.get("on", workflow.get(True))
    globs = triggers["pull_request"]["paths"]
    for name in changed_files:
        assert any(fnmatch.fnmatchcase(name, glob) for glob in globs), name

def test_tag_release_requires_versioned_notes_and_exact_asset_list():
    text = _read(BUILD)
    assert 'notes_file="release-notes/${TAG}.md"' in text
    assert 'test -s "$notes_file"' in text
    assert '--notes-file "$notes_file"' in text
    assert '"${FILES[@]##*/}" | LC_ALL=C sort' in text
    assert (ROOT / "release-notes" / "v3.0.0.md").is_file()
