#!/usr/bin/env bash
# ---
# title: reset
# description: 실습 과제(main.* / test.*)를 초기 스켈레톤(.skeleton/) 상태로 복원하는 리셋 도구
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-10'
# updated_date: '2026-12-11'
# ---
# [왜] 실습 도중 수정한 파일을 원본 .skeleton/ 상태로 공백·특수문자 경로 누락 없이 멱등하게 복원하려고 만들었다.
# [동작] 입력: 실습 폴더 경로(단일 또는 상위 디렉터리) → 처리: .skeleton/* 파일을 0644 권한으로 복원(하위 탐색은 -print0 + sort -z + IFS= read -r -d '') → 출력: 초기화 완료 로그, 종료 코드 0(경로 오류 시 1)
# [확인] tests/test_track_scripts_and_indexes.py (bash -n · shellcheck · 공백/유니코드/읽기전용 파일 복원 및 2회 실행 멱등성 검증)
# [한계] .skeleton/ 최상위 일반 파일만 복원하며 하위 중첩 디렉터리나 사용자가 추가로 생성한 불필요 파일은 삭제하지 않는다.
set -euo pipefail

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "사용법: $0 <실습_폴더_경로>" >&2
  exit 1
fi

target="$1"
if [ ! -e "$target" ] && [ -e "practice/$target" ]; then
  target="practice/$target"
fi

if [ ! -d "$target" ]; then
  echo "실습 디렉토리를 찾을 수 없습니다: $target" >&2
  exit 1
fi

case "$target" in
  -*) target="./$target" ;;
esac

reset_kata_dir() {
  local kdir="$1"
  local skel="$kdir/.skeleton"
  [ -d "$skel" ] || return 0
  local src base
  for src in "$skel"/*; do
    [ -f "$src" ] || continue
    base="$(basename -- "$src")"
    cp -f -- "$src" "$kdir/$base"
    chmod -- 644 "$kdir/$base"
  done
  echo "초기화 완료: $kdir"
}

if [ -d "$target/.skeleton" ]; then
  reset_kata_dir "$target"
else
  while IFS= read -r -d '' sdir; do
    reset_kata_dir "$(dirname -- "$sdir")"
  done < <(find "$target" -type d -name ".skeleton" -print0 | LC_ALL=C sort -z)
fi
