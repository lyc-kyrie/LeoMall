# -*- coding: utf-8 -*-
"""轻量进程内指标（Prometheus 文本格式）

不引入额外依赖：只维护计数器与少量 gauge 快照，供 /metrics 暴露。
标签基数受控（工具名、模型名、结果等有限枚举），不把 session/buyer 放标签。
"""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Iterable


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}

    @staticmethod
    def _labels(labels: dict[str, str]) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((str(k), str(v)) for k, v in labels.items()))

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        if value <= 0:
            return
        key = (name, self._labels(labels))
        with self._lock:
            self._counters[key] += value

    def set_gauge(self, name: str, value: float, **labels: str) -> None:
        key = (name, self._labels(labels))
        with self._lock:
            self._gauges[key] = float(value)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            result = {name: value for (name, _), value in self._counters.items()}
            result.update({name: value for (name, _), value in self._gauges.items()})
            return result

    def render(self) -> Iterable[str]:
        with self._lock:
            counters = sorted(self._counters.items())
            gauges = sorted(self._gauges.items())

        def fmt(labels: tuple[tuple[str, str], ...]) -> str:
            if not labels:
                return ""
            body = ",".join(f'{k}="{v}"' for k, v in labels)
            return "{" + body + "}"

        emitted_help: set[str] = set()
        for (name, labels), value in counters:
            if name not in emitted_help:
                emitted_help.add(name)
                yield f"# TYPE {name} counter"
            yield f"{name}{fmt(labels)} {value:g}"
        for (name, labels), value in gauges:
            if name not in emitted_help:
                emitted_help.add(name)
                yield f"# TYPE {name} gauge"
            yield f"{name}{fmt(labels)} {value:g}"


metrics = Metrics()