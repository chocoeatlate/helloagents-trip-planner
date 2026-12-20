"""Unsplash图片服务"""

import requests
import re
from typing import List, Optional
from ..config import get_settings

class UnsplashService:
    """Unsplash图片服务类"""
    
    def __init__(self):
        """初始化服务"""
        settings = get_settings()
        self.access_key = settings.unsplash_access_key
        self.base_url = "https://api.unsplash.com"
    
    def search_photos(self, query: str, per_page: int = 5) -> List[dict]:
        """
        搜索图片
        
        Args:
            query: 搜索关键词
            per_page: 每页数量
            
        Returns:
            图片列表
        """
        if not self.access_key:
            return []
        try:
            url = f"{self.base_url}/search/photos"
            params = {
                "query": query,
                "per_page": per_page,
                "content_filter": "high",
            }
            
            response = requests.get(
                url, params=params, timeout=6,
                headers={"Authorization": f"Client-ID {self.access_key}"},
            )
            response.raise_for_status()
            
            data = response.json()
            results = data.get("results", [])
            
            # 提取图片URL
            photos = []
            for photo in results:
                photos.append({
                    "id": photo.get("id"),
                    "url": photo.get("urls", {}).get("regular"),
                    "thumb": photo.get("urls", {}).get("thumb"),
                    "description": " ".join(filter(None, [
                        photo.get("description"), photo.get("alt_description"),
                        *(tag.get("title") for tag in photo.get("tags") or []),
                    ])),
                    "photographer": photo.get("user", {}).get("name")
                    or photo.get("user", {}).get("username"),
                    "profile_url": photo.get("user", {}).get("links", {}).get("html"),
                    "width": photo.get("width") or 0,
                    "height": photo.get("height") or 0,
                })
            
            return photos
            
        except (requests.RequestException, ValueError):
            return []
    
    def get_matching_photo(self, query: str, names: tuple[str, ...], cities: tuple[str, ...]) -> Optional[dict]:
        """按 Unsplash 提供的文字核对地点，优先完整街景和地标主体。"""
        def normalized(text: str) -> str:
            return re.sub(r"[^\w]+", " ", text.casefold()).strip()

        def includes(text: str, options: tuple[str, ...]) -> bool:
            for option in filter(None, options):
                phrase = normalized(option)
                if phrase and (phrase in text if not phrase.isascii() else f" {phrase} " in f" {text} "):
                    return True
            return False

        candidates = []
        for photo in self.search_photos(query, per_page=12):
            text = normalized(photo.get("description") or "")
            if not photo.get("url") or not photo.get("photographer") or not photo.get("profile_url"):
                continue
            if not includes(text, names) or (cities and not includes(text, cities)):
                continue
            if re.search(r"特写|自拍|菜单|购物小票|close up|selfie|receipt|interior", text):
                continue
            score = int(photo["width"] >= photo["height"])
            score += 2 * bool(re.search(r"全景|夜景|街景|招牌|入口|wide|skyline|panorama|neon|pedestrians", text))
            candidates.append((score, photo))
        return max(candidates, key=lambda entry: entry[0])[1] if candidates else None

    def get_photo_url(self, name: str, city: str = "") -> Optional[str]:
        photo = self.get_matching_photo(f"{city} {name}".strip(), (name,), (city,) if city else ())
        return photo["url"] if photo else None


# 全局服务实例
_unsplash_service = None


def get_unsplash_service() -> UnsplashService:
    """获取Unsplash服务实例(单例模式)"""
    global _unsplash_service
    
    if _unsplash_service is None:
        _unsplash_service = UnsplashService()
    
    return _unsplash_service

