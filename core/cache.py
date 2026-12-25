# ==========================================
# 区域 3: core/cache - 缓存管理（线程/进程安全）
# 职责：LRUCache、NodeLocalCache、全局缓存访问点
# ==========================================

import os
import threading
from collections import OrderedDict
from typing import TypeVar, Generic, Optional, Tuple

import numpy as np

T = TypeVar("T")

class LRUCache(Generic[T]):
    """线程安全 LRU 缓存"""
    
    def __init__(self, maxsize: int = 128, name: str = "cache"):
        self.maxsize = maxsize
        self.name = name
        self._cache = OrderedDict()
        self._lock = threading.RLock()  # ✅ 可重入锁
        self.stats = {"hits": 0, "misses": 0}

    def get(self, key: str) -> Optional[T]:
        with self._lock:
            if key in self._cache:
                self.stats["hits"] += 1
                self._cache.move_to_end(key)
                return self._cache[key]
            self.stats["misses"] += 1
        return None

    def set(self, key: str, value: T) -> None:
        with self._lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self.maxsize:
                self._cache.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

class NodeLocalCache:
    """
    节点本地缓存（进程级隔离，同一节点内任务共享）
    适用于：GPU 节点单业务串行/并行任务
    不适用于：跨节点分布式（需外部 cache 如 Redis）
    """
    def __init__(self):
        self._caches_by_pid = {}  # pid → {name → LRUCache}

    def get(self, name: str, maxsize: int = 128) -> LRUCache:
        pid = os.getpid()  # ✅ 实时取，支持 fork
        caches = self._caches_by_pid.setdefault(pid, {})
        if name not in caches:
            caches[name] = LRUCache(maxsize=maxsize, name=name)
        return caches[name]

# 全局访问点（进程隔离）
_process_cache = NodeLocalCache()

def get_read_cache() -> LRUCache:
    return _process_cache.get("read_task", maxsize=64)

def get_write_cache() -> LRUCache:
    return _process_cache.get("write_task", maxsize=64)

def get_hifi_cache() -> LRUCache:
    return _process_cache.get("hifi_info", maxsize=128)

def get_path_plan_cache() -> LRUCache:
    return _process_cache.get("path_plan", maxsize=128)

def get_params_cache() -> LRUCache:
    return _process_cache.get("write_params", maxsize=128)

def get_batch_cache() -> LRUCache:
    return _process_cache.get("batch_info", maxsize=32)

def estimate_memory_mb(shape: Tuple[int, ...], dtype: np.dtype) -> float:
    """安全版本"""
    itemsize = dtype.itemsize
    elements = 1
    for dim in shape:
        elements *= dim  # Python int 自动扩容
    return (elements * itemsize) / (1024 ** 2)