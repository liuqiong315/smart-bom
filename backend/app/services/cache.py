"""
缓存服务模块
"""

from typing import Optional, Any
from functools import lru_cache
import time
from collections import OrderedDict


class LRUCache:
    """简单的LRU缓存实现"""
    
    def __init__(self, capacity: int = 100, ttl: int = 3600):
        """初始化缓存
        
        Args:
            capacity: 缓存容量
            ttl: 缓存过期时间（秒）
        """
        self.capacity = capacity
        self.ttl = ttl
        self.cache = OrderedDict()
        self.expiry = {}
    
    def get(self, key: str) -> Optional[Any]:
        """获取缓存值"""
        if key not in self.cache:
            return None
        
        # 检查是否过期
        if time.time() > self.expiry[key]:
            del self.cache[key]
            del self.expiry[key]
            return None
        
        # 更新访问顺序
        value = self.cache.pop(key)
        self.cache[key] = value
        return value
    
    def set(self, key: str, value: Any) -> None:
        """设置缓存值"""
        if key in self.cache:
            del self.cache[key]
        elif len(self.cache) >= self.capacity:
            # 移除最久未使用的项
            oldest_key = next(iter(self.cache))
            del self.cache[oldest_key]
            del self.expiry[oldest_key]
        
        self.cache[key] = value
        self.expiry[key] = time.time() + self.ttl
    
    def delete(self, key: str) -> None:
        """删除缓存值"""
        if key in self.cache:
            del self.cache[key]
            del self.expiry[key]
    
    def clear(self) -> None:
        """清空缓存"""
        self.cache.clear()
        self.expiry.clear()


# 全局缓存实例
material_cache = LRUCache(capacity=500, ttl=3600)  # 材料价格缓存
config_cache = LRUCache(capacity=100, ttl=7200)  # 配置缓存
file_cache = LRUCache(capacity=100, ttl=1800)  # 文件处理缓存


# 装饰器：缓存函数结果
def cache_result(cache_instance, key_prefix="", ttl=None):
    """缓存函数结果的装饰器"""
    def decorator(func):
        def wrapper(*args, **kwargs):
            # 生成缓存键
            key_parts = [key_prefix]
            for arg in args:
                if isinstance(arg, (str, int, float, bool)):
                    key_parts.append(str(arg))
            for k, v in sorted(kwargs.items()):
                if isinstance(v, (str, int, float, bool)):
                    key_parts.append(f"{k}={v}")
            cache_key = "_".join(key_parts)
            
            # 尝试从缓存获取
            cached_result = cache_instance.get(cache_key)
            if cached_result is not None:
                return cached_result
            
            # 执行函数
            result = func(*args, **kwargs)
            
            # 存入缓存
            cache_instance.set(cache_key, result)
            
            return result
        return wrapper
    return decorator


# 装饰器：异步缓存
def async_cache_result(cache_instance, key_prefix="", ttl=None):
    """缓存异步函数结果的装饰器"""
    def decorator(func):
        async def wrapper(*args, **kwargs):
            # 生成缓存键
            key_parts = [key_prefix]
            for arg in args:
                if isinstance(arg, (str, int, float, bool)):
                    key_parts.append(str(arg))
            for k, v in sorted(kwargs.items()):
                if isinstance(v, (str, int, float, bool)):
                    key_parts.append(f"{k}={v}")
            cache_key = "_".join(key_parts)
            
            # 尝试从缓存获取
            cached_result = cache_instance.get(cache_key)
            if cached_result is not None:
                return cached_result
            
            # 执行异步函数
            result = await func(*args, **kwargs)
            
            # 存入缓存
            cache_instance.set(cache_key, result)
            
            return result
        return wrapper
    return decorator