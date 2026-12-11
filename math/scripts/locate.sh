#!/usr/bin/env bash
# ---
# title: locate
# description: 실습 과제(practice/) 및 원문 페이지(content_data/) 역추적 네비게이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-10'
# updated_date: '2026-12-11'
# ---
# [왜] 트랙 내부 실습(practice/)과 원문 IR(content_data/) 위치를 파일 트리나 키워드로 즉시 역추적하려고 만들었다.
# [동작] 입력: 키워드 또는 --tree(기본값) → 처리: 존재하는 practice/·content_data/ 대상 find 또는 고정 문자열 grep -rnFI -- 정렬 조회 → 출력: 결정론적 정렬 목록, 종료 코드 0
# [확인] tests/test_track_scripts_and_indexes.py (bash -n · shellcheck · 공백/유니코드/빈 디렉터리/하이픈 쿼리 및 2회 실행 멱등성 검증)
# [한계] 현재 작업 디렉터리의 상대 경로 practice/·content_data/만 탐색하며 정규식 검색은 수행하지 않는다.
set -euo pipefail

query="${1:---tree}"
search_dirs=()
[ -d practice ] && search_dirs+=("practice")
[ -d content_data ] && search_dirs+=("content_data")

if [ "${#search_dirs[@]}" -eq 0 ]; then
  exit 0
fi

if [ "$query" = "--tree" ]; then
  find "${search_dirs[@]}" -maxdepth 4 2>/dev/null | LC_ALL=C sort
else
  { grep -rnFI -- "$query" "${search_dirs[@]}" 2>/dev/null || true; } | LC_ALL=C sort
fi
