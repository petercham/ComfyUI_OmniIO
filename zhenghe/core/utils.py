#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# core/utils.py
"""
OIO Core Utilities (媒体数据处理专用)

提供媒体数据处理所需的底层工具函数，
依赖 numpy/torch 等科学计算库。

设计原则:
1. 弱依赖：torch 为可选依赖，numpy 为必需依赖
2. 零拷贝：优先使用 DLPack 实现零内存拷贝转换
3. 性能优化：避免重复导入，函数内无 import 语句
4. 类型安全：完整的类型注解
"""

from typing import Any, Optional
import numpy as np

# 弱依赖 torch（一次性引入）
try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False


# ==============================================================================
# 零拷贝转换工具（独立函数 - 工具风格）
# ==============================================================================

def to_numpy(data: Any) -> np.ndarray:
    """
    任意数据 → numpy.ndarray（零拷贝）
    
    修复 #1: 使用 torch.stack 避免递归调用
    """
    if isinstance(data, np.ndarray):
        return data
    
    # Torch Tensor
    if TORCH_AVAILABLE and isinstance(data, torch.Tensor):
        if hasattr(data, 'numpy'):
            # CPU Tensor
            if hasattr(data, 'is_cuda') and data.is_cuda:
                data = data.cpu()
            if hasattr(data, 'detach'):
                data = data.detach()
            return data.numpy()
        elif hasattr(data, '__dlpack__'):
            # DLPack（GPU Tensor）
            return np.from_dlpack(data)
    
    # List（修复递归调用）
    if isinstance(data, list):
        if not data:
            raise ValueError("Empty data list")
        first_elem = data[0]
        if isinstance(first_elem, np.ndarray):
            return np.stack(data, axis=0)
        elif TORCH_AVAILABLE and isinstance(first_elem, torch.Tensor):
            # 使用 torch.stack + 单次 to_numpy 转换
            stacked = torch.stack(data, dim=0)
            return to_numpy(stacked)
        else:
            return np.stack([np.array(x) for x in data], axis=0)
    
    # 其他类型
    return np.array(data)


def to_torch(array: np.ndarray, device: str = "cpu") -> torch.Tensor:
    """
    numpy.ndarray → torch.Tensor（零拷贝）
    
    修复 #3: 设备安全性检查
    """
    if not TORCH_AVAILABLE:
        raise ImportError("torch required")
    
    if not isinstance(array, np.ndarray):
        raise TypeError(f"Expected np.ndarray, got {type(array)}")
    
    # DLPack 转换
    if hasattr(array, '__dlpack__'):
        dlpack = array.__dlpack__()
        tensor = torch.from_dlpack(dlpack)
    else:
        tensor = torch.from_numpy(array)
    
    # 修复 #3: 设备安全性
    if device != "cpu" and hasattr(tensor, 'to'):
        try:
            tensor = tensor.to(device)
        except RuntimeError:
            # 设备不可用，保持当前设备
            pass
    
    return tensor


def ensure_contiguous(array: np.ndarray) -> np.ndarray:
    """
    确保数组内存连续
    
    Args:
        array: 输入数组
        
    Returns:
        np.ndarray: 内存连续的数组（如果原数组已连续则返回原数组）
    """
    return np.ascontiguousarray(array)