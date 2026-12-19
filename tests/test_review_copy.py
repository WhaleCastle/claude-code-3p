"""review-copy: the folder 3p passes to PAL as the reviewers' working_directory (their folder sandbox)."""
import os
import stat
import subprocess
import sys
from pathlib import Path

RUN = "x-20260603-1430"


def run_3p(script_path: Path, cwd: Path, *args, env=None):
    return subprocess.run([sys.executable, str(script_path), *args], capture_output=True, text=True, cwd=cwd,
                          env=env)


def write(repo: Path, **files):
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


def private_tmp(tmp_path: Path) -> dict:
    t = tmp_path / "tmpdir"
    t.mkdir()
    return dict(os.environ, TMPDIR=str(t))


def make_copy(script_path, repo, env):
    r = run_3p(script_path, repo, "review-copy", RUN, env=env)
    assert r.returncode == 0, r.stderr
    return Path(r.stdout.strip())


def test_copy_holds_the_code_and_nothing_git_keeps_out(script_path, tmp_git_repo, tmp_path):
    repo = tmp_git_repo / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    write(repo, **{".gitignore": "cowork/\nlocal/\n.secrets/\nstate/\n", "src/a.py": "a = 1\n",
                   "README.md": "readme", "new_untracked.py": "b = 2\n",
                   "cowork/REPORT.md": "private notes", "local/out.txt": "raw output",
                   ".secrets/token": "t", "state/db.sqlite": "messages", ".env": "SECRET=1",
                   "conf/prod.pem": "key"})
    subprocess.run(["git", "add", ".gitignore", "src/a.py", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "-m", "i"], cwd=repo, check=True)
    (repo / "src" / "a.py").write_text("a = 3  # uncommitted edit\n")
    env = private_tmp(tmp_path)
    assert run_3p(script_path, repo, "init", "x", "20260603-1430", env=env).returncode == 0
    dest = make_copy(script_path, repo, env)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    assert files == [".gitignore", "README.md", "new_untracked.py", "src/a.py"]
    assert (dest / "src" / "a.py").read_text() == "a = 3  # uncommitted edit\n"  # the working tree, not HEAD
    assert repo.resolve() not in dest.parents and dest != repo.resolve()  # outside the repository
    assert str(dest).startswith(str((tmp_path / "tmpdir").resolve()))
    assert stat.S_IMODE(dest.parent.stat().st_mode) == 0o700 and stat.S_IMODE(dest.stat().st_mode) == 0o700


def test_copy_is_rebuilt_each_round(script_path, tmp_git_repo, tmp_path):
    write(tmp_git_repo, **{"a.py": "1", "b.py": "2"})
    env = private_tmp(tmp_path)
    run_3p(script_path, tmp_git_repo, "init", "x", "20260603-1430", env=env)
    first = make_copy(script_path, tmp_git_repo, env)
    (tmp_git_repo / "b.py").unlink()
    (tmp_git_repo / "a.py").write_text("changed")
    second = make_copy(script_path, tmp_git_repo, env)
    assert first == second
    assert (second / "a.py").read_text() == "changed" and not (second / "b.py").exists()


def test_symlinks_are_not_followed(script_path, tmp_git_repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("not code")
    write(tmp_git_repo, **{"a.py": "1"})
    (tmp_git_repo / "link.txt").symlink_to(outside)
    env = private_tmp(tmp_path)
    run_3p(script_path, tmp_git_repo, "init", "x", "20260603-1430", env=env)
    dest = make_copy(script_path, tmp_git_repo, env)
    assert (dest / "a.py").exists() and not (dest / "link.txt").exists()


def test_clean_removes_the_copy(script_path, tmp_git_repo, tmp_path):
    write(tmp_git_repo, **{"a.py": "1"})
    env = private_tmp(tmp_path)
    run_3p(script_path, tmp_git_repo, "init", "x", "20260603-1430", env=env)
    dest = make_copy(script_path, tmp_git_repo, env)
    assert run_3p(script_path, tmp_git_repo, "clean", RUN, env=env).returncode == 0
    assert not dest.exists()


def test_two_repositories_get_different_copies(script_path, tmp_path):
    env = private_tmp(tmp_path)
    dests = []
    for name in ("one", "two"):
        repo = tmp_path / name
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        write(repo, **{f"{name}.py": name})
        run_3p(script_path, repo, "init", "x", "20260603-1430", env=env)
        dests.append(make_copy(script_path, repo, env))
    assert dests[0] != dests[1] and (dests[0] / "one.py").exists() and not (dests[0] / "two.py").exists()


def test_outside_a_git_checkout_no_copy_is_made(script_path, tmp_non_git, tmp_path):
    work = tmp_non_git / "work"
    work.mkdir()
    write(work, **{"notes.md": "x"})
    env = private_tmp(tmp_path)
    assert run_3p(script_path, work, "init", "x", "20260603-1430", "--mode", "think", env=env).returncode == 0
    r = run_3p(script_path, work, "review-copy", RUN, env=env)
    assert r.returncode == 3 and "without working_directory" in r.stderr
    assert not any((tmp_path / "tmpdir").glob("3p-review-*/*"))


def test_a_shared_parent_folder_is_refused(script_path, tmp_git_repo, tmp_path):
    write(tmp_git_repo, **{"a.py": "1"})
    env = private_tmp(tmp_path)
    run_3p(script_path, tmp_git_repo, "init", "x", "20260603-1430", env=env)
    real = tmp_path / "elsewhere"
    real.mkdir()
    (tmp_path / "tmpdir" / f"3p-review-{os.getuid()}").symlink_to(real)  # planted by someone else
    r = run_3p(script_path, tmp_git_repo, "review-copy", RUN, env=env)
    assert r.returncode == 1 and "not a private folder" in r.stderr and not any(real.iterdir())


def test_usage(script_path, tmp_git_repo):
    assert run_3p(script_path, tmp_git_repo, "review-copy").returncode == 2


def test_skill_passes_the_copy_in_both_clink_calls():
    text = (Path(__file__).parent.parent / "SKILL.md").read_text()
    assert "review_dir=$(3PSH review-copy <run-id>)" in text
    assert "cli_name=codex, role=<codex_role>, working_directory=<review_dir>" in text
    assert "cli_name=agy, role=<agy_role>, working_directory=<review_dir>" in text
    assert "Never pass the repository itself" in text
