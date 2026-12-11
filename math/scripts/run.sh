#!/usr/bin/env bash
# ---
# title: run
# description: 실습 과제(main.cpp / main.py / main.java / main.sql) 0.1초 고속 실행기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-10'
# updated_date: '2026-12-11'
# ---
# [왜] 실습 디렉터리나 단일 소스 파일의 main.*를 빌드 도구 설정 없이 즉시 실행하고 C++ 임시 컴파일 디렉터리 누수를 막으려고 만들었다.
# [동작] 입력: 실습 디렉터리 또는 단일 파일 경로와 선택 인자 → 처리: .py/.cpp/.java/.sql 판별 실행(C++는 mktemp -d + EXIT trap 정리 및 종료 코드 보존) → 출력: 프로그램 stdout/stderr 및 원본 종료 코드
# [확인] tests/test_track_scripts_and_indexes.py (bash -n · shellcheck · py/cpp/sql 실행 · 종료 코드 보존 · 임시 디렉터리 무누수 · 2회 실행 멱등성 검증)
# [한계] C++는 clang++(-std=c++20 -O2), Java는 단일 파일 java 런처가 PATH에 있어야 하며 다중 파일 프로젝트 링크는 지원하지 않는다.
set -euo pipefail

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "사용법: $0 <실습_폴더_또는_파일_경로> [인자...]" >&2
  exit 1
fi

target="$1"
shift
if [ ! -e "$target" ] && [ -e "practice/$target" ]; then
  target="practice/$target"
fi

case "$target" in
  -*) target="./$target" ;;
esac

tmp_dir=""

run_cpp_file() {
  local src="$1"
  shift
  tmp_dir="$(mktemp -d)"
  trap 'rm -rf "$tmp_dir"' EXIT
  local out="$tmp_dir/a.out"
  clang++ -std=c++20 -O2 "$src" -o "$out"
  local rc=0
  "$out" "$@" || rc=$?
  exit "$rc"
}

if [ -d "$target" ]; then
  if [ -f "$target/main.py" ]; then
    exec python3 -B "$target/main.py" "$@"
  elif [ -f "$target/main.cpp" ]; then
    run_cpp_file "$target/main.cpp" "$@"
  elif [ -f "$target/main.java" ]; then
    exec java "$target/main.java" "$@"
  elif [ -f "$target/main.sql" ]; then
    cat -- "$target/main.sql"
    exit 0
  fi
elif [ -f "$target" ]; then
  case "$target" in
    *.py)
      exec python3 -B "$target" "$@"
      ;;
    *.cpp)
      run_cpp_file "$target" "$@"
      ;;
    *.java)
      exec java "$target" "$@"
      ;;
    *.sql)
      cat -- "$target"
      exit 0
      ;;
  esac
fi

echo "실행 가능한 main 파일을 찾을 수 없습니다: $target" >&2
exit 1
