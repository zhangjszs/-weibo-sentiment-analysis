"""
模型监控模块
功能：监控模型性能、收集评估指标、提供健康检查
"""

from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

try:  # POSIX 文件锁；非 POSIX 平台退化为仅进程内锁
    import fcntl
except ImportError:  # pragma: no cover - 非 POSIX 平台
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# NDJSON 日志的进程内锁 + 跨进程文件锁（见 ModelMonitor._locked）。
# 每次追加都在锁内完成「写行 → 必要时压缩」，避免多线程/多进程下
# 交错写坏行、压缩读-改-写丢失刚追加的记录（实测追加+锁 ~26µs/条，
# 仍比旧全量重写快 ~150x）。
_LOG_LOCK = threading.Lock()

# 行数计数摊薄：文件大小长期高于阈值时逐条数行曾烧掉 ~0.75ms/条
# （2026-12-12 冷批剖析）。每进程每路径每 32 次追加才精确数一次，
# 压缩触发延迟 ≤32 行，保留上限语义不变。
_LOG_COUNTDOWN: dict[str, int] = {}
_LOG_COUNT_EVERY = 32


class ModelMonitor:
    """模型监控器"""

    def __init__(self, model_dir: str = None):
        self.model_dir = Path(model_dir) if model_dir else Path(__file__).parent
        self.metrics_dir = self.model_dir / "metrics"
        self.metrics_dir.mkdir(exist_ok=True)
        self.metrics_file = self.metrics_dir / "model_metrics.json"
        self.request_logs_file = self.metrics_dir / "request_logs.json"

        # 确保日志文件存在
        self._ensure_log_files()

    def _ensure_log_files(self):
        """确保日志文件存在

        ``request_logs`` 采用 NDJSON 追加写（每行一条 JSON）：旧实现每条记录
        全量重读+重写 1000 条 JSON 数组，实测单次 ~3.9ms，成为 custom 模式
        每文本的主要 I/O 开销。追加写 ~14μs，读取端 :meth:`_load_request_logs`
        同时兼容旧 JSON 数组与 NDJSON 两种格式。检测到旧格式时先惰性迁移
        （见 :meth:`_migrate_legacy_logs`），避免新追加行与旧数组粘连。
        """
        if not self.metrics_file.exists():
            with open(self.metrics_file, 'w', encoding='utf-8') as f:
                json.dump([], f)
        if not self.request_logs_file.exists():
            self.request_logs_file.touch()
        self._migrate_legacy_logs()

    @contextmanager
    def _locked(self):
        """跨进程独占锁（POSIX flock）；无 fcntl 时仅靠进程内锁。"""
        if fcntl is None:
            yield
            return
        lock_path = f"{self.request_logs_file}.lock"
        handle = open(lock_path, "a+", encoding="utf-8")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(handle, fcntl.LOCK_UN)
            finally:
                handle.close()

    def _migrate_legacy_logs(self):
        """旧 JSON 数组格式 → NDJSON 的一次性惰性迁移。

        若直接在旧数组文件尾追加 NDJSON 行，新行会与 ``]`` 粘连且旧条目
        逐行不可解析（实测读回 0 条）。故构造时先检查首字节，确为旧格式
        时在锁内整体重写为 NDJSON；检查仅读首个非空白字节，开销可忽略。
        """
        with _LOG_LOCK, self._locked():
            self._migrate_legacy_logs_locked()

    def _migrate_legacy_logs_locked(self):
        try:
            with open(self.request_logs_file, 'rb') as f:
                head = f.read(64).lstrip()
        except OSError:
            return
        if not head.startswith(b"["):
            return
        logs = self._load_request_logs()[-self.REQUEST_LOG_KEEP:]
        self._rewrite_logs(logs)

    def _rewrite_logs(self, logs: list[dict]):
        """原子重写日志文件为 NDJSON（调用方须持有锁）。临时名带 pid+线程 id
        防止多进程/多线程压缩互相覆盖。"""
        temp_path = (
            f"{self.request_logs_file}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            with open(temp_path, 'w', encoding='utf-8') as f:
                for entry in logs:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            os.replace(temp_path, self.request_logs_file)
        finally:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass

    def log_prediction(self, text: str, prediction: str, score: float, latency: float):
        """记录预测请求（NDJSON 追加写，超过保留上限时压缩）

        Args:
            text: 输入文本
            prediction: 预测结果
            score: 预测分数
            latency: 处理延迟（秒）
        """
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "text": text[:100],  # 只记录前100个字符
            "prediction": prediction,
            "score": score,
            "latency": latency,
        }

        try:
            with _LOG_LOCK, self._locked():
                # 运行期出现的旧格式文件同样先迁移（首字节检查，开销可忽略）
                self._migrate_legacy_logs_locked()
                with open(self.request_logs_file, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

                # 惰性压缩：行数超过保留上限的 1.5 倍时一次性截断到上限，
                # 把重写成本摊薄到每 ~500 条记录一次（平均 <1% 开销）。
                # 行数统计摊薄为每 _LOG_COUNT_EVERY 次追加一次（见模块说明）。
                key = str(self.request_logs_file)
                left = _LOG_COUNTDOWN.get(key, 0) - 1
                if left <= 0:
                    if self._count_request_log_lines() > self.REQUEST_LOG_KEEP * 1.5:
                        self._compact_request_logs_locked()
                    _LOG_COUNTDOWN[key] = _LOG_COUNT_EVERY
                else:
                    _LOG_COUNTDOWN[key] = left
        except Exception as e:
            logger.error(f"记录预测请求失败: {e}")

    REQUEST_LOG_KEEP = 1000

    def _count_request_log_lines(self) -> int:
        try:
            with open(self.request_logs_file, 'rb') as f:
                return sum(1 for _ in f)
        except OSError:
            return 0

    def _load_request_logs(self) -> list[dict]:
        """读取请求日志，兼容旧 JSON 数组格式与 NDJSON 格式。"""
        try:
            with open(self.request_logs_file, encoding='utf-8') as f:
                content = f.read()
        except OSError:
            return []
        if not content.strip():
            return []
        try:
            data = json.loads(content)
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
        logs = []
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                logs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return logs

    def _compact_request_logs_locked(self):
        """把请求日志截断到最近 REQUEST_LOG_KEEP 条（调用方须持有锁）。"""
        try:
            logs = self._load_request_logs()[-self.REQUEST_LOG_KEEP:]
            self._rewrite_logs(logs)
        except Exception as e:
            logger.error(f"压缩请求日志失败: {e}")

    def _compact_request_logs(self):
        with _LOG_LOCK, self._locked():
            self._compact_request_logs_locked()

    def _save_metrics(self, metrics: dict[str, float]):
        """保存评估指标"""
        try:
            with open(self.metrics_file, encoding='utf-8') as f:
                history = json.load(f)

            history.append(metrics)
            # 只保留最近50条记录
            history = history[-50:]

            with open(self.metrics_file, 'w', encoding='utf-8') as f:
                json.dump(history, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存评估指标失败: {e}")

    def get_metrics_history(self) -> list[dict]:
        """获取评估指标历史

        Returns:
            list: 评估指标历史记录
        """
        try:
            with open(self.metrics_file, encoding='utf-8') as f:
                history = json.load(f)
            return history
        except Exception as e:
            logger.error(f"读取评估指标历史失败: {e}")
            return []

    def get_request_stats(self) -> dict[str, any]:
        """获取请求统计信息

        Returns:
            dict: 请求统计信息
        """
        try:
            logs = self._load_request_logs()

            if not logs:
                return {
                    "total_requests": 0,
                    "average_latency": 0,
                    "predictions": {},
                    "recent_requests": []
                }

            # 计算统计信息
            total_requests = len(logs)
            average_latency = sum(log.get("latency", 0) for log in logs) / total_requests

            # 预测分布
            predictions = {}
            for log in logs:
                pred = log.get("prediction", "unknown")
                predictions[pred] = predictions.get(pred, 0) + 1

            # 最近10条请求
            recent_requests = logs[-10:]

            return {
                "total_requests": total_requests,
                "average_latency": average_latency,
                "predictions": predictions,
                "recent_requests": recent_requests
            }
        except Exception as e:
            logger.error(f"获取请求统计信息失败: {e}")
            return {}

    def check_model_health(self) -> dict[str, any]:
        """检查模型健康状态

        Returns:
            dict: 健康状态信息
        """
        health_status = {
            "status": "healthy",
            "timestamp": datetime.now().isoformat(),
            "metrics": {},
            "issues": []
        }

        # 检查评估指标
        metrics_history = self.get_metrics_history()
        if metrics_history:
            recent_metrics = metrics_history[-1]
            health_status["metrics"] = recent_metrics

            # 检查性能是否下降
            if len(metrics_history) >= 2:
                previous_metrics = metrics_history[-2]
                f1_current = recent_metrics.get("f1_macro", 0)
                f1_previous = previous_metrics.get("f1_macro", 0)

                if f1_current < f1_previous * 0.9:
                    health_status["issues"].append("模型性能下降超过10%")
                    health_status["status"] = "degraded"
        else:
            health_status["issues"].append("缺少评估指标")
            health_status["status"] = "unknown"

        # 检查请求统计
        request_stats = self.get_request_stats()
        if request_stats.get("total_requests", 0) > 0:
            avg_latency = request_stats.get("average_latency", 0)
            if avg_latency > 1.0:
                health_status["issues"].append("平均响应时间超过1秒")
                health_status["status"] = "degraded"

        return health_status

