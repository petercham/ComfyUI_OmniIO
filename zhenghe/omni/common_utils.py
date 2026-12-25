#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# omni/common_utils.py - 保持纯净
"""
Omni Common Utilities v1.0 (通用工具集合)
- [CORE] Hasher: 安全哈希生成工具（支持 xxhash/SHA256）
- [CORE] clean_nulls: 递归清洗无效数据（None, False, 0, "", [], {}）

设计原则:
1. 完全业务无关
2. 零外部硬依赖
3. 纯 Python 实现
4. 生产就绪
"""

import json
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    import xxhash
    _XXH_AVAILABLE = True
except ImportError:
    _XXH_AVAILABLE = False

# ============================================================================
# 0. 内部哈希工具
# ============================================================================

class Hasher:
    @staticmethod
    def build_safe_hash(*args: Any) -> str:
        try:
            normalized_parts = []
            for arg in args:
                if isinstance(arg, (str, int, float, bool, bytes, type(None))):
                    normalized_parts.append(str(arg))
                elif isinstance(arg, (list, tuple)):
                    normalized_parts.append(json.dumps([str(x) for x in arg], sort_keys=True))
                elif isinstance(arg, dict):
                    normalized_parts.append(json.dumps(arg, sort_keys=True, default=str))
                else:
                    normalized_parts.append(str(arg))
            normalized = json.dumps(normalized_parts, sort_keys=True, ensure_ascii=False)
            if _XXH_AVAILABLE:
                return xxhash.xxh64(normalized.encode()).hexdigest()
            import hashlib
            return hashlib.sha256(normalized.encode()).hexdigest()
        except: return "unknown_hash"

    @staticmethod
    def build_file_hash(file_path: str) -> str:
        try:
            import hashlib
            with open(file_path, 'rb') as f:
                content = f.read()
                if _XXH_AVAILABLE:
                    return xxhash.xxh64(content).hexdigest()
                return hashlib.sha256(content).hexdigest()
        except: return ""

SIMPLE_TYPE = (str, int, float, complex, bool, bytes, type(None))

def clean_nulls(val: Any, exceptions: Optional[List[str]] = None) -> Any:
    """
    [通用工具] 清洗无效数据
    
    清理规则：
    - None -> None
    - False -> None
    - 0 (int/float) -> None
    - "" (empty str) -> None
    - [] -> None
    - {} -> None
    
    :param val: 待清洗的值
    :param exceptions: 白名单键名列表，这些键名对应的值不会被清洗
    """
    if val is None: return None
    
    # 清理 False
    if isinstance(val, bool) and not val: return None 
    
    # 清理 0 (int/float)
    if isinstance(val, (int, float)) and val == 0: return None
    
    # 清理 "" (str)
    if isinstance(val, str) and not val: return None
    
    # 清理空容器
    if isinstance(val, (list, dict)): 
        if not val: return None    
        
    if isinstance(val, SIMPLE_TYPE): return val    
    
    if isinstance(val, list):
        new_list = [clean_nulls(x) for x in val]
        new_list = [x for x in new_list if x is not None]
        return new_list if new_list else None
        
    if isinstance(val, dict):
        new_dict = {}
        for k, v in val.items():
            # 检查白名单
            if exceptions and k in exceptions:
                new_dict[k] = v
                continue
                
            res = clean_nulls(v, exceptions)
            if res is not None:
                new_dict[k] = res
        return new_dict if new_dict else None
    return val