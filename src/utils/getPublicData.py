import logging
import os
import re

from config.settings import Config
from repositories.article_repository import ArticleRepository
from repositories.comment_repository import CommentRepository
from repositories.user_repository import UserRepository

from .cache import cache_result

logger = logging.getLogger(__name__)


def _article_repo() -> ArticleRepository:
    return ArticleRepository()


def _comment_repo() -> CommentRepository:
    return CommentRepository()


def _user_repo() -> UserRepository:
    return UserRepository()


@cache_result(timeout=600, use_file_cache=True)  # 缓存10分钟，使用文件缓存
def getAllData():
    """获取所有文章数据 - 使用 Repository"""
    try:
        articles, _ = _article_repo().find_with_filter(limit=10000, offset=0)
        # 兼容旧返回格式：列表的列表
        return [
            [
                a["id"], a["likeNum"], a["commentsLen"], a["reposts_count"],
                a["region"], a["content"], a["contentLen"], a["created_at"],
                a["type"], a["detailUrl"], a["authorAvatar"], a["authorName"],
                a["authorDetail"], a["isVip"]
            ]
            for a in articles
        ]
    except Exception as e:
        logger.error(f"获取文章数据失败: {e}")
        return []


@cache_result(timeout=1800, use_file_cache=True)  # 缓存30分钟，词频数据变化较少
def getAllCiPingTotal():
    """获取词频统计数据"""
    data = []
    try:
        csv_path = os.path.join(
            Config.MODEL_DIR, "comment_1_fenci_qutingyongci_cipin.csv"
        )

        # 读取文件内容
        with open(csv_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue

                # 使用正则表达式提取词频数据
                # 格式：('哈哈', 157)
                match = re.search(r"\(([^,]+),\s*(\d+)\)", line)
                if match:
                    word = match.group(1).strip().strip("'\"")
                    count = int(match.group(2))
                    data.append([word, count])

        logger.info(f"成功读取词频数据，共 {len(data)} 个词")
        return data
    except Exception as e:
        logger.error(f"读取词频文件失败: {e}")
        return []


@cache_result(timeout=300, use_file_cache=True)  # 缓存5分钟
def getAllCommentsData():
    """获取所有评论数据 - 使用 Repository"""
    try:
        comments = _comment_repo().get_all_for_export()
        return [
            [
                c["articleId"], c["created_at"], c["like_counts"], c["region"],
                c["content"], c["authorName"], c["authorGender"],
                c["authorAddress"], c["authorAvatar"]
            ]
            for c in comments[:1000]  # 限制返回数量，避免内存溢出
        ]
    except Exception as e:
        logger.error(f"获取评论数据失败: {e}")
        return []


@cache_result(timeout=600)  # 缓存10分钟
def getAllUserData():
    """获取所有用户数据（已脱敏：不含 password 哈希列）"""
    try:
        users = _user_repo().get_all_for_export()
        return [
            [u["id"], u["username"], u["create_time"],
             u["nickname"], u["email"], u["bio"], u["avatar_color"]]
            for u in users
        ]
    except Exception as e:
        logger.error(f"获取用户数据失败: {e}")
        return []


@cache_result(timeout=300)
def getArticleDataFrame():
    """直接返回文章数据（Repository 转 DataFrame 由上层决定）"""
    articles, _ = _article_repo().find_with_filter(limit=10000, offset=0)
    return articles


@cache_result(timeout=300)
def getCommentsDataFrame():
    """直接返回评论数据"""
    comments = _comment_repo().get_all_for_export()
    return comments[:1000]


if __name__ == "__main__":
    print(getAllCiPingTotal())
