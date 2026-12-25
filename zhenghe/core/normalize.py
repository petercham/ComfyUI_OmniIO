#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# core/normalize.py
"""
媒体布局归一化器 - 生产就绪工具风格版

修复清单:
1. ✅ 修复 to_numpy 递归调用（使用 torch.stack + 单次转换）
2. ✅ 修复 transform_visual 单通道掩码逻辑（区分 HWC/BHWC）
3. ✅ 修复 to_torch 设备安全性（try/except RuntimeError）
4. ✅ 添加空数组检查（normalize 开头）
5. ✅ 采用工具风格（to_numpy/to_torch 为独立函数）
6. ✅ 使用 oio.core.utils.ensure_contiguous（DRY）
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, Tuple, Union
import numpy as np
from enum import Enum

try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False

# 从 core.utils 导入（DRY）
from core.utils import to_numpy, to_torch, ensure_contiguous

# ==============================================================================
# 常量定义（清晰区分阈值）
# ==============================================================================

MIN_TIME_SAMPLES = 16
MAX_VALID_AUDIO_CHANNELS = 8
MIN_SPATIAL_SIZE = 32
MAX_VALID_IMAGE_CHANNELS = 4

# ==============================================================================
# 布局枚举
# ==============================================================================

class Layout(Enum):
    CT = "CT"
    TC = "TC"
    BCT = "BCT"
    BTC = "BTC"
    BHWC = "BHWC"
    BCHW = "BCHW"
    HWC = "HWC"
    CHW = "CHW"
    BHW = "BHW"
    HW = "HW"



# ==============================================================================
# 布局校验器（独立解耦）
# ==============================================================================

class LayoutValidator:
    @staticmethod
    def validate_audio(array: np.ndarray) -> Layout:
        """校验音频布局"""
        if array.size == 0:  # 空数组检查
            raise ValueError("Empty audio array")
            
        ndim = array.ndim
        
        if ndim == 1:
            return Layout.CT
        
        elif ndim == 2:
            T, D2 = array.shape
            if D2 <= MAX_VALID_AUDIO_CHANNELS and T > D2 * 10:
                return Layout.TC
            else:
                return Layout.CT
        
        elif ndim == 3:
            B, D1, D2 = array.shape
            
            if D2 <= MAX_VALID_AUDIO_CHANNELS and D1 > D2 * 10:
                return Layout.BTC
            elif D1 <= MAX_VALID_AUDIO_CHANNELS and D2 > D1 * 10:
                return Layout.BCT
            else:
                return Layout.BTC if D1 > D2 else Layout.BCT
        
        else:
            raise ValueError(f"Unsupported audio ndim: {ndim}")
    
    @staticmethod
    def validate_visual(array: np.ndarray, spatial_dims: int) -> Tuple[Layout, bool]:
        """校验视觉布局"""
        if array.size == 0:  # 空数组检查
            raise ValueError("Empty visual array")
            
        ndim = array.ndim
        
        # 掩码路径
        if ndim == spatial_dims:
            return Layout.HW, True
        if ndim == spatial_dims + 1:
            return Layout.BHW, True
        
        # 通道在后
        last_dim = array.shape[-1]
        if last_dim <= MAX_VALID_IMAGE_CHANNELS:
            spatial_shape = array.shape[-spatial_dims-1:-1]
            if (len(spatial_shape) == spatial_dims and 
                all(d >= MIN_SPATIAL_SIZE for d in spatial_shape)):
                if ndim == spatial_dims + 1:
                    return Layout.HWC, False
                elif ndim == spatial_dims + 2:
                    return Layout.BHWC, False
        
        # 通道在前
        if ndim >= spatial_dims + 1:
            channel_idx = ndim - spatial_dims - 1
            channel_dim = array.shape[channel_idx]
            if channel_dim <= MAX_VALID_IMAGE_CHANNELS:
                if ndim == spatial_dims + 1:
                    return Layout.CHW, False
                elif ndim == spatial_dims + 2:
                    return Layout.BCHW, False
        
        # 默认掩码
        if ndim == spatial_dims:
            return Layout.HW, True
        elif ndim == spatial_dims + 1:
            return Layout.BHW, True
        else:
            raise ValueError(f"无法识别: ndim={ndim}, shape={array.shape}")


# ==============================================================================
# 布局转换器（独立解耦）
# ==============================================================================

class LayoutTransformer:
    @staticmethod
    def transform_audio(array: np.ndarray, src_layout: Layout, channel_strategy: str) -> np.ndarray:
        """音频布局转换"""
        if src_layout == Layout.CT:
            if array.shape[0] == 1:
                return array.reshape(1, -1)
            else:
                if channel_strategy == "first":
                    return array[:1].reshape(1, -1)
                else:
                    return array.mean(axis=0, keepdims=True).reshape(1, -1)
        
        elif src_layout == Layout.TC:
            return array[:, 0] if channel_strategy == "first" else array.mean(axis=-1)
        
        elif src_layout == Layout.BCT:
            return array[:, 0, :] if channel_strategy == "first" else array.mean(axis=1)
        
        elif src_layout == Layout.BTC:
            return array[..., 0] if channel_strategy == "first" else array.mean(axis=-1)
        
        else:
            raise ValueError(f"Unsupported: {src_layout}")
    
    @staticmethod
    def transform_visual(array: np.ndarray, src_layout: Layout) -> Tuple[np.ndarray, bool]:
        """视觉布局转换（修复 #2）"""
        # 修复 #2: 分开处理 HWC 和 BHWC
        if src_layout == Layout.HW:
            return array[np.newaxis, ...], True
        if src_layout == Layout.BHW:
            return array, True
        
        # 修复 #2: 分开处理
        if src_layout == Layout.HWC and array.shape[-1] == 1:
            return array.squeeze(-1)[np.newaxis, ...], True
        if src_layout == Layout.BHWC and array.shape[-1] == 1:
            return array.squeeze(-1), True
        
        if src_layout == Layout.CHW:
            return np.moveaxis(array, 0, -1)[np.newaxis, ...], False
        elif src_layout == Layout.BCHW:
            return np.moveaxis(array, 1, -1), False
        elif src_layout == Layout.HWC:
            return array[np.newaxis, ...], False
        elif src_layout == Layout.BHWC:
            return array, False
        
        raise ValueError(f"Unsupported: {src_layout}")


