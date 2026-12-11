#!/usr/bin/env bash
# ---
# title: test
# description: 실습 과제(test.cpp / test.py / test.java / test.sql) 0.1초 고속 채점기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-10'
# updated_date: '2026-12-11'
# ---
# [왜] 실습 디렉터리의 단위 테스트(test.*)를 빠르게 실행하고 C++ 컴파일 임시 디렉터리 누수를 방지하려고 만들었다.
# [동작] 입력: 실습 디렉터리 경로 → 처리: test.py/test.cpp/test.java/test.sql 판별 실행(C++는 mktemp -d + EXIT trap 정리 및 종료 코드 보존) → 출력: 테스트 결과 및 원본 종료 코드
# [확인] tests/test_track_scripts_and_indexes.py (bash -n · shellcheck · py/cpp/sql 채점 · 종료 코드 보존 · 임시 디렉터리 무누수 · 2회 실행 멱등성 검증)
# [한계] C++는 clang++(-std=c++20 -O2), Java는 단일 파일 java 런처가 PATH에 있어야 하며 SQL 검증은 기본 키워드 존재 확인만 수행한다.
set -euo pipefail

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "사용법: $0 <실습_폴더_경로>" >&2
  exit 1
fi

target="$1"
if [ ! -e "$target" ] && [ -e "practice/$target" ]; then
  target="practice/$target"
fi

case "$target" in
  -*) target="./$target" ;;
esac

tmp_dir=""

if [ -d "$target" ]; then
  if [ -f "$target/test.py" ]; then
    exec python3 -B "$target/test.py"
  elif [ -f "$target/test.cpp" ]; then
    tmp_dir="$(mktemp -d)"
    trap 'rm -rf "$tmp_dir"' EXIT
    out="$tmp_dir/test_bin"
    clang++ -std=c++20 -O2 "$target/test.cpp" -o "$out"
    rc=0
    "$out" || rc=$?
    exit "$rc"
  elif [ -f "$target/test.java" ]; then
    exec java "$target/test.java"
  elif [ -f "$target/test.sql" ]; then
    grep -qiE "SELECT|CREATE|INSERT|EXPLAIN" -- "$target/test.sql"
    echo "SQL test verified: $target/test.sql"
    exit 0
  fi
fi

echo "실행 가능한 test 파일을 찾을 수 없습니다: $target" >&2
exit 1
