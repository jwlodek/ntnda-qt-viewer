"""Qt layouts shared by the viewer's control bars."""

from __future__ import annotations

from typing import cast

from qtpy.QtCore import QPoint, QRect, QSize, Qt
from qtpy.QtWidgets import QLayout, QLayoutItem, QWidget


class _FlowLayout(QLayout):
    """A simple wrapping flow layout for compact control groups."""

    def __init__(
        self,
        parent: QWidget | None = None,
        margin: int = 0,
        hspacing: int = 6,
        vspacing: int = 4,
    ) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._margin = margin
        self._hspacing = hspacing
        self._vspacing = vspacing
        self.setContentsMargins(margin, margin, margin, margin)

    def margin(self) -> int:
        return self._margin

    def horizontalSpacing(self) -> int:
        return self._hspacing

    def verticalSpacing(self) -> int:
        return self._vspacing

    def addWidget(self, widget: QWidget) -> None:
        # Keep QWidget behavior for runtime and support mocks in tests.
        if isinstance(widget, QWidget):
            super().addWidget(widget)
            return

        class _MockItem:
            def __init__(self, obj: object) -> None:
                self._obj = obj

            def sizeHint(self) -> QSize:
                hint: object = getattr(self._obj, "sizeHint", None)
                if callable(hint):
                    return cast(QSize, hint())
                return QSize(100, 24)

            def minimumSize(self) -> QSize:
                minimum: object = getattr(self._obj, "minimumSize", None)
                if callable(minimum):
                    return cast(QSize, minimum())
                return self.sizeHint()

            def setGeometry(self, rect: QRect) -> None:
                setter: object = getattr(self._obj, "setGeometry", None)
                if callable(setter):
                    setter(rect)

            def isEmpty(self) -> bool:  # noqa: N802
                return False

        self._items.append(cast(QLayoutItem, _MockItem(widget)))

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    # Qt expects nullptr when out of range, but PySide6's stub omits Optional.
    def takeAt(self, index: int) -> QLayoutItem | None:  # type: ignore
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def _visible_items(self) -> list[QLayoutItem]:
        # Hidden widgets are "empty" items and take no space.
        return [item for item in self._items if not item.isEmpty()]

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._visible_items():
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._visible_items():
            hint = item.sizeHint()
            next_x = x + hint.width() + self._hspacing
            if next_x - self._hspacing > effective.right() and line_height > 0:
                x = effective.x()
                y += line_height + self._vspacing
                next_x = x + hint.width() + self._hspacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + margins.bottom()
