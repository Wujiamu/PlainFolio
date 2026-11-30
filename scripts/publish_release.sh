#!/usr/bin/env bash
# 发布 GitHub Release：安装包（.exe / .dmg）+ 示例案卷 ZIP + 演示视频 + SHA256SUMS。
#
# 安装包与示例案卷由 .github/workflows/release-installers.yml 构建并上传；
# 演示视频是 Remotion 渲染产物（demo-video/ 已在 .gitignore 中排除），
# 因此由本脚本在 Release 建好之后单独补传。
#
# 用法：
#   scripts/publish_release.sh --dry-run          # 只打印计划，不做任何写操作
#   scripts/publish_release.sh                    # 真实发布
#   scripts/publish_release.sh --video path.mp4   # 指定视频（默认取 demo-video/out/）
#   scripts/publish_release.sh --video none       # 本次不带视频
#   scripts/publish_release.sh --video-only       # 跳过 CI（标签推送已触发构建），只补传视频与指纹
#
# 前置：gh 已登录且具备 repo 权限；视频与安装包均由本机或 CI 产出。

set -euo pipefail

REPO="Wujiamu/PlainFolio"
WORKFLOW="release-installers.yml"
DEFAULT_VIDEO="demo-video/out/legal-workbench-demo-1080p60.mp4"

DRY_RUN=0
VIDEO_ONLY=0
VIDEO="$DEFAULT_VIDEO"
VERSION=""
TIMEOUT_MIN=45

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --video-only) VIDEO_ONLY=1; shift ;;
    --video) VIDEO="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --timeout-min) TIMEOUT_MIN="$2"; shift 2 ;;
    -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

cd "$(dirname "$0")/.."

log() { printf '%s\n' "$*"; }
run() {
  if [[ $DRY_RUN -eq 1 ]]; then
    log "  [dry-run] $*"
  else
    log "  + $*"
    "$@"
  fi
}

# --- 1. 版本号：与 backend/pyproject.toml 对齐，避免标签与产物不一致 -------------
if [[ -z "$VERSION" ]]; then
  VERSION="$(python3 -c 'import re,pathlib; t=pathlib.Path("backend/pyproject.toml").read_text(encoding="utf-8"); m=re.search(r"(?m)^\s*version\s*=\s*\"([^\"]+)\"", t); print(m.group(1) if m else "")')"
fi
if [[ -z "$VERSION" ]]; then
  echo "无法从 backend/pyproject.toml 解析版本号，请用 --version 指定" >&2
  exit 1
fi
TAG="v$VERSION"

log "仓库：$REPO"
log "版本：${VERSION}（标签 ${TAG}）"

# --- 2. 前置检查 ---------------------------------------------------------------
if ! gh auth status >/dev/null 2>&1; then
  if [[ $DRY_RUN -eq 1 ]]; then
    log "警告：gh 当前未登录（dry-run 不需要登录，真实发布会失败）——先执行 gh auth login"
  else
    echo "gh 未登录或凭据已失效，先执行 gh auth login" >&2
    exit 1
  fi
fi

if [[ "$VIDEO" != "none" ]]; then
  if [[ ! -f "$VIDEO" ]]; then
    echo "找不到演示视频：$VIDEO" >&2
    echo "先渲染：cd demo-video && npm ci && npm run render" >&2
    exit 1
  fi
  VIDEO_SIZE="$(stat -f%z "$VIDEO" 2>/dev/null || stat -c%s "$VIDEO")"
  if (( VIDEO_SIZE > 2 * 1024 * 1024 * 1024 )); then
    echo "视频超过 GitHub 单个附件 2 GB 上限：$VIDEO" >&2
    exit 1
  fi
  log "视频：${VIDEO}（$((VIDEO_SIZE / 1048576)) MB）"
fi

# 同版本 Release 若已存在，下面的步骤会改用 --clobber 覆盖附件
if gh release view "$TAG" --repo "$REPO" >/dev/null 2>&1; then
  log "已存在 Release ${TAG}：本次将覆盖同名附件"
else
  log "Release ${TAG} 尚不存在：将由 CI 的 publish-release 任务创建"
fi

# 标签与源码是否同源：CI 从 main 构建安装包，但 gh release create 会复用已存在的标签。
# 若标签落后于 main，Release 页面指向的源码与实际产物不是同一个提交。
if git rev-parse -q --verify "refs/tags/${TAG}" >/dev/null 2>&1; then
  TAG_SHA="$(git rev-list -n1 "$TAG")"
  HEAD_SHA="$(git rev-parse HEAD)"
  if [[ "$TAG_SHA" != "$HEAD_SHA" ]]; then
    BEHIND="$(git rev-list --count "${TAG_SHA}..${HEAD_SHA}")"
    log ""
    log "警告：标签 ${TAG} 指向 ${TAG_SHA:0:7}，落后当前 HEAD（${HEAD_SHA:0:7}）${BEHIND} 个提交。"
    log "      CI 会用 HEAD 构建安装包，但 Release 页面将挂在旧标签上，二者不是同一份源码。"
    log "      若要一致，发布前先执行：git tag -f ${TAG} ${HEAD_SHA:0:7} && git push -f origin ${TAG}"
    if [[ $DRY_RUN -ne 1 ]]; then
      read -r -p "继续发布？[y/N] " REPLY
      [[ "$REPLY" == "y" || "$REPLY" == "Y" ]] || { log "已中止"; exit 1; }
    fi
  else
    log "标签 ${TAG} 与当前 HEAD 一致"
  fi
