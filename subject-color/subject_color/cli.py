"""命令行入口：单图 / 批量目录，JSON 输出到 stdout 或文件。"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config, load_config
from .errors import ConfigError, SubjectColorError
from .logging_utils import setup_logging
from .output import dumps, write_json
from .pipeline import analyze_file

log = logging.getLogger("subject_color.cli")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="subject-color",
        description="照片主体色 / 整图主色调分析（输出 JSON）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("image", nargs="?", help="单张图片路径")
    parser.add_argument("--batch", metavar="DIR", help="批量处理目录")
    parser.add_argument("--recursive", action="store_true", help="批量模式递归子目录")
    parser.add_argument("--out", metavar="FILE", help="输出 JSON 文件（批量时为聚合文件）")
    parser.add_argument("--out-dir", metavar="DIR", help="每张图输出一个 JSON 文件（批量模式）")
    parser.add_argument("--config", metavar="FILE", help="配置文件（YAML/JSON）")
    parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="临时覆盖配置，可重复，例如 --set filters.background.deltae_threshold=12",
    )
    parser.add_argument("--debug-dir", metavar="DIR", help="输出 mask/saliency/overlay/samples 调试图")
    parser.add_argument("--compact", action="store_true", help="紧凑 JSON（默认缩进 2 空格）")
    parser.add_argument("--fail-fast", action="store_true", help="批量模式遇到错误立即停止")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="日志级别")
    parser.add_argument("--log-file", metavar="FILE", help="同时写日志文件")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _batch_files(root: Path, recursive: bool, extensions: set[str]) -> list[Path]:
    iterator = root.rglob("*") if recursive else root.iterdir()
    return sorted(
        path
        for path in iterator
        if path.is_file() and path.suffix.lower() in extensions
    )


def _error_payload(image: str, exc: Exception) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "image": image,
        "error": {
            "type": type(exc).__name__,
            "message": str(exc),
        },
    }


def _safe_stem(relative: Path, index: int) -> str:
    stem = relative.with_suffix("").as_posix().replace("/", "__")
    return f"{index:04d}_{stem}"


def run(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.image and not args.batch:
        parser.error("必须提供图片路径或 --batch 目录")
    if args.image and args.batch:
        parser.error("image 与 --batch 不能同时使用")

    try:
        cfg: Config = load_config(args.config, overrides=args.overrides)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2

    level = args.log_level or str(cfg.get("logging.level"))
    log_file = args.log_file or str(cfg.get("logging.file") or "") or None
    setup_logging(level, log_file, str(cfg.get("logging.format")))

    pretty = not args.compact if args.compact else bool(cfg.get("output.pretty"))
    debug_dir = args.debug_dir or str(cfg.get("output.debug_dir") or "") or None

    started = time.perf_counter()
    if args.image:
        return _run_single(
            Path(args.image),
            cfg=cfg,
            out=args.out,
            out_dir=args.out_dir,
            pretty=pretty,
            debug_dir=debug_dir,
        )

    return _run_batch(
        Path(args.batch),
        cfg=cfg,
        recursive=args.recursive,
        out=args.out,
        out_dir=args.out_dir,
        pretty=pretty,
        debug_dir=debug_dir,
        fail_fast=args.fail_fast,
        started=started,
    )


def _run_single(
    image: Path,
    *,
    cfg: Config,
    out: str | None,
    out_dir: str | None,
    pretty: bool,
    debug_dir: str | None,
) -> int:
    try:
        result = analyze_file(image, cfg=cfg, debug_dir=debug_dir)
    except SubjectColorError as exc:
        log.error("处理失败：%s", exc)
        payload = _error_payload(str(image), exc)
        if out:
            write_json(payload, out, pretty=pretty)
            print(f"错误已写入：{Path(out).expanduser().resolve()}", file=sys.stderr)
        else:
            print(dumps(payload, pretty=pretty))
        return 1
    except Exception as exc:
        log.exception("未预期错误")
        payload = _error_payload(str(image), exc)
        if out:
            write_json(payload, out, pretty=pretty)
        else:
            print(dumps(payload, pretty=pretty))
        return 1

    if out_dir:
        target = Path(out_dir).expanduser() / f"{image.stem}.json"
        write_json(result, target, pretty=pretty)
        print(f"已写入：{target.resolve()}", file=sys.stderr)
    elif out:
        target = write_json(result, out, pretty=pretty)
        print(f"已写入：{target.resolve()}", file=sys.stderr)
    else:
        print(dumps(result, pretty=pretty))
    return 0


def _run_batch(
    root: Path,
    *,
    cfg: Config,
    recursive: bool,
    out: str | None,
    out_dir: str | None,
    pretty: bool,
    debug_dir: str | None,
    fail_fast: bool,
    started: float,
) -> int:
    root = root.expanduser()
    if not root.is_dir():
        payload = _error_payload(str(root), ValueError("批量目录不存在或不是目录"))
        if out:
            write_json(payload, out, pretty=pretty)
        else:
            print(dumps(payload, pretty=pretty))
        return 2

    extensions = {str(ext).lower() for ext in cfg.get("output.batch_extensions")}
    files = _batch_files(root, recursive, extensions)
    if not files:
        payload = {
            "schema_version": "1.0",
            "mode": "batch",
            "root": str(root.resolve()),
            "results": [],
            "errors": [],
            "summary": {"total": 0, "ok": 0, "failed": 0, "elapsed_ms": 0.0},
        }
        if out:
            write_json(payload, out, pretty=pretty)
        else:
            print(dumps(payload, pretty=pretty))
        log.warning("目录内没有支持的图片：%s", root)
        return 1

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    out_path = Path(out_dir).expanduser() if out_dir else None
    if out_path:
        out_path.mkdir(parents=True, exist_ok=True)

    for index, path in enumerate(files, start=1):
        log.info("[%d/%d] %s", index, len(files), path)
        try:
            result = analyze_file(path, cfg=cfg, debug_dir=debug_dir)
            results.append(result)
            if out_path:
                relative = path.relative_to(root)
                target = out_path / f"{_safe_stem(relative, index)}.json"
                write_json(result, target, pretty=pretty)
        except SubjectColorError as exc:
            log.error("失败：%s（%s）", path, exc)
            errors.append({"image": str(path), "type": type(exc).__name__, "message": str(exc)})
            if fail_fast:
                break
        except Exception as exc:
            log.exception("未预期错误：%s", path)
            errors.append({"image": str(path), "type": type(exc).__name__, "message": str(exc)})
            if fail_fast:
                break

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    payload = {
        "schema_version": "1.0",
        "mode": "batch",
        "root": str(root.resolve()),
        "results": results,
        "errors": errors,
        "summary": {
            "total": len(files),
            "processed": len(results) + len(errors),
            "ok": len(results),
            "failed": len(errors),
            "elapsed_ms": elapsed_ms,
        },
    }
    if out_path:
        write_json(
            {
                "schema_version": payload["schema_version"],
                "mode": "batch",
                "root": payload["root"],
                "errors": errors,
                "summary": payload["summary"],
            },
            out_path / "_summary.json",
            pretty=pretty,
        )
    if out:
        target = write_json(payload, out, pretty=pretty)
        print(f"聚合结果已写入：{target.resolve()}", file=sys.stderr)
    else:
        print(dumps(payload, pretty=pretty))
    return 0 if not errors else 1
