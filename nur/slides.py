from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Iterator


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class AffineTransform:
    scale_x: float = 1.0
    translate_x: float = 0.0
    scale_y: float = 1.0
    translate_y: float = 0.0

    def child_transform(
        self,
        offset_x: int,
        offset_y: int,
        extent_x: int,
        extent_y: int,
        child_offset_x: int,
        child_offset_y: int,
        child_extent_x: int,
        child_extent_y: int,
    ) -> "AffineTransform":
        inner_scale_x = extent_x / max(1, child_extent_x)
        inner_scale_y = extent_y / max(1, child_extent_y)
        return AffineTransform(
            scale_x=self.scale_x * inner_scale_x,
            translate_x=self.translate_x
            + self.scale_x * (offset_x - child_offset_x * inner_scale_x),
            scale_y=self.scale_y * inner_scale_y,
            translate_y=self.translate_y
            + self.scale_y * (offset_y - child_offset_y * inner_scale_y),
        )

    def apply(self, box: Box) -> Box:
        return Box(
            left=round(box.left * self.scale_x + self.translate_x),
            top=round(box.top * self.scale_y + self.translate_y),
            width=round(box.width * self.scale_x),
            height=round(box.height * self.scale_y),
        )


def _is_group(shape: Any) -> bool:
    shape_type = getattr(shape, "shape_type", None)
    return shape_type is not None and "GROUP" in str(shape_type).upper()


def iter_positioned_shapes(
    shapes: Iterable[Any],
    transform: AffineTransform | None = None,
) -> Iterator[tuple[Any, Box | None]]:
    """Yield shapes with geometry transformed into slide coordinate space."""
    current = transform or AffineTransform()
    for shape in shapes:
        if _is_group(shape):
            group = shape
            try:
                xfrm = group._element.grpSpPr.xfrm
                child_transform = current.child_transform(
                    int(xfrm.off.x),
                    int(xfrm.off.y),
                    int(xfrm.ext.cx),
                    int(xfrm.ext.cy),
                    int(xfrm.chOff.x),
                    int(xfrm.chOff.y),
                    int(xfrm.chExt.cx),
                    int(xfrm.chExt.cy),
                )
            except (AttributeError, TypeError, ValueError):
                child_transform = current
            yield from iter_positioned_shapes(group.shapes, child_transform)
            continue
        geometry = (
            getattr(shape, "left", None),
            getattr(shape, "top", None),
            getattr(shape, "width", None),
            getattr(shape, "height", None),
        )
        if any(value is None for value in geometry):
            yield shape, None
        else:
            yield shape, current.apply(Box(*(int(value) for value in geometry)))
