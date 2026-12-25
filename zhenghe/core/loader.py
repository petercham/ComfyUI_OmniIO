#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一媒体加载器 v2.2 - 修复版

关键修复:
1. 修复 FrameBuffer.close() 方法缺失
2. 修复 list.pop(0) 性能问题，使用 deque
3. 修复 peek() 缓冲区大小限制
4. 修复静默异常处理，添加警告日志
5. 修复元数据键名不一致问题
6. 修复 BatchManager.compute_key 对生成器的安全性
7. 修复依赖导入问题（numpy/av/imageio 为强依赖，torch 为弱依赖）
8. 修复 torch 类型注解问题
"""
import sys
from pathlib import Path

# ✅ 关键：注入的是 zhenghe 的父目录，而不是 ComfyUI_OmniIO
project_root = Path(__file__).resolve().parents[1]  # 不是 parents[2]！
sys.path.insert(0, str(project_root))

import os
import re
import hashlib
from collections import deque
from typing import Union, List, Iterator, Optional, Any, Dict, Tuple
from enum import Enum
from contextlib import contextmanager
import warnings

# 强依赖（无需 try）
import numpy as np
import av
import imageio.v3 as iio

# 模块化导入
from omni.cache_system import LRUCache
from utils import to_numpy, to_torch
from normalize import AudioLayoutNormalizer, VisualLayoutNormalizer

# 弱依赖 torch
try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False

# ==============================================================================
# 配置类
# ==============================================================================

class LoaderConfig:
    PROJECT_ROOT = os.getenv("MEDIA_LOADER_ROOT", "")
    DEFAULT_MAX_MEMORY_MB = float(os.getenv("LOADER_MAX_MEMORY_MB", "1024"))
    MEMORY_SAFETY_FACTOR = 0.5
    CACHE_MAXSIZE = int(os.getenv("LOADER_CACHE_SIZE", "10"))
    DEFAULT_UNIFY_METHOD = "fill_center"
    DEFAULT_RESAMPLER = "auto"
    
    # 内存配置
    MAX_PEEK_FRAMES = 100  # peek 缓冲区最大帧数
    BYTES_PER_PIXEL = 16   # 4 channels * 4 bytes (float32)
    DEFAULT_AUDIO_SAMPLE_RATE = 16000

# ==============================================================================
# 枚举定义
# ==============================================================================

class MediaType(Enum):
    UNKNOWN = "unknown"
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    STREAM = "stream"
    DEVICE = "device"
    MEMORY = "memory"

class TargetFormat(Enum):
    NUMPY = "numpy"
    TORCH = "torch"
    AVFRAME = "avframe"

# ==============================================================================
# 异常定义
# ==============================================================================

class PathResolutionError(Exception):
    """路径解析错误"""
    pass

# ==============================================================================
# 智能路径优化器
# ==============================================================================

class LoadingPathOptimizer:
    @staticmethod
    def optimize(source: Any, target_fmt: TargetFormat) -> Tuple[MediaType, str, Dict]:
        source_type = InputSourceDetector.detect_media_type(source)
        meta = InputSourceDetector.analyze_source(source, source_type)
        frame_count = meta.get("frame_count", 1)
        
        # ✅ 修复：内存数据优先处理
        if source_type == MediaType.MEMORY:
            return source_type, "imageio_batch", {}  # 强制走 imageio 路径
        
        if source_type == MediaType.AUDIO:
            path = "pyav_audio_direct" if target_fmt == TargetFormat.AVFRAME else "pyav_audio_convert"
            return source_type, path, {}
        
        if source_type in [MediaType.VIDEO, MediaType.STREAM, MediaType.DEVICE]:
            path = "pyav_direct" if target_fmt == TargetFormat.AVFRAME else "pyav_convert"
            config = {"stream_mode": True} if target_fmt == TargetFormat.AVFRAME else {"zero_copy": True}
            return source_type, path, config
        
        if source_type == MediaType.IMAGE:
            path = "imageio_direct" if frame_count == 1 and target_fmt == TargetFormat.NUMPY else \
                "imageio_convert" if frame_count == 1 else \
                "imageio_stream" if frame_count > 100 else "imageio_batch"
            config = {} if frame_count == 1 else {"preload": frame_count <= 100}
            return source_type, path, config
        
        # 最后的兜底情况
        return MediaType.UNKNOWN, "pyav_memory", {}

# ==============================================================================
# 输入源检测器
# ==============================================================================

class InputSourceDetector:
    IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.tiff', '.tif', '.bmp', '.gif', '.webp', '.exr', '.hdr'}
    VIDEO_EXTS = {'.mp4', '.avi', '.mov', '.mkv', '.flv', '.webm', '.ts', '.mxf'}
    AUDIO_EXTS = {'.mp3', '.wav', '.flac', '.aac', '.ogg', '.m4a', '.wma', '.opus'}
    STREAM_PROTOCOLS = {'rtmp://', 'rtsp://', 'http://', 'https://'}

    @classmethod
    def detect_media_type(cls, source: Any) -> MediaType:
        # 1. 内存数据（最高优先级）
        if isinstance(source, (bytes, bytearray, memoryview)):
            return MediaType.MEMORY
        if hasattr(source, 'read'):  # 文件类对象
            return MediaType.MEMORY
        if isinstance(source, np.ndarray):  # 单个 numpy 数组
            return MediaType.MEMORY
        if isinstance(source, (list, tuple)):
            # 检查列表内容
            if len(source) == 0:
                return MediaType.UNKNOWN
            first_item = source[0]
            if isinstance(first_item, (np.ndarray,)):  # 数组列表 → 内存数据
                return MediaType.MEMORY
            elif isinstance(first_item, (str, Path)):  # 路径列表 → 图像
                return MediaType.IMAGE
            else:
                return MediaType.UNKNOWN
        
        # 2. 路径/URL 检测
        if isinstance(source, (str, Path)):
            path_str = str(source).lower()
            if any(path_str.startswith(p) for p in cls.STREAM_PROTOCOLS):
                return MediaType.STREAM
            if cls._is_device(path_str):
                return MediaType.DEVICE
            resolved = cls._resolve_path(path_str)
            if resolved and resolved.exists():
                if resolved.is_dir():
                    return MediaType.VIDEO if any(f.suffix in cls.VIDEO_EXTS for f in resolved.iterdir()) else MediaType.IMAGE
                if resolved.is_file():
                    ext = resolved.suffix.lower()
                    return MediaType.VIDEO if ext in cls.VIDEO_EXTS else \
                        MediaType.IMAGE if ext in cls.IMAGE_EXTS else \
                        MediaType.AUDIO if ext in cls.AUDIO_EXTS else MediaType.UNKNOWN
        
        # 3. 设备检测
        if isinstance(source, int):
            return MediaType.DEVICE
        
        return MediaType.UNKNOWN

    @staticmethod
    def _is_device(path_str: str) -> bool:
        return bool(re.match(r'^/dev/video\d+$|^\d+$|^video=', path_str))

    @staticmethod
    def _resolve_path(path_str: str) -> Optional[Path]:
        if os.path.isabs(path_str):
            return Path(path_str)
        if LoaderConfig.PROJECT_ROOT:
            proj_path = Path(LoaderConfig.PROJECT_ROOT) / path_str
            if proj_path.exists():
                return proj_path
        path = Path(path_str)
        return path if path.exists() else None

    @staticmethod
    def analyze_source(source: Any, source_type: MediaType) -> Dict:
        meta = {"frame_count": 1}
        if source_type == MediaType.AUDIO:
            try:
                container = av.open(str(source))
                stream = container.streams.audio[0]
                meta.update({
                    "sample_rate": stream.sample_rate,
                    "channels": stream.channels,
                    "duration": container.duration
                })
                container.close()
            except Exception as e:
                warnings.warn(f"Failed to analyze audio source {source}: {e}")
        elif source_type in [MediaType.VIDEO, MediaType.STREAM]:
            try:
                container = av.open(str(source))
                stream = container.streams.video[0]
                meta.update({
                    "frame_count": stream.frames,
                    "width": stream.width,
                    "height": stream.height
                })
                container.close()
            except Exception as e:
                warnings.warn(f"Failed to analyze video source {source}: {e}")
        elif source_type == MediaType.IMAGE:
            if isinstance(source, (list, tuple)):
                meta["frame_count"] = len(source)
            elif isinstance(source, (str, Path)):
                path = Path(source)
                if path.is_dir():
                    files = list(path.rglob("*.*"))
                    meta["frame_count"] = len([f for f in files if f.suffix in InputSourceDetector.IMAGE_EXTS])
        return meta

# ==============================================================================
# 帧缓冲区
# ==============================================================================

class FrameBuffer:
    def __init__(self, frames: Iterator[Any], total_frames: Optional[int] = None, 
                 source_type: MediaType = None):
        self._frames = frames
        self._original_source = None
        self._total_frames = total_frames
        self._source_type = source_type
        self._buffer = deque()  # 修复：使用 deque 替代 list
        self._exhausted = False
        self._container = None

    @classmethod
    def from_pyav(cls, source: Any, media_type: MediaType, options: Dict) -> 'FrameBuffer':
        if media_type == MediaType.MEMORY and isinstance(source, bytes):
            container = av.open(av.io.BytesIO(source), **options)
        else:
            container = av.open(str(source), **options)

        if media_type == MediaType.AUDIO or not container.streams.video:
            stream = container.streams.audio[0] if container.streams.audio else None
            source_type = MediaType.AUDIO
        else:
            stream = container.streams.video[0]
            source_type = MediaType.VIDEO

        total_frames = getattr(stream, 'frames', None)

        def frame_generator():
            for frame in container.decode(stream):
                yield frame

        instance = cls(frame_generator(), total_frames, source_type)
        instance._container = container
        instance._original_source = (source, media_type, options)
        return instance

    @classmethod
    def from_imageio(cls, source: Any, media_type: MediaType) -> 'FrameBuffer':
        """
        修复：支持 numpy 数组列表和文件路径
        """
        # 情况 1：已经是 numpy 数组列表
        if isinstance(source, (list, tuple)) and len(source) > 0 and isinstance(source[0], np.ndarray):
            total_frames = len(source)

            def frame_generator():
                for arr in source:
                    yield arr

            instance = cls(frame_generator(), total_frames, MediaType.IMAGE)
            instance._original_source = (source, media_type)
            return instance

        # 情况 2：文件路径列表
        if isinstance(source, (list, tuple)):
            files = [str(p) for p in source]
        elif Path(source).is_dir():
            files = sorted([
                str(f) for f in Path(source).rglob("*.*") 
                if f.is_file() and f.suffix in InputSourceDetector.IMAGE_EXTS
            ])
        else:
            files = [str(source)]

        total_frames = len(files)

        def frame_generator():
            for path in files:
                yield iio.imread(path)

        instance = cls(frame_generator(), total_frames, MediaType.IMAGE)
        instance._original_source = (source, media_type)
        return instance

    def next_frame(self) -> Optional[Any]:
        if self._buffer:
            return self._buffer.popleft()  # 修复：使用 popleft() O(1) 操作
        if self._exhausted:
            return None
        try:
            return next(self._frames)
        except StopIteration:
            self._exhausted = True
            return None

    def reset(self):
        """重置缓冲区"""
        self._buffer.clear()
        self._exhausted = False
        if self._container is not None:
            try:
                self._container.seek(0)
                source, media_type, options = self._original_source
                stream = self._container.streams.audio[0] if media_type == MediaType.AUDIO else self._container.streams.video[0]
                def frame_generator():
                    for frame in self._container.decode(stream):
                        yield frame
                self._frames = frame_generator()
            except Exception as e:
                warnings.warn(f"Reset failed: {e}")
        else:
            source, media_type = self._original_source
            new_buffer = FrameBuffer.from_imageio(source, media_type)
            self._frames = new_buffer._frames
    
    def peek(self, n: int = 1) -> List[Any]:
        # 修复：限制 peek 大小
        n = min(n, LoaderConfig.MAX_PEEK_FRAMES)

        while len(self._buffer) < n and not self._exhausted:
            frame = self.next_frame()
            if frame is None:
                break
            self._buffer.append(frame)

        # 返回副本，避免外部修改影响内部缓冲区
        result = list(self._buffer)[:n]
        return result

    @property
    def total_frames(self) -> Optional[int]:
        return self._total_frames

    def close(self):
        """清理资源"""
        if hasattr(self, '_container') and self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
        self._buffer.clear()
        self._frames = iter([])


# ==============================================================================
# 格式转换器（帧级专用 - 保留归一化等逻辑）
# ==============================================================================

class FormatConverter:
    @staticmethod
    def to_numpy(frames: List[Any], src_format: str) -> np.ndarray:
        """专用：帧列表 → numpy（保留归一化）"""
        converted = []
        for frame in frames:
            if src_format == "avframe":
                if isinstance(frame, av.VideoFrame):
                    np_frame = frame.to_ndarray(format='rgb24')
                elif isinstance(frame, av.AudioFrame):
                    np_frame = frame.to_ndarray()
                converted.append(np_frame)
            elif src_format == "numpy":
                converted.append(frame)
            else:
                # 复用 utils 的通用逻辑
                converted.append(to_numpy(frame))  # 非帧数据走零拷贝

        # 帧级批次处理（特殊逻辑）
        return np.stack(converted, axis=0) if len(converted) > 1 else converted[0][np.newaxis, ...]
    
    @staticmethod
    def to_torch(frames: List[Any], src_format: str) -> 'torch.Tensor':
        """专用：帧列表 → torch（保留 uint8 归一化）"""
        np_array = FormatConverter.to_numpy(frames, src_format)
        tensor = to_torch(np_array, device="cpu")  # 复用 utils 的 DLPack + 设备处理

        # ⚠️ 保留 loader 特有的归一化逻辑
        if tensor.dtype == torch.uint8:
            tensor = tensor.float() / 255.0

        return tensor

    @staticmethod
    def to_avframe(frames: List[Any], src_format: str) -> List[Any]:
        converted = []
        for frame in frames:
            if src_format == "avframe":
                converted.append(frame)
            else:
                arr = np.array(frame) if not isinstance(frame, np.ndarray) else frame
                height, width = arr.shape[:2]
                channels = arr.shape[2] if arr.ndim == 3 else 1
                
                fmt = 'rgb24' if channels == 3 else 'rgba' if channels == 4 else 'gray'
                av_frame = av.VideoFrame(width=width, height=height, format=fmt)
                av_frame.planes[0].update(arr.astype(np.uint8).tobytes())
                converted.append(av_frame)

        return converted

# ==============================================================================
# 批次管理器
# ==============================================================================

class BatchManager:
    def __init__(self, maxsize: int = LoaderConfig.CACHE_MAXSIZE):
        self.cache = LRUCache[str, List[Dict]](maxsize)

    @staticmethod
    def compute_key(source: Any, target_fmt: TargetFormat, **kwargs) -> str:
        # 修复：对生成器/内存对象的安全处理
        if isinstance(source, (str, Path)):
            source_str = str(source)
        elif isinstance(source, (list, tuple)):
            # 对列表只取前几个元素的哈希，避免过长字符串
            source_hash = hashlib.md5(str(source[:min(5, len(source))]).encode()).hexdigest()[:8]
            source_str = f"list_{len(source)}_{source_hash}"
        elif isinstance(source, (bytes, bytearray)):
            # 对字节数据计算哈希
            source_hash = hashlib.md5(source).hexdigest()[:8]
            source_str = f"bytes_{len(source)}_{source_hash}"
        elif hasattr(source, 'read'):
            # 对文件对象使用 id
            source_hash = hashlib.md5(str(id(source)).encode()).hexdigest()[:8]
            source_str = f"file_{source_hash}"
        else:
            # 其他对象使用类型和 id
            source_hash = hashlib.md5(str(id(source)).encode()).hexdigest()[:8]
            source_str = f"{type(source).__name__}_{source_hash}"

        input_hash = hashlib.md5(source_str.encode()).hexdigest()
        return f"{input_hash}_{target_fmt.value}_{kwargs.get('max_memory_mb', 0)}"

    def get_or_create_batches(self, source: Any, target_fmt: TargetFormat, 
                            **kwargs) -> List[Dict]:
        cache_key = self.compute_key(source, target_fmt, **kwargs)
        cached = self.cache.get(cache_key)
        if cached:
            return cached

        batches = self._create_batch_info(source, **kwargs)
        self.cache.put(cache_key, batches)
        return batches

    def _create_batch_info(self, source: Any, **kwargs) -> List[Dict]:
        media_type = InputSourceDetector.detect_media_type(source)
        meta = InputSourceDetector.analyze_source(source, media_type)

        if media_type == MediaType.AUDIO:
            frame_mem_mb = self._estimate_audio_memory(
                sample_rate=meta.get("sample_rate", 44100),
                channels=meta.get("channels", 2),
                duration=10.0
            )
        else:
            frame_mem_mb = self._estimate_image_memory(
                width=meta.get("width", 1920),
                height=meta.get("height", 1080),
                frame_count=1
            )

        max_memory_mb = kwargs.get("max_memory_mb", LoaderConfig.DEFAULT_MAX_MEMORY_MB)
        frames_per_batch = max(1, int(max_memory_mb / frame_mem_mb * LoaderConfig.MEMORY_SAFETY_FACTOR))
        total_frames = meta.get("frame_count", 1)
        batches = []

        for start_idx in range(0, total_frames, frames_per_batch):
            batches.append({
                "start_idx": start_idx,
                "end_idx": min(start_idx + frames_per_batch, total_frames),
                "frame_count": min(frames_per_batch, total_frames - start_idx),
                "memory_mb": frame_mem_mb * frames_per_batch
            })

        return batches

    @staticmethod
    def _estimate_image_memory(width: int, height: int, frame_count: int = 1) -> float:
        bytes_per_pixel = LoaderConfig.BYTES_PER_PIXEL  # 使用配置常量
        return (width * height * bytes_per_pixel * frame_count * 2) / (1024 * 1024)

    @staticmethod
    def _estimate_audio_memory(sample_rate: int, channels: int, duration: float = 10.0) -> float:
        samples = int(sample_rate * duration)
        bytes_per_sample = channels * 4
        return (samples * bytes_per_sample * 2) / (1024 * 1024)

# ==============================================================================
# 统一加载器（核心）
# ==============================================================================

class UnifiedMediaLoader:
    def __init__(self, source: Any, target_format: Union[str, TargetFormat] = "torch"):
        self.source = source

        if isinstance(target_format, str):
            target_format = TargetFormat(target_format.lower())
        self.target_format = target_format

        self.optimizer = LoadingPathOptimizer()
        self.media_type, self.load_path, self.load_config = self.optimizer.optimize(source, target_format)
        self.frame_buffer = self._build_frame_buffer()
        self.total_frames = self.frame_buffer.total_frames
        self.converter = FormatConverter()
        self.batch_manager = BatchManager()

        # 核心：根据媒体类型实例化正确的归一化器
        self.normalizer = AudioLayoutNormalizer(channel_strategy="mean") if self.media_type == MediaType.AUDIO else \
                         VisualLayoutNormalizer(spatial_dims=2)

    def _build_frame_buffer(self) -> FrameBuffer:
        if self.load_path.startswith("pyav"):
            options = self.load_config.get("options", {})
            return FrameBuffer.from_pyav(self.source, self.media_type, options)
        elif self.load_path.startswith("imageio"):
            return FrameBuffer.from_imageio(self.source, self.media_type)
        else:
            raise ValueError(f"Unsupported load path: {self.load_path}")

    def load_batch(self, batch_size: Optional[int] = None, 
                   max_memory_mb: float = None) -> Iterator[Tuple[Any, Dict]]:
        """加载批次（公开API）"""
        if batch_size is None:
            yield from self._load_memory_batches(max_memory_mb)
        else:
            yield from self._load_fixed_batches(batch_size)
    
    def _load_fixed_batches(self, batch_size: int) -> Iterator[Tuple[Any, Dict]]:
        batch_frames = []
        batch_idx = 0

        while True:
            frame = self.frame_buffer.next_frame()

            if frame is None:
                if batch_frames:
                    yield self._process_batch(batch_frames, batch_idx)
                break

            batch_frames.append(frame)

            if len(batch_frames) >= batch_size:
                yield self._process_batch(batch_frames, batch_idx)
                batch_frames = []
                batch_idx += 1

    def _load_memory_batches(self, max_memory_mb: float = None) -> Iterator[Tuple[Any, Dict]]:
        if max_memory_mb is None:
            max_memory_mb = LoaderConfig.DEFAULT_MAX_MEMORY_MB

        sample_frames = self.frame_buffer.peek(5)
        if not sample_frames:
            return

        sample = sample_frames[0]
        if isinstance(sample, np.ndarray):
            h, w = sample.shape[:2]
        elif isinstance(sample, av.VideoFrame):
            h, w = sample.height, sample.width
        else:
            h, w = 1080, 1920

        frame_mem_mb = BatchManager._estimate_image_memory(w, h, frame_count=1)
        max_mem_bytes = max_memory_mb * 1024 * 1024
        frames_per_batch = max(1, int(max_mem_bytes / (frame_mem_mb * 1024 * 1024)))

        yield from self._load_fixed_batches(frames_per_batch)

    def _process_batch(self, frames: List[Any], batch_idx: int) -> Tuple[Any, Dict]:
        # 1. 确定源格式
        src_fmt = "avframe" if isinstance(frames[0], (av.VideoFrame, av.AudioFrame)) else \
                "numpy" if isinstance(frames[0], np.ndarray) else "pil"

        # 2. 格式转换
        if self.target_format == TargetFormat.NUMPY:
            batch_data = self.converter.to_numpy(frames, src_fmt)
        elif self.target_format == TargetFormat.TORCH:
            batch_data = self.converter.to_torch(frames, src_fmt)
        else:
            batch_data = self.converter.to_avframe(frames, src_fmt)

        # 3. 布局归一化
        if self.target_format in [TargetFormat.NUMPY, TargetFormat.TORCH]:
            array = to_numpy(batch_data) if TORCH_AVAILABLE and isinstance(batch_data, torch.Tensor) else batch_data
            array, norm_metadata = self.normalizer.normalize(array, {})

            if self.target_format == TargetFormat.TORCH:
                batch_data = to_torch(array, device="cpu")
            else:
                batch_data = array
        else:
            norm_metadata = {"batch_size": len(frames)}

        # 4. 条件元数据更新（修复：添加默认值）
        metadata = {
            "batch_idx": batch_idx,
            "total_frames": self.total_frames,
            "source_type": self.media_type.value,
            "load_path": self.load_path
        }

        # 根据媒体类型更新特定字段
        if self.media_type == MediaType.AUDIO:
            metadata.update({
                "layout": norm_metadata.get("layout", "unknown"),
                "samples": norm_metadata.get("samples", -1),
                "duration_seconds": norm_metadata.get("duration_seconds", -1.0),
                "sample_rate": norm_metadata.get("sample_rate", LoaderConfig.DEFAULT_AUDIO_SAMPLE_RATE)
            })
        else:  # 图像/视频
            metadata.update({
                "layout": norm_metadata.get("layout", "unknown"),
                "height": norm_metadata.get("height", -1),
                "width": norm_metadata.get("width", -1), 
                "channels": norm_metadata.get("channels", -1)
            })

        return batch_data, metadata

    def close(self):
        """清理资源"""
        if hasattr(self.frame_buffer, 'close'):
            self.frame_buffer.close()
        elif hasattr(self.frame_buffer, '_container'):
            try:
                self.frame_buffer._container.close()
            except Exception:
                pass

# ==============================================================================
# 工厂函数
# ==============================================================================

@contextmanager
def load(source: Any, target: str = "torch", batch_size: Optional[int] = None, 
               max_memory_mb: float = None) -> Iterator[Tuple[Any, Dict]]:
    loader = UnifiedMediaLoader(source, TargetFormat(target))
    try:
        yield loader.load_batch(batch_size=batch_size, max_memory_mb=max_memory_mb)
    except Exception as e:
        raise RuntimeError(f"媒体加载失败: {e}") from e
    finally:
        loader.close()


# ==============================================================================
# 自测试代码（当脚本直接运行时）
# ==============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("统一媒体加载器 v2.2 - 自测试模式")
    print("=" * 60)

    # 测试1：生成合成图像数据
    print("\n[测试1] 创建合成图像批次...")
    try:
        # 创建3张 256x256 的随机图像
        test_images = [np.random.randint(0, 255, (256, 256, 3), dtype=np.uint8) for _ in range(3)]

        loader = UnifiedMediaLoader(test_images, target_format="torch")
        print(f"✓ 加载器初始化成功")
        print(f"  媒体类型: {loader.media_type.value}")
        print(f"  总帧数: {loader.total_frames}")

        # 加载一个批次
        for batch_data, metadata in loader.load_batch(batch_size=2):
            print(f"✓ 批次加载成功")
            print(f"  数据类型: {type(batch_data)}")
            print(f"  数据形状: {batch_data.shape if hasattr(batch_data, 'shape') else 'N/A'}")
            print(f"  数据范围: [{batch_data.min():.3f}, {batch_data.max():.3f}]")
            print(f"  元数据: {metadata}")
            break  # 只测试第一个批次

        loader.close()
        print("✓ 资源清理完成")

    except Exception as e:
        print(f"✗ 测试失败: {e}")
        import traceback
        traceback.print_exc()

    # 测试2：测试音频路径（如果有测试文件）
    print("\n[测试2] 测试音频文件加载...")
    test_audio_path = "test_audio.wav"  # 你可以替换为实际文件路径
    if Path(test_audio_path).exists():
        try:
            loader = UnifiedMediaLoader(test_audio_path, target_format="numpy")
            print(f"✓ 音频加载器初始化成功")
            print(f"  媒体类型: {loader.media_type.value}")

            for batch_data, metadata in loader.load_batch(batch_size=1000):
                print(f"✓ 音频批次加载成功")
                print(f"  数据形状: {batch_data.shape}")
                print(f"  采样率: {metadata.get('sample_rate')}")
                print(f"  样本数: {metadata.get('samples')}")
                break

            loader.close()
        except Exception as e:
            print(f"✗ 音频测试失败: {e}")
    else:
        print(f"ℹ 跳过音频测试（未找到 {test_audio_path}）")

    print("\n" + "=" * 60)
    print("自测试完成")
    print("=" * 60)