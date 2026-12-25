"""
readers/image.py
图像读取器（重构image_loader.py）
"""

from __future__ import annotations
import os
import torch
from typing import List, Tuple, Optional
from pathlib import Path

from ..core.types import MediaTensor, MediaMeta, MediaType
from ..core.config import LoadConfig, BackendRegistry
from ..core.tensor import normalize_to_media_tensor, to_comfy, to_torch, to_cv2
from ..io.resolve import resolve_media_path, is_local_file
from ..backends.imageio_backend import load_frames
from ..utils.logger import logger
from ..utils.profiler import profile_call

@profile_call
def load_image(
    source: str,
    load_config: LoadConfig,
    backend_registry: BackendRegistry
) -> Tuple[MediaTensor, MediaMeta]:
    """
    加载图像/序列的主入口
    返回: (tensor, media_meta)
    """
    # 路径解析
    media_path = resolve_media_path(source, load_config)
    
    if not is_local_file(media_path):
        raise ValueError(f"Unsupported image source type: {media_path.type}")
    
    # 获取所有图像路径
    if media_path.type == "directory":
        all_paths = _get_all_image_files(media_path.uri)
    elif media_path.type == "file_list":
        all_paths = media_path.meta["paths"]
    else:
        all_paths = [media_path.uri]
    
    if not all_paths:
        raise ValueError("No valid images found")
    
    # 分批加载
    batches = _smart_batch_paths(all_paths, load_config.max_memory_mb)
    
    # 加载第一批
    first_batch = batches[0]["paths"]
    frames_list = []
    
    for path in first_batch:
        try:
            # 临时媒体元数据（加载后更新）
            temp_meta = MediaMeta(
                media_type=MediaType.SEQUENCE,
                format_info=FormatInfo("png", "", "", ".png")
            )
            
            image_array, masks = load_frames(path, temp_meta, load_config)
            
            # 限制帧数
            if load_config.max_frames_per_sequence and image_array.shape[0] > load_config.max_frames_per_sequence:
                image_array = image_array[:load_config.max_frames_per_sequence]
            
            frames_list.append(image_array)
            
        except Exception as e:
            logger.warning(f"Failed to load {path}: {e}")
            continue
    
    # 合并所有帧
    if not frames_list:
        raise RuntimeError("No images loaded successfully")
    
    full_array = np.concatenate(frames_list, axis=0)
    
    # 确定媒体类型
    if full_array.shape[0] == 1:
        media_type = MediaType.IMAGE
    else:
        media_type = MediaType.SEQUENCE
    
    media_meta = MediaMeta(
        media_type=media_type,
        format_info=FormatInfo("png", "", "", ".png"),
        fps=getattr(load_config, 'fps', None)
    )
    
    # 转换为目标格式
    if load_config.target_format == "torch":
        tensor = to_torch(full_array)
    elif load_config.target_format == "cv2":
        tensor = to_cv2(full_array)
    else:  # comfy
        tensor = to_comfy(full_array)
    
    return tensor, media_meta

@profile_call
def _get_all_image_files(root_dir: str) -> List[str]:
    """获取目录下所有图像文件"""
    root = Path(root_dir).resolve()
    if not root.is_dir():
        return []
    
    all_files = []
    for ext in EXTENSIONS:
        all_files.extend(root.rglob(f"*{ext}"))
    
    return [str(f) for f in sorted(all_files)]

@profile_call
def _smart_batch_paths(
    image_paths: List[str],
    max_memory_mb: float
) -> List[dict]:
    """智能分批（复用image_loader逻辑）"""
    # 简化的分批逻辑
    return [{
        "paths": image_paths,
        "memory_estimate": 0,
        "sizes": []
    }]