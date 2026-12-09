#!/usr/bin/env bash
set -euo pipefail

current_sha="$(gh api "repos/${GH_REPO}/git/ref/heads/${GITHUB_REF_NAME}" --jq .object.sha)"
if [ "$current_sha" != "$GITHUB_SHA" ]; then
    echo 'A newer commit is on the branch; keeping its downloads.'
    exit 0
fi

work="$(mktemp -d -t campus-publish.XXXXXXXX)"
trap 'rm -r -- "$work"' EXIT

publish() {
    local tag="$1" title="$2" asset="$3" instructions="$4"
    local name checksum staged release_id staged_id old_id verified_sha final_id
    name="$(basename "$asset")"
    checksum="$(sha256sum "$asset" | cut -d ' ' -f 1)"
    staged="${name}.pending-${GITHUB_SHA}"
    printf '%s\n\n下载下方的 %s，Source code 是源码。\n\n源码提交：%s\n\nSHA256：%s\n' \
        "$instructions" "$name" "$GITHUB_SHA" "$checksum" > "$work/notes.md"

    if ! release_id="$(gh release view "$tag" --json databaseId --jq .databaseId)"; then
        gh release create "$tag" --target "$GITHUB_SHA" --title "$title" --notes-file "$work/notes.md" --draft
        release_id="$(gh release view "$tag" --json databaseId --jq .databaseId)"
    fi

    # Upload and verify first; the existing download stays available on failure.
    cp -- "$asset" "$work/$staged"
    gh release upload "$tag" "$work/$staged" --clobber
    mkdir -p "$work/verified"
    gh release download "$tag" --pattern "$staged" --dir "$work/verified" --clobber
    verified_sha="$(sha256sum "$work/verified/$staged" | cut -d ' ' -f 1)"
    [ "$verified_sha" = "$checksum" ] || { echo 'Uploaded checksum does not match.' >&2; return 1; }
    staged_id="$(gh api "repos/${GH_REPO}/releases/${release_id}/assets" --jq ".[] | select(.name == \"${staged}\") | .id")"
    [ -n "$staged_id" ]
    old_id="$(gh api "repos/${GH_REPO}/releases/${release_id}/assets" --jq ".[] | select(.name == \"${name}\") | .id")"
    if [ -n "$old_id" ]; then
        gh api --method PATCH "repos/${GH_REPO}/releases/assets/${old_id}" -f name="${name}.previous-${old_id}" >/dev/null
    fi
    gh api --method PATCH "repos/${GH_REPO}/releases/assets/${staged_id}" -f name="$name" >/dev/null

    # Draft releases may exist before GitHub creates their tag.
    if gh api "repos/${GH_REPO}/git/ref/tags/${tag}" >/dev/null 2>&1; then
        gh api --method PATCH "repos/${GH_REPO}/git/refs/tags/${tag}" -f sha="$GITHUB_SHA" -F force=true >/dev/null
    else
        gh api --method POST "repos/${GH_REPO}/git/refs" -f ref="refs/tags/${tag}" -f sha="$GITHUB_SHA" >/dev/null
    fi
    gh release edit "$tag" --title "$title" --notes-file "$work/notes.md" --draft=false --latest=false
    verified_sha="$(gh api "repos/${GH_REPO}/git/ref/tags/${tag}" --jq .object.sha)"
    [ "$verified_sha" = "$GITHUB_SHA" ]
    final_id="$(gh api "repos/${GH_REPO}/releases/${release_id}/assets" --jq ".[] | select(.name == \"${name}\") | .id")"
    [ "$final_id" = "$staged_id" ]

    # Remove only earlier downloads renamed by this script, after publication.
    while IFS=$'\t' read -r previous_id previous_name; do
        case "$previous_name" in
            "$name".previous-*) gh api --method DELETE "repos/${GH_REPO}/releases/assets/${previous_id}" ;;
        esac
    done < <(gh api "repos/${GH_REPO}/releases/${release_id}/assets" --jq '.[] | [.id, .name] | @tsv')
}

if [ "$GITHUB_REF_NAME" = main ]; then
    publish version1-windows '版本1 Windows' dist/szu-campus-keepalive-v1-windows.zip '解压到一个文件夹，双击第一层的“校园网保活-版本1.exe”。无需安装 Python，保留旁边的 _internal 文件夹。'
    publish version1-linux '版本1 Linux' dist/szu-campus-keepalive-v1-linux.tar.gz '解压到一个文件夹，按 README 安装依赖后，在第一层运行 sh start.sh。'
    publish version1-macos '版本1 macOS' dist/szu-campus-keepalive-v1-macos.zip '解压后把“SZU 校园网保活.app”拖进“应用程序”。首次打开若被系统拦住，到“系统设置 → 隐私与安全性”点“仍要打开”。需要 macOS 13+ 和 Python 3.10+，支持 Apple 芯片和 Intel。'
    gh release edit version1-windows --latest
elif [ "$GITHUB_REF_NAME" = sub ]; then
    publish version2-windows '版本2 Windows' dist/szu-campus-keepalive-v2-windows.zip '解压到一个文件夹，双击第一层的“校园网保活-版本2.exe”。含图片轮换，可调整间隔、暂停或手动换图。无需安装 Python，保留旁边的 _internal 文件夹。'
else
    echo 'Only main and sub have download pages.' >&2
    exit 1
fi
