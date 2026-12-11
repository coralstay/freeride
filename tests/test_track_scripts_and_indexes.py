# ---
# title: test_track_scripts_and_indexes
# description: freeride 9개 비독립 트랙 스크립트 멱등성·누수 방지·회귀·프로퍼티 테스트 및 저장소 인덱스 정합성 검증
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 9개 확장 스캐폴딩 트랙의 scripts/*.sh 6종(총 54개)에서 C++ 임시 디렉터리 누수, 공백·특수문자 경로 파손, 빈 인자 오작동,
#   그리고 .book-sources/.opensource/index.json 및 research 매니페스트 정합성 드리프트가 재발하지 않도록 자동 검증하려고 만들었다.
# [동작] 입력: freeride 루트 경로와 격리 임시 디렉터리(TMPDIR 포함) → 처리: bash -n · shellcheck · source-header 정적 검증,
#   9개 트랙 스크립트 2회 연속 실행 멱등성·누수 검증, 인덱스·layout.yaml·research 매니페스트 회귀 검증,
#   Hypothesis(@given) 또는 stdlib 시드 고정 무작위 생성기(100회 이상) 기반 프로퍼티 테스트 실행 → 출력: unittest/pytest 통과 결과
# [확인] python3 -m unittest discover -s tests -v 및 pytest+Hypothesis(6.170.44), ruff check, source-header lint --strict 전체 통과로 확인한다.
# [한계] Java 단일 파일 실행(main.java/test.java)은 샌드박스 외부 ~/.asdf JDK 접근 제약으로 제외했고,
#   snippets.sh는 PATH에서 doctree를 배제한 오프라인 grep 폴백 경로만 실행 검증한다.

from __future__ import annotations

import json
import os
import pathlib
import random
import shutil
import stat
import string
import subprocess
import tempfile
import unittest
from typing import Any

try:
    from hypothesis import HealthCheck, given, settings
    from hypothesis import strategies as st

    HAS_HYPOTHESIS = True
except ImportError:  # pragma: no cover - stdlib fallback path
    HAS_HYPOTHESIS = False


FREERIDE_ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = FREERIDE_ROOT.parent
BIN_DIR = WORKSPACE_ROOT / "bin"

NON_INDEPENDENT_TRACKS: tuple[str, ...] = (
    "architecture",
    "business",
    "handcrafted-ts",
    "it-certifications",
    "law",
    "learning",
    "math",
    "real-estate",
    "research",
)
SCRIPT_NAMES: tuple[str, ...] = (
    "help.sh",
    "locate.sh",
    "reset.sh",
    "run.sh",
    "snippets.sh",
    "test.sh",
)

FALLBACK_TRIALS = 100
HYPOTHESIS_TRIALS = 100
GIB_BYTES = 1024**3


def recompute_index_header(doc: dict[str, Any], store_root: str) -> dict[str, Any]:
    """packages 목록으로부터 저장소 index.json 집계 헤더를 결정론적으로 재계산한다."""
    packages = doc["packages"]
    total_files = sum(int(pkg["extracted_files_count"]) for pkg in packages)
    total_bytes = sum(int(pkg["extracted_bytes"]) for pkg in packages)
    updated = dict(doc)
    updated["store_root"] = store_root
    updated["total_packages"] = len(packages)
    updated["total_extracted_files"] = total_files
    updated["total_extracted_bytes"] = total_bytes
    updated["total_extracted_gib"] = round(total_bytes / GIB_BYTES, 4)
    return updated


def make_clean_env(tmpdir: pathlib.Path, *, hide_doctree: bool = False) -> dict[str, str]:
    """격리된 TMPDIR을 지정하고 필요 시 doctree를 제외한 실행 환경을 만든다."""
    env = os.environ.copy()
    env["TMPDIR"] = str(tmpdir)
    env["LC_ALL"] = "C"
    if hide_doctree:
        parts = [
            entry
            for entry in env.get("PATH", "/usr/bin:/bin").split(os.pathsep)
            if entry and not (pathlib.Path(entry) / "doctree").exists()
        ]
        env["PATH"] = os.pathsep.join(parts) if parts else "/usr/bin:/bin"
    return env


def run_cmd(
    cmd: list[str],
    *,
    cwd: pathlib.Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """서브프로세스를 비대화식으로 실행하고 결과를 반환한다."""
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _assert_index_aggregation_invariant(
    left_pkgs: list[dict[str, int | str]],
    right_pkgs: list[dict[str, int | str]],
) -> None:
    """분할 저장소 보존 법칙과 재집계 멱등성 불변식을 검증한다."""
    left_doc = recompute_index_header({"packages": left_pkgs}, "/store/a")
    right_doc = recompute_index_header({"packages": right_pkgs}, "/store/b")
    merged_doc = recompute_index_header(
        {"packages": [*left_pkgs, *right_pkgs]},
        "/store/all",
    )

    assert left_doc["total_packages"] == len(left_pkgs)
    assert right_doc["total_packages"] == len(right_pkgs)
    assert left_doc["total_packages"] + right_doc["total_packages"] == merged_doc["total_packages"]
    assert (
        left_doc["total_extracted_files"] + right_doc["total_extracted_files"]
        == merged_doc["total_extracted_files"]
    )
    assert (
        left_doc["total_extracted_bytes"] + right_doc["total_extracted_bytes"]
        == merged_doc["total_extracted_bytes"]
    )
    assert merged_doc["total_extracted_gib"] == round(
        merged_doc["total_extracted_bytes"] / GIB_BYTES,
        4,
    )
    assert recompute_index_header(merged_doc, "/store/all") == merged_doc


def _assert_reset_idempotent_case(
    reset_script: pathlib.Path,
    rel_dir_name: str,
    orig_main: str,
    mutated_main: str,
    orig_test: str,
    mutated_test: str,
    make_readonly: bool,
    use_recursive: bool,
) -> None:
    """임의 경로·임의 변형 파일에 대해 reset.sh 2회 연속 실행 멱등성을 검증한다."""
    with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
        ws = pathlib.Path(ws_str)
        tmpdir = pathlib.Path(tmp_str)
        env = make_clean_env(tmpdir)

        kata = ws / "practice" / rel_dir_name
        skel = kata / ".skeleton"
        skel.mkdir(parents=True)
        (skel / "main.py").write_text(orig_main, encoding="utf-8")
        (skel / "test.py").write_text(orig_test, encoding="utf-8")
        (kata / "main.py").write_text(mutated_main, encoding="utf-8")
        (kata / "test.py").write_text(mutated_test, encoding="utf-8")
        if make_readonly:
            os.chmod(kata / "main.py", 0o444)

        target_arg = "practice" if use_recursive else str(pathlib.Path("practice") / rel_dir_name)
        r1 = run_cmd([str(reset_script), target_arg], cwd=ws, env=env)
        assert r1.returncode == 0, f"run1 failed: {r1.stderr}"
        assert (kata / "main.py").read_text(encoding="utf-8") == orig_main
        assert (kata / "test.py").read_text(encoding="utf-8") == orig_test
        assert stat.S_IMODE((kata / "main.py").stat().st_mode) == 0o644
        assert stat.S_IMODE((kata / "test.py").stat().st_mode) == 0o644

        r2 = run_cmd([str(reset_script), target_arg], cwd=ws, env=env)
        assert r2.returncode == 0, f"run2 failed: {r2.stderr}"
        assert r2.stdout == r1.stdout
        assert r2.stderr == r1.stderr
        assert (kata / "main.py").read_text(encoding="utf-8") == orig_main
        assert (kata / "test.py").read_text(encoding="utf-8") == orig_test
        assert (skel / "main.py").read_text(encoding="utf-8") == orig_main
        assert (skel / "test.py").read_text(encoding="utf-8") == orig_test
        assert list(tmpdir.iterdir()) == []


def _assert_run_python_idempotent_case(
    run_script: pathlib.Path,
    exit_code: int,
    cli_args: list[str],
) -> None:
    """임의 종료 코드·임의 인자에 대해 run.sh 2회 연속 실행과 무누수를 검증한다."""
    with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
        ws = pathlib.Path(ws_str)
        tmpdir = pathlib.Path(tmp_str)
        env = make_clean_env(tmpdir)

        kata = ws / "practice" / "도서 검증" / "절 01"
        kata.mkdir(parents=True)
        (kata / "main.py").write_text(
            "import json, sys\n"
            "print(json.dumps(sys.argv[1:], ensure_ascii=False))\n"
            f"raise SystemExit({exit_code})\n",
            encoding="utf-8",
        )

        rel_target = "도서 검증/절 01"
        r1 = run_cmd([str(run_script), rel_target, *cli_args], cwd=ws, env=env)
        r2 = run_cmd([str(run_script), rel_target, *cli_args], cwd=ws, env=env)
        assert r1.returncode == exit_code
        assert r2.returncode == exit_code
        assert r1.stdout == r2.stdout
        assert json.loads(r1.stdout) == cli_args
        assert not (kata / "__pycache__").exists()
        assert list(tmpdir.iterdir()) == []


def _assert_query_scripts_idempotent_case(
    locate_script: pathlib.Path,
    snippets_script: pathlib.Path,
    query: str,
) -> None:
    """임의 검색어(하이픈·정규식 특수문자·유니코드 포함)에 대해 locate/snippets 2회 실행 멱등성을 검증한다."""
    with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
        ws = pathlib.Path(ws_str)
        tmpdir = pathlib.Path(tmp_str)
        env = make_clean_env(tmpdir, hide_doctree=True)

        pdir = ws / "practice" / "도서 A"
        cdir = ws / "content_data" / "도서 A"
        tdir = ws / "tips"
        pdir.mkdir(parents=True)
        cdir.mkdir(parents=True)
        tdir.mkdir(parents=True)
        (pdir / "main.py").write_text("# @snippet demo -flag [x]\n", encoding="utf-8")
        (cdir / "page.txt").write_text("본문 -flag [x] 유니코드\n", encoding="utf-8")
        (tdir / "snippets.md").write_text("@snippet -flag [x]\n", encoding="utf-8")

        before_files = sorted(str(p.relative_to(ws)) for p in ws.rglob("*"))
        for script in (locate_script, snippets_script):
            r1 = run_cmd([str(script), query], cwd=ws, env=env)
            r2 = run_cmd([str(script), query], cwd=ws, env=env)
            assert r1.returncode == 0, f"{script.name} rc={r1.returncode} stderr={r1.stderr}"
            assert r2.returncode == 0, f"{script.name} rc2={r2.returncode} stderr={r2.stderr}"
            assert r1.stdout == r2.stdout
        after_files = sorted(str(p.relative_to(ws)) for p in ws.rglob("*"))
        assert before_files == after_files
        assert list(tmpdir.iterdir()) == []


class TestTrackScriptsStaticAndRegression(unittest.TestCase):
    """9개 비독립 트랙 스크립트 54종의 정적 검증·실행 멱등성·누수 방지 회귀 테스트."""

    def test_all_nine_tracks_have_identical_executable_scripts(self) -> None:
        canonical = {
            name: (FREERIDE_ROOT / "architecture" / "scripts" / name).read_bytes()
            for name in SCRIPT_NAMES
        }
        for track in NON_INDEPENDENT_TRACKS:
            for name in SCRIPT_NAMES:
                script = FREERIDE_ROOT / track / "scripts" / name
                self.assertTrue(script.is_file(), f"missing {script}")
                self.assertTrue(os.access(script, os.X_OK), f"not executable: {script}")
                self.assertEqual(script.read_bytes(), canonical[name], f"drift in {script}")

    def test_all_54_scripts_pass_bash_syntax_check(self) -> None:
        for track in NON_INDEPENDENT_TRACKS:
            for name in SCRIPT_NAMES:
                script = FREERIDE_ROOT / track / "scripts" / name
                res = subprocess.run(
                    ["bash", "-n", str(script)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, f"bash -n failed on {script}: {res.stderr}")

    def test_all_54_scripts_pass_shellcheck(self) -> None:
        shellcheck = BIN_DIR / "shellcheck"
        cmd_bin = str(shellcheck) if shellcheck.exists() else shutil.which("shellcheck")
        self.assertIsNotNone(cmd_bin, "shellcheck binary not found")
        assert cmd_bin is not None
        scripts = [
            str(FREERIDE_ROOT / track / "scripts" / name)
            for track in NON_INDEPENDENT_TRACKS
            for name in SCRIPT_NAMES
        ]
        res = subprocess.run(
            [cmd_bin, *scripts],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"shellcheck failed:\n{res.stdout}\n{res.stderr}")

    def test_all_54_scripts_and_layout_pass_source_header_lint(self) -> None:
        sh_bin = BIN_DIR / "source-header"
        cmd_bin = str(sh_bin) if sh_bin.exists() else shutil.which("source-header")
        self.assertIsNotNone(cmd_bin, "source-header binary not found")
        assert cmd_bin is not None
        targets = [
            str(FREERIDE_ROOT / "layout.yaml"),
            str(pathlib.Path(__file__).resolve()),
            *(
                str(FREERIDE_ROOT / track / "scripts" / name)
                for track in NON_INDEPENDENT_TRACKS
                for name in SCRIPT_NAMES
            ),
        ]
        res = subprocess.run(
            [cmd_bin, "lint", "--strict", *targets],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"source-header lint failed:\n{res.stdout}\n{res.stderr}")

    def test_all_nine_tracks_six_scripts_idempotent_in_isolated_unicode_kata(self) -> None:
        for track in NON_INDEPENDENT_TRACKS:
            scripts_dir = FREERIDE_ROOT / track / "scripts"
            with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
                ws = pathlib.Path(ws_str)
                tmpdir = pathlib.Path(tmp_str)
                env = make_clean_env(tmpdir, hide_doctree=True)

                kata = ws / "practice" / "도서 테스트 1" / "장 01" / "절 01 공백"
                skel = kata / ".skeleton"
                skel.mkdir(parents=True)
                cdata = ws / "content_data" / "도서 테스트 1"
                cdata.mkdir(parents=True)
                tips = ws / "tips"
                tips.mkdir(parents=True)

                orig_main = (
                    "# @snippet greet_token\n"
                    "import sys\n"
                    "def greet(name: str) -> str:\n"
                    "    return f'안녕 {name}'\n"
                    "if __name__ == '__main__':\n"
                    "    print(greet(sys.argv[1] if len(sys.argv) > 1 else '세계'))\n"
                )
                orig_test = (
                    "import main\n"
                    "assert main.greet('코랄') == '안녕 코랄'\n"
                    "print('PASS')\n"
                )
                (skel / "main.py").write_text(orig_main, encoding="utf-8")
                (skel / "test.py").write_text(orig_test, encoding="utf-8")
                (kata / "main.py").write_text(orig_main, encoding="utf-8")
                (kata / "test.py").write_text(orig_test, encoding="utf-8")
                (cdata / "01-1page.txt").write_text("유니코드 키워드 본문\n", encoding="utf-8")
                (tips / "snippets.md").write_text("@snippet greet_token\n", encoding="utf-8")

                # 1. help.sh (2x)
                h1 = run_cmd([str(scripts_dir / "help.sh")], cwd=ws, env=env)
                h2 = run_cmd([str(scripts_dir / "help.sh")], cwd=ws, env=env)
                self.assertEqual((h1.returncode, h2.returncode), (0, 0))
                self.assertEqual(h1.stdout, h2.stdout)
                self.assertIn("./scripts/run.sh", h1.stdout)

                # 2. locate.sh (--tree & keyword, 2x each)
                for q in ("--tree", "유니코드 키워드"):
                    l1 = run_cmd([str(scripts_dir / "locate.sh"), q], cwd=ws, env=env)
                    l2 = run_cmd([str(scripts_dir / "locate.sh"), q], cwd=ws, env=env)
                    self.assertEqual((l1.returncode, l2.returncode), (0, 0))
                    self.assertEqual(l1.stdout, l2.stdout)
                    self.assertTrue(l1.stdout.strip())

                # 3. snippets.sh (offline fallback, 2x)
                s1 = run_cmd([str(scripts_dir / "snippets.sh"), "@snippet"], cwd=ws, env=env)
                s2 = run_cmd([str(scripts_dir / "snippets.sh"), "@snippet"], cwd=ws, env=env)
                self.assertEqual((s1.returncode, s2.returncode), (0, 0))
                self.assertEqual(s1.stdout, s2.stdout)
                self.assertIn("greet_token", s1.stdout)

                # 4. run.sh (relative under practice/, 2x)
                rel_kata = "도서 테스트 1/장 01/절 01 공백"
                r1 = run_cmd([str(scripts_dir / "run.sh"), rel_kata, "테스터 1"], cwd=ws, env=env)
                r2 = run_cmd([str(scripts_dir / "run.sh"), rel_kata, "테스터 1"], cwd=ws, env=env)
                self.assertEqual((r1.returncode, r2.returncode), (0, 0))
                self.assertEqual(r1.stdout, "안녕 테스터 1\n")
                self.assertEqual(r1.stdout, r2.stdout)

                # 5. test.sh (imports main, verifies -B avoids __pycache__, 2x)
                t1 = run_cmd([str(scripts_dir / "test.sh"), rel_kata], cwd=ws, env=env)
                t2 = run_cmd([str(scripts_dir / "test.sh"), rel_kata], cwd=ws, env=env)
                self.assertEqual((t1.returncode, t2.returncode), (0, 0))
                self.assertEqual(t1.stdout, "PASS\n")
                self.assertEqual(t1.stdout, t2.stdout)
                self.assertFalse((kata / "__pycache__").exists())

                # 6. reset.sh (mutated -> restored, 2x)
                (kata / "main.py").write_text("# mutated\n", encoding="utf-8")
                (kata / "test.py").write_text("# broken\n", encoding="utf-8")
                rs1 = run_cmd([str(scripts_dir / "reset.sh"), "practice"], cwd=ws, env=env)
                rs2 = run_cmd([str(scripts_dir / "reset.sh"), "practice"], cwd=ws, env=env)
                self.assertEqual((rs1.returncode, rs2.returncode), (0, 0))
                self.assertEqual(rs1.stdout, rs2.stdout)
                self.assertEqual((kata / "main.py").read_text(encoding="utf-8"), orig_main)
                self.assertEqual((kata / "test.py").read_text(encoding="utf-8"), orig_test)
                self.assertEqual(list(tmpdir.iterdir()), [])

    def test_run_sh_and_test_sh_cpp_no_tmpdir_leak_and_exit_code_preserved(self) -> None:
        if shutil.which("clang++") is None:
            self.skipTest("clang++ not available")
        run_sh = FREERIDE_ROOT / "architecture" / "scripts" / "run.sh"
        test_sh = FREERIDE_ROOT / "architecture" / "scripts" / "test.sh"

        with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
            ws = pathlib.Path(ws_str)
            tmpdir = pathlib.Path(tmp_str)
            env = make_clean_env(tmpdir)

            kata = ws / "practice" / "도서 C++ 1" / "장 01"
            kata.mkdir(parents=True)
            (kata / "main.cpp").write_text(
                "#include <iostream>\n"
                "int main(int argc, char** argv) {\n"
                "  std::cout << argc;\n"
                "  for (int i = 1; i < argc; ++i) std::cout << '|' << argv[i];\n"
                "  std::cout << '\\n';\n"
                "  return 0;\n"
                "}\n",
                encoding="utf-8",
            )
            r1 = run_cmd([str(run_sh), str(kata), "a b", "한글"], cwd=ws, env=env)
            self.assertEqual(list(tmpdir.iterdir()), [], "run.sh leaked TMPDIR on run 1")
            r2 = run_cmd([str(run_sh), str(kata), "a b", "한글"], cwd=ws, env=env)
            self.assertEqual(list(tmpdir.iterdir()), [], "run.sh leaked TMPDIR on run 2")
            self.assertEqual((r1.returncode, r2.returncode), (0, 0))
            self.assertEqual(r1.stdout, "3|a b|한글\n")
            self.assertEqual(r1.stdout, r2.stdout)

            # Direct .cpp file path + non-zero exit code preservation
            nonzero_cpp = kata / "exit37.cpp"
            nonzero_cpp.write_text("int main() { return 37; }\n", encoding="utf-8")
            rn = run_cmd([str(run_sh), str(nonzero_cpp)], cwd=ws, env=env)
            self.assertEqual(rn.returncode, 37)
            self.assertEqual(list(tmpdir.iterdir()), [], "run.sh leaked TMPDIR on non-zero exit")

            # Compile error cleanup
            broken_dir = ws / "practice" / "broken cpp"
            broken_dir.mkdir(parents=True)
            (broken_dir / "main.cpp").write_text("this is not valid c++;\n", encoding="utf-8")
            rb = run_cmd([str(run_sh), str(broken_dir)], cwd=ws, env=env)
            self.assertNotEqual(rb.returncode, 0)
            self.assertEqual(list(tmpdir.iterdir()), [], "run.sh leaked TMPDIR on compile error")

            # test.cpp pass, non-zero fail, and compile error cleanup
            (kata / "test.cpp").write_text(
                "#include <iostream>\nint main(){ std::cout << \"CPP_OK\\n\"; return 0; }\n",
                encoding="utf-8",
            )
            t1 = run_cmd([str(test_sh), str(kata)], cwd=ws, env=env)
            self.assertEqual(list(tmpdir.iterdir()), [], "test.sh leaked TMPDIR on pass 1")
            t2 = run_cmd([str(test_sh), str(kata)], cwd=ws, env=env)
            self.assertEqual(list(tmpdir.iterdir()), [], "test.sh leaked TMPDIR on pass 2")
            self.assertEqual((t1.returncode, t2.returncode), (0, 0))
            self.assertEqual(t1.stdout, "CPP_OK\n")

            (kata / "test.cpp").write_text("int main(){ return 19; }\n", encoding="utf-8")
            tf = run_cmd([str(test_sh), str(kata)], cwd=ws, env=env)
            self.assertEqual(tf.returncode, 19)
            self.assertEqual(list(tmpdir.iterdir()), [], "test.sh leaked TMPDIR on test fail")

            (broken_dir / "test.cpp").write_text("syntax error ???\n", encoding="utf-8")
            tb = run_cmd([str(test_sh), str(broken_dir)], cwd=ws, env=env)
            self.assertNotEqual(tb.returncode, 0)
            self.assertEqual(list(tmpdir.iterdir()), [], "test.sh leaked TMPDIR on compile error")

    def test_sql_empty_invalid_and_missing_dir_edge_cases(self) -> None:
        scripts_dir = FREERIDE_ROOT / "architecture" / "scripts"
        with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
            ws = pathlib.Path(ws_str)
            tmpdir = pathlib.Path(tmp_str)
            env = make_clean_env(tmpdir, hide_doctree=True)

            # Empty workspace: locate/snippets must exit 0 cleanly without practice/content_data/tips
            for script_name in ("locate.sh", "snippets.sh"):
                r = run_cmd([str(scripts_dir / script_name)], cwd=ws, env=env)
                self.assertEqual(r.returncode, 0, f"{script_name} failed in empty ws: {r.stderr}")
                self.assertEqual(r.stdout, "")

            # Guard against empty argument "" targeting practice/
            kata = ws / "practice" / "sql kata"
            skel = kata / ".skeleton"
            skel.mkdir(parents=True)
            (skel / "main.sql").write_text("SELECT 1;\n", encoding="utf-8")
            (kata / "main.sql").write_text("SELECT 2;\n", encoding="utf-8")
            (kata / "test.sql").write_text("SELECT 2;\n", encoding="utf-8")

            for script_name in ("run.sh", "test.sh", "reset.sh"):
                r_noarg = run_cmd([str(scripts_dir / script_name)], cwd=ws, env=env)
                r_empty = run_cmd([str(scripts_dir / script_name), ""], cwd=ws, env=env)
                r_missing = run_cmd([str(scripts_dir / script_name), "no-such-dir"], cwd=ws, env=env)
                self.assertEqual(r_noarg.returncode, 1)
                self.assertEqual(r_empty.returncode, 1)
                self.assertEqual(r_missing.returncode, 1)
            # Verify reset.sh "" did NOT reset practice/sql kata/main.sql!
            self.assertEqual((kata / "main.sql").read_text(encoding="utf-8"), "SELECT 2;\n")

            # SQL run & test (2x idempotent) + invalid SQL failure
            rs1 = run_cmd([str(scripts_dir / "run.sh"), "sql kata"], cwd=ws, env=env)
            rs2 = run_cmd([str(scripts_dir / "run.sh"), "sql kata"], cwd=ws, env=env)
            self.assertEqual((rs1.returncode, rs2.returncode), (0, 0))
            self.assertEqual(rs1.stdout, "SELECT 2;\n")
            self.assertEqual(rs1.stdout, rs2.stdout)

            ts1 = run_cmd([str(scripts_dir / "test.sh"), "sql kata"], cwd=ws, env=env)
            ts2 = run_cmd([str(scripts_dir / "test.sh"), "sql kata"], cwd=ws, env=env)
            self.assertEqual((ts1.returncode, ts2.returncode), (0, 0))
            self.assertEqual(ts1.stdout, ts2.stdout)

            (kata / "test.sql").write_text("just plain text without keyword\n", encoding="utf-8")
            ts_bad = run_cmd([str(scripts_dir / "test.sh"), "sql kata"], cwd=ws, env=env)
            self.assertNotEqual(ts_bad.returncode, 0)

            # Leading-hyphen directory safety for reset.sh
            dash_kata = ws / "-dash kata"
            (dash_kata / ".skeleton").mkdir(parents=True)
            (dash_kata / ".skeleton" / "main.py").write_text("x = 1\n", encoding="utf-8")
            (dash_kata / "main.py").write_text("x = 999\n", encoding="utf-8")
            rd1 = run_cmd([str(scripts_dir / "reset.sh"), "-dash kata"], cwd=ws, env=env)
            rd2 = run_cmd([str(scripts_dir / "reset.sh"), "-dash kata"], cwd=ws, env=env)
            self.assertEqual((rd1.returncode, rd2.returncode), (0, 0))
            self.assertEqual(rd1.stdout, rd2.stdout)
            self.assertEqual((dash_kata / "main.py").read_text(encoding="utf-8"), "x = 1\n")


class TestStoreIndexesLayoutAndManifests(unittest.TestCase):
    """저장소 index.json 집계 헤더, layout.yaml, research 매니페스트 정합성 회귀 테스트."""

    def test_book_sources_and_opensource_index_headers_match_packages(self) -> None:
        expected_counts = {
            ".book-sources": 7,
            ".opensource": 49,
        }
        seen_slugs: dict[str, set[str]] = {}

        for store_name, expected_pkg_count in expected_counts.items():
            store_dir = FREERIDE_ROOT / store_name
            index_path = store_dir / "index.json"
            self.assertTrue(index_path.is_file(), f"missing {index_path}")
            doc = json.loads(index_path.read_text(encoding="utf-8"))
            packages = doc["packages"]

            self.assertEqual(doc["store_root"], str(store_dir))
            self.assertEqual(len(packages), expected_pkg_count)
            self.assertEqual(doc["total_packages"], len(packages))
            self.assertEqual(
                doc["total_extracted_files"],
                sum(int(pkg["extracted_files_count"]) for pkg in packages),
            )
            self.assertEqual(
                doc["total_extracted_bytes"],
                sum(int(pkg["extracted_bytes"]) for pkg in packages),
            )
            self.assertEqual(
                doc["total_extracted_gib"],
                round(doc["total_extracted_bytes"] / GIB_BYTES, 4),
            )
            self.assertEqual(recompute_index_header(doc, str(store_dir)), doc)

            slugs = [pkg["slug"] for pkg in packages]
            self.assertEqual(len(slugs), len(set(slugs)), f"duplicate slugs in {store_name}")
            disk_dirs = sorted(p.name for p in store_dir.iterdir() if p.is_dir())
            self.assertEqual(sorted(slugs), disk_dirs)
            seen_slugs[store_name] = set(slugs)

        self.assertEqual(seen_slugs[".book-sources"] & seen_slugs[".opensource"], set())

    def test_layout_yaml_registers_book_sources_alongside_opensource(self) -> None:
        layout_text = (FREERIDE_ROOT / "layout.yaml").read_text(encoding="utf-8")
        in_handcrafted = False
        in_dirs = False
        handcrafted_dirs: list[str] = []
        for raw_line in layout_text.splitlines():
            stripped = raw_line.strip()
            if stripped == "handcrafted:":
                in_handcrafted = True
                in_dirs = False
                continue
            if in_handcrafted and raw_line.startswith("  ") and not raw_line.startswith("    "):
                in_handcrafted = False
                in_dirs = False
            if in_handcrafted and stripped == "directories:":
                in_dirs = True
                continue
            if in_dirs:
                if stripped.startswith("- "):
                    handcrafted_dirs.append(stripped[2:].strip().strip('"').strip("'"))
                elif stripped and not stripped.startswith("#"):
                    in_dirs = False

        self.assertIn(".opensource", handcrafted_dirs)
        self.assertIn(".book-sources", handcrafted_dirs)

    def test_research_manifests_reflect_book_sources_and_have_no_stale_paths(self) -> None:
        research_dir = FREERIDE_ROOT / "research"
        for filename in ("MANIFEST.json", "BOOK_OSS_MAP.json"):
            manifest_path = research_dir / ".opensource" / filename
            self.assertTrue(manifest_path.is_file(), f"missing {manifest_path}")
            raw = manifest_path.read_text(encoding="utf-8")
            self.assertNotIn(".opensource/LLMs-from-scratch", raw)

            data = json.loads(raw)
            linked = data["linked_packages"]
            self.assertEqual(data["linked_packages_count"], len(linked))

            llm_entries = [pkg for pkg in linked if pkg["slug"] == "LLMs-from-scratch"]
            self.assertEqual(len(llm_entries), 1)
            self.assertEqual(llm_entries[0]["symlink"], ".book-sources/LLMs-from-scratch")
            self.assertEqual(
                llm_entries[0]["target"],
                "../../.book-sources/LLMs-from-scratch/v1.0.20",
            )

            for pkg in linked:
                sym = research_dir / pkg["symlink"]
                self.assertTrue(sym.exists(), f"missing symlink {sym}")
                resolved_target = (sym.parent / pkg["target"]).resolve()
                self.assertTrue(resolved_target.exists(), f"missing target {resolved_target}")
                for doc_rel in pkg["doc_paths"]:
                    self.assertTrue((research_dir / doc_rel).exists(), f"missing doc {doc_rel}")

            for book_name, binding in data["book_oss_bindings"].items():
                self.assertTrue(
                    (research_dir / binding["content_path"]).exists(),
                    f"missing content_path for {book_name}",
                )
                for pkg in binding["oss_packages"]:
                    local_path = research_dir / pkg["local_path"]
                    self.assertTrue(local_path.exists(), f"missing {local_path}")
                    central_target = (local_path.parent / pkg["central_path"]).resolve()
                    self.assertTrue(central_target.exists(), f"missing {central_target}")
                    for doc_rel in pkg["doc_paths"]:
                        self.assertTrue((research_dir / doc_rel).exists(), f"missing {doc_rel}")


if HAS_HYPOTHESIS:
    _SAFE_NAME_CHARS = string.ascii_letters + string.digits + " _-한글테스트"
    _PKG_STRATEGY = st.fixed_dictionaries(
        {
            "slug": st.text(alphabet=string.ascii_lowercase + string.digits + "-", min_size=1, max_size=16),
            "extracted_files_count": st.integers(min_value=0, max_value=500_000),
            "extracted_bytes": st.integers(min_value=0, max_value=5 * GIB_BYTES),
        }
    )
    _KATA_NAME_STRATEGY = st.text(alphabet=_SAFE_NAME_CHARS, min_size=1, max_size=24).filter(
        lambda s: s.strip() not in ("", ".", "..") and "/" not in s and "\x00" not in s
    )
    _CODE_TEXT_STRATEGY = st.text(
        alphabet=string.printable + "한글테스트",
        min_size=0,
        max_size=120,
    ).filter(lambda s: "\r" not in s)
    _CLI_ARG_STRATEGY = st.text(
        alphabet=string.ascii_letters + string.digits + " -_[]()한글",
        min_size=0,
        max_size=24,
    )
    _QUERY_STRATEGY = st.text(
        alphabet=string.ascii_letters + string.digits + " -_[]()*?+^$한글@",
        min_size=0,
        max_size=24,
    )


class TestProperties(unittest.TestCase):
    """저장소 인덱스 보존 법칙 및 스크립트 멱등성 프로퍼티 기반 테스트 (Hypothesis + stdlib 이중 호환)."""

    if HAS_HYPOTHESIS:

        @settings(
            max_examples=HYPOTHESIS_TRIALS,
            deadline=None,
            database=None,
            suppress_health_check=[HealthCheck.too_slow],
        )
        @given(
            left=st.lists(_PKG_STRATEGY, min_size=0, max_size=20),
            right=st.lists(_PKG_STRATEGY, min_size=0, max_size=20),
        )
        def test_property_index_aggregation_conservation_and_idempotency(
            self,
            left: list[dict[str, int | str]],
            right: list[dict[str, int | str]],
        ) -> None:
            _assert_index_aggregation_invariant(left, right)

        @settings(
            max_examples=25,
            deadline=None,
            database=None,
            suppress_health_check=[HealthCheck.too_slow],
        )
        @given(
            dir_name=_KATA_NAME_STRATEGY,
            orig_main=_CODE_TEXT_STRATEGY,
            mutated_main=_CODE_TEXT_STRATEGY,
            orig_test=_CODE_TEXT_STRATEGY,
            mutated_test=_CODE_TEXT_STRATEGY,
            make_readonly=st.booleans(),
            use_recursive=st.booleans(),
        )
        def test_property_reset_sh_idempotent_under_mutations(
            self,
            dir_name: str,
            orig_main: str,
            mutated_main: str,
            orig_test: str,
            mutated_test: str,
            make_readonly: bool,
            use_recursive: bool,
        ) -> None:
            _assert_reset_idempotent_case(
                FREERIDE_ROOT / "architecture" / "scripts" / "reset.sh",
                dir_name,
                orig_main,
                mutated_main,
                orig_test,
                mutated_test,
                make_readonly,
                use_recursive,
            )

        @settings(
            max_examples=25,
            deadline=None,
            database=None,
            suppress_health_check=[HealthCheck.too_slow],
        )
        @given(
            exit_code=st.integers(min_value=0, max_value=125),
            cli_args=st.lists(_CLI_ARG_STRATEGY, min_size=0, max_size=5),
        )
        def test_property_run_sh_preserves_exit_code_and_args(
            self,
            exit_code: int,
            cli_args: list[str],
        ) -> None:
            _assert_run_python_idempotent_case(
                FREERIDE_ROOT / "architecture" / "scripts" / "run.sh",
                exit_code,
                cli_args,
            )

        @settings(
            max_examples=25,
            deadline=None,
            database=None,
            suppress_health_check=[HealthCheck.too_slow],
        )
        @given(query=_QUERY_STRATEGY)
        def test_property_locate_and_snippets_idempotent_on_arbitrary_queries(
            self,
            query: str,
        ) -> None:
            _assert_query_scripts_idempotent_case(
                FREERIDE_ROOT / "architecture" / "scripts" / "locate.sh",
                FREERIDE_ROOT / "architecture" / "scripts" / "snippets.sh",
                query,
            )

    else:  # pragma: no cover - stdlib unittest fallback

        def test_property_index_aggregation_conservation_and_idempotency(self) -> None:
            rng = random.Random(20261211)
            for _ in range(FALLBACK_TRIALS):
                left = [
                    {
                        "slug": f"l-{i}",
                        "extracted_files_count": rng.randint(0, 500_000),
                        "extracted_bytes": rng.randint(0, 5 * GIB_BYTES),
                    }
                    for i in range(rng.randint(0, 20))
                ]
                right = [
                    {
                        "slug": f"r-{i}",
                        "extracted_files_count": rng.randint(0, 500_000),
                        "extracted_bytes": rng.randint(0, 5 * GIB_BYTES),
                    }
                    for i in range(rng.randint(0, 20))
                ]
                _assert_index_aggregation_invariant(left, right)

        def test_property_reset_sh_idempotent_under_mutations(self) -> None:
            rng = random.Random(20261212)
            alphabet = list(string.ascii_letters + string.digits + " _-한글")
            reset_sh = FREERIDE_ROOT / "architecture" / "scripts" / "reset.sh"

            # 10 direct single-kata runs + 5 recursive batches x 18 katas = 100 mutated katas
            for i in range(10):
                prefix = rng.choice(["", " ", "-", "도서 "])
                core = "".join(rng.choice(alphabet) for _ in range(rng.randint(2, 12)))
                dir_name = f"{prefix}{core}_{i}"
                _assert_reset_idempotent_case(
                    reset_sh,
                    dir_name,
                    f"orig_main_{i} 한글\n",
                    f"mutated_main_{rng.randint(0, 9999)}\n",
                    f"orig_test_{i}\n",
                    f"mutated_test_{rng.randint(0, 9999)}\n",
                    rng.choice([False, True]),
                    False,
                )

            for batch in range(5):
                with (
                    tempfile.TemporaryDirectory() as ws_str,
                    tempfile.TemporaryDirectory() as tmp_str,
                ):
                    ws = pathlib.Path(ws_str)
                    tmpdir = pathlib.Path(tmp_str)
                    env = make_clean_env(tmpdir)
                    expected: list[tuple[pathlib.Path, str, str]] = []
                    for j in range(18):
                        idx = batch * 18 + j
                        prefix = rng.choice(["", " ", "-", "도서 "])
                        core = "".join(rng.choice(alphabet) for _ in range(rng.randint(2, 10)))
                        kata = ws / "practice" / f"{prefix}{core}_{idx}"
                        skel = kata / ".skeleton"
                        skel.mkdir(parents=True)
                        om = f"orig_main_{idx} 한글\n"
                        ot = f"orig_test_{idx}\n"
                        (skel / "main.py").write_text(om, encoding="utf-8")
                        (skel / "test.py").write_text(ot, encoding="utf-8")
                        (kata / "main.py").write_text(f"mut_{rng.randint(0, 9999)}\n", encoding="utf-8")
                        (kata / "test.py").write_text(f"mut_{rng.randint(0, 9999)}\n", encoding="utf-8")
                        if rng.choice([False, True]):
                            os.chmod(kata / "main.py", 0o444)
                        expected.append((kata, om, ot))

                    r1 = run_cmd([str(reset_sh), "practice"], cwd=ws, env=env)
                    r2 = run_cmd([str(reset_sh), "practice"], cwd=ws, env=env)
                    self.assertEqual((r1.returncode, r2.returncode), (0, 0), r1.stderr)
                    self.assertEqual(r1.stdout, r2.stdout)
                    for kata, om, ot in expected:
                        self.assertEqual((kata / "main.py").read_text(encoding="utf-8"), om)
                        self.assertEqual((kata / "test.py").read_text(encoding="utf-8"), ot)
                        self.assertEqual(stat.S_IMODE((kata / "main.py").stat().st_mode), 0o644)
                    self.assertEqual(list(tmpdir.iterdir()), [])

        def test_property_run_sh_preserves_exit_code_and_args(self) -> None:
            rng = random.Random(20261213)
            run_sh = FREERIDE_ROOT / "architecture" / "scripts" / "run.sh"
            tokens = ["", " ", "-v", "--flag", "한글 인자", "[a-z]", "plain123"]
            # 20 Python exit-code & CLI-arg 2x trials + 80 SQL Unicode 2x trials = 100 trials
            for _ in range(20):
                exit_code = rng.randint(0, 125)
                args = [rng.choice(tokens) for _ in range(rng.randint(0, 4))]
                _assert_run_python_idempotent_case(run_sh, exit_code, args)
            with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
                ws = pathlib.Path(ws_str)
                tmpdir = pathlib.Path(tmp_str)
                env = make_clean_env(tmpdir)
                kata = ws / "practice" / "sql 검증"
                kata.mkdir(parents=True)
                for i in range(80):
                    payload = f"SELECT {i}, '{rng.choice(tokens)}';\n"
                    (kata / "main.sql").write_text(payload, encoding="utf-8")
                    r1 = run_cmd([str(run_sh), "sql 검증"], cwd=ws, env=env)
                    r2 = run_cmd([str(run_sh), "sql 검증"], cwd=ws, env=env)
                    self.assertEqual((r1.returncode, r2.returncode), (0, 0))
                    self.assertEqual(r1.stdout, payload)
                    self.assertEqual(r1.stdout, r2.stdout)
                self.assertEqual(list(tmpdir.iterdir()), [])

        def test_property_locate_and_snippets_idempotent_on_arbitrary_queries(self) -> None:
            rng = random.Random(20261214)
            locate_sh = FREERIDE_ROOT / "architecture" / "scripts" / "locate.sh"
            snippets_sh = FREERIDE_ROOT / "architecture" / "scripts" / "snippets.sh"
            chars = list(string.ascii_letters + " -_[]()*?+^$한글@")
            with tempfile.TemporaryDirectory() as ws_str, tempfile.TemporaryDirectory() as tmp_str:
                ws = pathlib.Path(ws_str)
                tmpdir = pathlib.Path(tmp_str)
                env = make_clean_env(tmpdir, hide_doctree=True)
                (ws / "practice" / "도서 A").mkdir(parents=True)
                (ws / "content_data" / "도서 A").mkdir(parents=True)
                (ws / "tips").mkdir(parents=True)
                (ws / "practice" / "도서 A" / "main.py").write_text(
                    "# @snippet demo -flag [x]\n",
                    encoding="utf-8",
                )
                (ws / "content_data" / "도서 A" / "page.txt").write_text(
                    "본문 -flag [x] 유니코드\n",
                    encoding="utf-8",
                )
                (ws / "tips" / "snippets.md").write_text(
                    "@snippet -flag [x]\n",
                    encoding="utf-8",
                )
                before_files = sorted(str(p.relative_to(ws)) for p in ws.rglob("*"))
                for _ in range(FALLBACK_TRIALS):
                    query = "".join(rng.choice(chars) for _ in range(rng.randint(0, 14)))
                    for script in (locate_sh, snippets_sh):
                        r1 = run_cmd([str(script), query], cwd=ws, env=env)
                        r2 = run_cmd([str(script), query], cwd=ws, env=env)
                        self.assertEqual((r1.returncode, r2.returncode), (0, 0), r1.stderr)
                        self.assertEqual(r1.stdout, r2.stdout)
                after_files = sorted(str(p.relative_to(ws)) for p in ws.rglob("*"))
                self.assertEqual(before_files, after_files)
                self.assertEqual(list(tmpdir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
