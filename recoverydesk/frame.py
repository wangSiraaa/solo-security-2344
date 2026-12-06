"""The deterministic on-screen frame a recovered terminal actually renders.

A frame is the *real display payload* rebuilt only from published public
numbers and the signed shift commitment.  It is never an empty image and its
numbers are never invented by the recovery side: every row is derived from a
public release value or from the public cells of one published table slice.

The terminal installs the frame as a file under its own root and reads that
file back before showing it, so recovery is proven from *installed files*.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, List, Sequence, Tuple

from .canon import canonical_bytes, sha256_hex

FRAME_MAGIC = "RECFRA/1"
# A fixed-width-ish screen keeps payload sizes realistic and deterministic.
BAR_WIDTH = 24


@dataclass(frozen=True)
class PanelFrame:
    terminal_id: str
    shift_id: str
    period: int
    title: str
    exhibit_id: str
    lineage: str
    value: int
    # The exhibit's supporting slots (period, slot_id); direct releases carry
    # their single query slots even though they have no per-cell rows.
    slots: Tuple[Tuple[int, str], ...]
    # (period, slot_id, public_cell_value) for every cell this panel shows.
    cells: Tuple[Tuple[int, str, int], ...]
    screen_rows: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "magic": FRAME_MAGIC,
            "terminal_id": self.terminal_id,
            "shift_id": self.shift_id,
            "period": self.period,
            "title": self.title,
            "exhibit_id": self.exhibit_id,
            "lineage": self.lineage,
            "value": self.value,
            "slots": [list(s) for s in self.slots],
            "cells": [list(c) for c in self.cells],
            "screen_rows": list(self.screen_rows),
        }

    def encode(self) -> bytes:
        return FRAME_MAGIC.encode("ascii") + b"\n" + canonical_bytes(self.to_dict()) + b"\n"

    @classmethod
    def decode(cls, raw: bytes) -> "PanelFrame":
        try:
            head, body = raw.split(b"\n", 1)
        except ValueError as exc:
            raise FrameError("frame is not a RECFRA/1 payload") from exc
        if head.decode("ascii", errors="replace") != FRAME_MAGIC:
            raise FrameError("unknown frame magic")
        data = json.loads(body.rstrip(b"\n").decode("utf-8"))
        if data.get("magic") != FRAME_MAGIC:
            raise FrameError("frame magic mismatch")
        return cls(
            terminal_id=data["terminal_id"],
            shift_id=data["shift_id"],
            period=int(data["period"]),
            title=data["title"],
            exhibit_id=data["exhibit_id"],
            lineage=data["lineage"],
            value=int(data["value"]),
            slots=tuple((int(p), str(s)) for p, s in data.get("slots", ())),
            cells=tuple((int(p), str(s), int(v)) for p, s, v in data["cells"]),
            screen_rows=tuple(data["screen_rows"]),
        )

    def hash(self) -> str:
        return sha256_hex(self.encode())

    def screen_text(self) -> str:
        return "\n".join(self.screen_rows)


class FrameError(ValueError):
    pass


def _bar(value: int) -> str:
    """A deterministic bar chart of a *public* cell value (rendering only)."""
    if value <= 0:
        return "·" * BAR_WIDTH
    length = max(1, min(BAR_WIDTH, int(value)))
    return "█" * length + "·" * (BAR_WIDTH - length)


def render_frame(
    *,
    terminal_id: str,
    shift_id: str,
    period: int,
    title: str,
    exhibit_id: str,
    lineage: str,
    value: int,
    slots: Iterable[Tuple[int, str]] = (),
    cells: Iterable[Tuple[int, str, int]] = (),
) -> PanelFrame:
    """Build a non-empty frame from genuine public values.

    The caller has already verified that *value* equals the signed commitment
    and that *cells* sum to *value*.  Nothing here draws random numbers.
    """
    slot_list = tuple((int(p), str(s)) for p, s in slots)
    cell_list = tuple((int(p), str(s), int(v)) for p, s, v in cells)
    rows: List[str] = [
        "=" * 40,
        f"分馆恢复屏 | {title}",
        f"终端 {terminal_id} | 当班 {shift_id} | 期次 P{period}",
        "-" * 40,
        f"展板公开值 VALUE = {value}",
        f"出版依据 LINEAGE = {lineage[:16]}",
        f"展品 EXHIBIT = {exhibit_id[:24]}",
    ]
    if cell_list:
        rows.append("切片单元格 (period:slot = public):")
        for p, slot, cell_value in cell_list:
            rows.append(f"  P{p}:{slot:<14} {cell_value:>4d}  {_bar(cell_value)}")
    else:
        rows.append(f"当班授权图值 (direct): {value}  {_bar(value)}")
    rows.append("-" * 40)
    rows.append("RECOVERED FROM INSTALLED FILES · 总馆已确认发布")
    rows.append("=" * 40)
    if not rows or not any(r.strip() for r in rows):
        raise FrameError("refusing to render an empty panel")
    return PanelFrame(
        terminal_id=terminal_id,
        shift_id=shift_id,
        period=period,
        title=title,
        exhibit_id=exhibit_id,
        lineage=lineage,
        value=int(value),
        slots=slot_list,
        cells=cell_list,
        screen_rows=tuple(rows),
    )
