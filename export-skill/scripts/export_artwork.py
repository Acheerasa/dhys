#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility entry point; the formal self-contained entry is ../export_artwork.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_root_entry():
    root = Path(__file__).resolve().parents[1] / "export_artwork.py"
    spec = importlib.util.spec_from_file_location("_figure_export_root", root)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载正式入口: {root}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    raise SystemExit(_load_root_entry().main())