else
  log "本地无 ${TAG} 标签：CI 会按 HEAD 新建"
fi

# --- 3. 触发 CI 构建并发布（安装包 + 示例案卷 + 校验文件）---------------------
log ""
log "步骤 1/3：触发 ${WORKFLOW}（构建双端安装包、打包示例案卷、创建 Release）"
if [[ $VIDEO_ONLY -eq 1 ]]; then
  log "  已按 --video-only 跳过：假定标签推送或既有 run 已完成构建与发布"
elif [[ $DRY_RUN -eq 1 ]]; then
  log "  [dry-run] gh workflow run $WORKFLOW --repo $REPO -f version=$VERSION -f publish_release=true"
else
  BEFORE="$(gh run list --repo "$REPO" --workflow "$WORKFLOW" --limit 1 --json databaseId --jq '.[0].databaseId // 0')"
  gh workflow run "$WORKFLOW" --repo "$REPO" -f "version=$VERSION" -f publish_release=true
  log "  已触发，等待新 run 出现…"
  RUN_ID=""
  for _ in $(seq 1 30); do
    sleep 5
    CANDIDATE="$(gh run list --repo "$REPO" --workflow "$WORKFLOW" --limit 1 --json databaseId --jq '.[0].databaseId // 0')"
    if [[ -n "$CANDIDATE" && "$CANDIDATE" != "$BEFORE" && "$CANDIDATE" != "0" ]]; then
      RUN_ID="$CANDIDATE"
      break
    fi
  done
  if [[ -z "$RUN_ID" ]]; then
    echo "未发现新的 workflow run，请到 Actions 页面确认" >&2
    exit 1
  fi
  log "  run id：$RUN_ID"
  log "步骤 2/3：等待构建与发布完成（上限 ${TIMEOUT_MIN} 分钟）"
  if ! gh run watch "$RUN_ID" --repo "$REPO" --exit-status >/dev/null 2>&1; then
    echo "run $RUN_ID 未成功，查看详情：gh run view $RUN_ID --repo $REPO --log-failed" >&2
    exit 1
  fi
  log "  CI 完成"
fi

# --- 4. 补传演示视频 -----------------------------------------------------------
log ""
log "步骤 3/3：上传演示视频到 Release"
if [[ "$VIDEO" == "none" ]]; then
  log "  已按 --video none 跳过"
else
  # 附件名必须全 ASCII：GitHub 上传时会剥离非 ASCII 字符
  #（「素章-演示视频-1080p60.mp4」会被存成「-1080p60.mp4」，已实测）。
  ASSET_NAME="PlainFolio-Demo-1080p60.mp4"
  STAGE_DIR="$(mktemp -d)"
  trap 'rm -rf "$STAGE_DIR"' EXIT
  cp "$VIDEO" "$STAGE_DIR/$ASSET_NAME"
  run gh release upload "$TAG" "$STAGE_DIR/$ASSET_NAME" --repo "$REPO" --clobber

  # 视频在 CI 生成 SHA256SUMS.txt 之后才上传，需把它的指纹补进清单再覆盖上传，
  # 否则校验清单与实际附件不一致。
  log "  补录视频指纹到 SHA256SUMS.txt"
  CHECK_DIR="$(mktemp -d)"
  if [[ $DRY_RUN -eq 1 ]]; then
    log "  [dry-run] 下载 SHA256SUMS.txt → 追加 ${ASSET_NAME} 的 sha256 → 覆盖上传"
  elif gh release download "$TAG" --repo "$REPO" --pattern SHA256SUMS.txt --dir "$CHECK_DIR" 2>/dev/null; then
    VIDEO_SUM="$(shasum -a 256 "$STAGE_DIR/$ASSET_NAME" 2>/dev/null | awk '{print $1}' || sha256sum "$STAGE_DIR/$ASSET_NAME" | awk '{print $1}')"
    printf '%s  %s\n' "$VIDEO_SUM" "$ASSET_NAME" >> "$CHECK_DIR/SHA256SUMS.txt"
    gh release upload "$TAG" "$CHECK_DIR/SHA256SUMS.txt" --repo "$REPO" --clobber
    log "  已更新 SHA256SUMS.txt（含视频）"
  else
    log "  警告：Release 中没有 SHA256SUMS.txt，跳过指纹补录"
  fi
  rm -rf "$CHECK_DIR"
fi

# --- 5. 汇总校验与结果 ---------------------------------------------------------
log ""
if [[ $DRY_RUN -eq 1 ]]; then
  log "[dry-run] 完成，未做任何写操作。真实执行后请核对："
  log "  gh release view $TAG --repo $REPO"
  log "  应包含：PlainFolio-Setup-*.exe / PlainFolio-*-macos-arm64.dmg / PlainFolio-Sample-Case-*.zip / PlainFolio-Demo-1080p60.mp4 / SHA256SUMS.txt"
  exit 0
fi

log "Release 资产清单："
gh release view "$TAG" --repo "$REPO" --json assets \
  --jq '.assets[] | "  \(.name)\t\((.size/1048576)|floor) MB"'

if ! gh release view "$TAG" --repo "$REPO" --json assets --jq '.assets[].name' | grep -qi '\.mp4$'; then
  echo "警告：Release 中没有 mp4，演示视频上传可能失败" >&2
  exit 1
fi

log ""
log "发布完成：https://github.com/$REPO/releases/tag/$TAG"
log "README 的下载入口指向 /releases/latest，已随之生效。"