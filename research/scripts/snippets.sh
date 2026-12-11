#!/usr/bin/env bash
# ---
# title: snippets
# description: 프로젝트 내 핵심 코드 스니펫([[snippet]] / @snippet) 검색·검증·추출기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-10'
# updated_date: '2026-12-11'
# ---
# [왜] 트랙 내 검증 스니펫(@snippet / [[snippet]])을 doctree CLI 또는 오프라인 grep 폴백으로 일관되게 조회하려고 만들었다.
# [동작] 입력: 스니펫 키워드 또는 doctree snippet 옵션 → 처리: PATH에 doctree가 있으면 위임, 없으면 존재하는 practice/·tips/에서 고정 문자열 grep -rnFI -- 정렬 조회 → 출력: 매칭 목록, 종료 코드 0
# [확인] tests/test_track_scripts_and_indexes.py (bash -n · shellcheck · 폴백 검색/빈 디렉터리/하이픈 인자 및 2회 실행 멱등성 검증)
# [한계] doctree가 PATH에 없을 때는 정적 문자열 검색 폴백만 수행하며 --verify/--export 상태 변경 기능은 제공하지 않는다.
set -euo pipefail

if command -v doctree >/dev/null 2>&1; then
  exec doctree snippet "$@"
fi

query="${1:-@snippet}"
search_dirs=()
[ -d practice ] && search_dirs+=("practice")
[ -d tips ] && search_dirs+=("tips")

if [ "${#search_dirs[@]}" -eq 0 ]; then
  exit 0
fi

{ grep -rnFI -- "$query" "${search_dirs[@]}" 2>/dev/null || true; } | LC_ALL=C sort
