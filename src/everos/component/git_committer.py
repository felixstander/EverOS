"""Git auto-commit helper for markdown memory files."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from everos.core.observability.logging import get_logger

logger = get_logger(__name__)


async def commit_memory_files(
    paths: list[str],
    *,
    app_id: str,
    project_id: str,
    session_id: str,
    owner_id: str,
    user_name: str,
    timeout_seconds: float = 10.0,
) -> None:
    if not paths:
        return
    unique_paths = sorted(set(paths))
    await asyncio.to_thread(
        _commit_sync,
        unique_paths,
        app_id=app_id,
        project_id=project_id,
        session_id=session_id,
        owner_id=owner_id,
        user_name=user_name,
        timeout_seconds=timeout_seconds,
    )


def _commit_sync(
    paths: list[str],
    *,
    app_id: str,
    project_id: str,
    session_id: str,
    owner_id: str,
    user_name: str,
    timeout_seconds: float,
) -> None:
    try:
        repo_root = _find_git_root(Path(paths[0]))
    except Exception as exc:
        logger.warning("git_commit_no_repo", paths=paths, error=str(exc))
        return

    try:
        rel_paths = [_relative_to_repo(p, repo_root) for p in paths]
    except Exception:
        rel_paths = [Path(p).name for p in paths]

    files_str = ",".join(rel_paths)
    message = (
        f"{app_id},{project_id},{session_id},"
        f"{owner_id},{user_name},自动更新:{files_str}"
    )

    try:
        _git(repo_root, ["add", *paths], timeout_seconds)
        status = _git(repo_root, ["status", "--porcelain"], timeout_seconds)
        if not status.stdout.strip():
            logger.info("git_commit_nothing_to_commit", repo=str(repo_root))
            return
        _git(repo_root, ["commit", "-m", message], timeout_seconds)
        logger.info("git_commit_ok", repo=str(repo_root), message=message)
    except subprocess.CalledProcessError as exc:
        logger.warning(
            "git_commit_failed",
            repo=str(repo_root),
            message=message,
            stderr=exc.stderr,
            stdout=exc.stdout,
        )
    except subprocess.TimeoutExpired:
        logger.warning("git_commit_timeout", repo=str(repo_root), message=message)
    except Exception as exc:
        logger.warning(
            "git_commit_error",
            repo=str(repo_root),
            message=message,
            error=str(exc),
        )


def _find_git_root(path: Path) -> Path:
    p = path.resolve()
    while p != p.parent:
        if (p / ".git").is_dir():
            return p
        p = p.parent
    raise RuntimeError(f"no .git directory found above {path}")


def _relative_to_repo(path: str, repo_root: Path) -> str:
    p = Path(path).resolve()
    r = repo_root.resolve()
    try:
        return str(p.relative_to(r))
    except ValueError:
        return p.name


def _git(
    repo_root: Path, args: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=timeout,
    )