# ==============================================================================
# 布局归一化器基类
# ==============================================================================

class BaseLayoutNormalizer(ABC):
    @abstractmethod
    def normalize(self, data: Any, metadata: Dict) -> Tuple[np.ndarray, Dict]:
        pass
    
    def _to_numpy(self, data: Any) -> np.ndarray:
        """使用独立工具函数"""
        return to_numpy(data)


# ==============================================================================
# 音频布局归一化器
# ==============================================================================

class AudioLayoutNormalizer(BaseLayoutNormalizer):
    def __init__(self, channel_strategy: str = "mean"):
        self.channel_strategy = channel_strategy
    
    def normalize(self, data: Any, metadata: Dict) -> Tuple[np.ndarray, Dict]:
        # 修复 #4: 空数组检查
        array = self._to_numpy(data)
        
        if array.size == 0:
            raise ValueError("Empty audio array provided")
        
        src_layout = LayoutValidator.validate_audio(array)
        array = LayoutTransformer.transform_audio(array, src_layout, self.channel_strategy)
        array = self._dtype(array)
        array = ensure_contiguous(array)  # 使用 oio.core.utils
        
        metadata.update({
            "layout": "BT",
            "batch_size": array.shape[0],
            "samples": array.shape[1],
            "duration_seconds": array.shape[1] / metadata.get("sample_rate", 16000),
            "dtype": str(array.dtype),
            "channel_strategy": self.channel_strategy,
            "src_layout": src_layout.value
        })
        
        return array, metadata
    
    def _dtype(self, array: np.ndarray) -> np.ndarray:
        if array.dtype in [np.int16, np.int32]:
            return array.astype(np.float32) / 32768.0
        if array.dtype not in [np.float32, np.float64]:
            return array.astype(np.float32)
        return array


# ==============================================================================
# 视觉布局归一化器
# ==============================================================================

