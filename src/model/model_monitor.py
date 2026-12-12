"""
模型监控模块
功能：监控模型性能、收集评估指标、提供健康检查
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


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
        """确保日志文件存在"""
        for file_path in [self.metrics_file, self.request_logs_file]:
            if not file_path.exists():
                with open(file_path, 'w', encoding='utf-8') as f:
                    json.dump([], f)

    def log_prediction(self, text: str, prediction: str, score: float, latency: float):
        """记录预测请求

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
            with open(self.request_logs_file, encoding='utf-8') as f:
                logs = json.load(f)

            logs.append(log_entry)
            # 只保留最近1000条记录
            logs = logs[-1000:]

            with open(self.request_logs_file, 'w', encoding='utf-8') as f:
                json.dump(logs, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"记录预测请求失败: {e}")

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
            with open(self.request_logs_file, encoding='utf-8') as f:
                logs = json.load(f)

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
