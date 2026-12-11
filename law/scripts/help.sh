#!/usr/bin/env bash
# ---
# title: help
# description: 실습(Kata) 실행·테스트·초기화·역추적·스니펫 도구 치트시트 출력 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-10'
# updated_date: '2026-12-11'
# ---
# [왜] 9개 확장 스캐폴딩 트랙의 공통 실습 스크립트 사용법을 단일 명령으로 빠르게 확인하려고 만들었다.
# [동작] 입력: 선택 인자(무시) → 처리: 고정 치트시트 텍스트 출력 → 출력: 치트시트 stdout, 종료 코드 0
# [확인] tests/test_track_scripts_and_indexes.py (bash -n · shellcheck · 2회 연속 실행 멱등성 검증)
# [한계] 정적 치트시트만 출력하며 동적 옵션 파싱이나 트랙별 개별 커스텀 명령은 표시하지 않는다.
set -euo pipefail
cat << 'EOF'
======================================================================
 🛠️  실습(Kata) 빠른 명령어 치트시트
======================================================================
1. 빠른 실행       : ./scripts/run.sh practice/<도서명>/<장>/<절>
2. 단위 테스트     : ./scripts/test.sh practice/<도서명>/<장>/<절>
3. 초기 상태 복원  : ./scripts/reset.sh practice/<도서명>/<장>/<절>
4. 원문 위치 추적  : ./scripts/locate.sh <키워드_또는_--tree>
5. 스니펫 검색     : ./scripts/snippets.sh [키워드|--status|--verify <심볼>|--export|--export-blog]
======================================================================
EOF