class VisualLayoutNormalizer(BaseLayoutNormalizer):
    def __init__(self, spatial_dims: int = 2, min_spatial_size: int = MIN_SPATIAL_SIZE):
        self.spatial_dims = spatial_dims
        self.min_spatial_size = min_spatial_size
    
    def normalize(self, data: Any, metadata: Dict) -> Tuple[np.ndarray, Dict]:
        # 修复 #4: 空数组检查
        array = self._to_numpy(data)
        
        if array.size == 0:
            raise ValueError("Empty visual array provided")
        
        src_layout, is_mask = LayoutValidator.validate_visual(array, self.spatial_dims)
        array, is_mask = LayoutTransformer.transform_visual(array, src_layout)
        array = self._dtype(array)
        array = ensure_contiguous(array)  # 使用 oio.core.utils
        
        metadata.update({
            "layout": "BHWC" if array.ndim == 4 else "BHW",
            "batch_size": array.shape[0],
            "height": array.shape[1],
            "width": array.shape[2],
            "channels": array.shape[3] if array.ndim == 4 else 1,
            "dtype": str(array.dtype),
            "is_mask": is_mask,
            "spatial_dims": self.spatial_dims,
            "src_layout": src_layout.value
        })
        
        return array, metadata
    
    def _dtype(self, array: np.ndarray) -> np.ndarray:
        if array.dtype == np.uint8:
            return array.astype(np.float32) / 255.0
        if array.dtype not in [np.float32, np.float64]:
            return array.astype(np.float32)
        return array


# ==============================================================================
# 使用示例
# ==============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("修复验证")
    print("=" * 60)
    
    # 1. 递归调用修复（List[torch.Tensor]）
    if TORCH_AVAILABLE:
        torch_tensors = [torch.randn(16000) for _ in range(3)]
        result = to_numpy(torch_tensors)
        print(f"List[torch.Tensor]: {[t.shape for t in torch_tensors]} -> {result.shape}")
    
    # 2. 单通道掩码修复
    image_hwc = np.random.randint(0, 255, size=(224, 224, 1), dtype=np.uint8)
    transformed, is_mask = LayoutTransformer.transform_visual(image_hwc, Layout.HWC)
    print(f"HWC单通道: {image_hwc.shape} -> {transformed.shape}, is_mask: {is_mask}")
    
    image_bhwc = np.random.randint(0, 255, size=(2, 224, 224, 1), dtype=np.uint8)
    transformed, is_mask = LayoutTransformer.transform_visual(image_bhwc, Layout.BHWC)
    print(f"BHWC单通道: {image_bhwc.shape} -> {transformed.shape}, is_mask: {is_mask}")
    
    # 3. 设备安全性（try/except）
    try:
        array = np.random.randn(16000)
        tensor_cuda = to_torch(array, device="cuda")
        print(f"CUDA Tensor: {tensor_cuda.device}")
    except:
        print("CUDA not available, falling back to CPU")
    
    # 4. 空数组检查
    try:
        audio_norm = AudioLayoutNormalizer()
        empty_audio = np.array([], dtype=np.float32)
        audio_norm.normalize(empty_audio, {})
    except ValueError as e:
        print(f"✅ 空数组检查生效: {e}")
    
    try:
        visual_norm = VisualLayoutNormalizer()
        empty_image = np.array([], dtype=np.uint8).reshape(0, 0, 3)
        visual_norm.normalize(empty_image, {})
    except ValueError as e:
        print(f"✅ 空数组检查生效: {e}")
    
    print("\n" + "=" * 60)
    print("完整流程测试")
    print("=" * 60)
    
    # 音频规范化
    audio = np.random.randint(-32768, 32767, size=(44100,), dtype=np.int16)
    audio_norm = AudioLayoutNormalizer(channel_strategy="mean")
    audio_result, audio_meta = audio_norm.normalize(audio, {"sample_rate": 44100})
    print(f"Audio: {audio.shape} -> {audio_result.shape}, meta keys: {list(audio_meta.keys())}")
    
    # 视觉规范化
    image = np.random.randint(0, 255, size=(224, 224, 3), dtype=np.uint8)
    visual_norm = VisualLayoutNormalizer(spatial_dims=2)
    image_result, image_meta = visual_norm.normalize(image, {})
    print(f"Image: {image.shape} -> {image_result.shape}, meta keys: {list(image_meta.keys())}")
