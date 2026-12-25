"""
writers/image.py
图像写入器（重构image_saver.py）
"""

from __future__ import annotations
import numpy as np
from typing import List, Tuple, Optional, Dict, Any
from pathlib import Path

from ..core.types import MediaTensor, MediaMeta
from ..core.config import SaveConfig
from ..core.task import TaskInfo, PreparedList, PathContext, SaveResult
from ..core.tensor import normalize_to_media_tensor
from ..io.plan import PathHook, PathPlan
from ..io.atomic import atomic_write
from ..backends.imageio_backend import write_image
from ..utils.logger import logger
from ..utils.profiler import profile_call

class ImageWriter:
    """图像写入器（保留三哈希缓存架构）"""
    
    def __init__(self, base_dir: str, path_hook: Optional[PathHook] = None):
        self.base_dir = Path(base_dir).resolve()
        self.path_hook = path_hook or PathHook(str(self.base_dir))
        self.task: Optional[TaskInfo] = None
    
    @profile_call
    def build_task(
        self,
        data: MediaTensor,
        save_config: SaveConfig
    ) -> TaskInfo:
        """构建任务"""
        # 规范化数据
        normalized = normalize_to_media_tensor(data, save_config._format_info)
        
        # 计算数据哈希（简化：前5帧+后5帧）
        if normalized.shape[0] > 10:
            hash_data = np.concatenate([normalized[:5], normalized[-5:]], axis=0)
        else:
            hash_data = normalized
        
        task_hash = _compute_hash(hash_data)
        
        # 计算三哈希
        fidelity_hash = _compute_hash(f"{save_config.format}:{save_config.hifi_level}:{save_config.keep_alpha}".encode())
        path_plan_hash = _compute_hash(f"{save_config.filename_prefix}:{save_config.suffixes}:{save_config.timefolder}".encode())
        params_hash = _compute_hash(f"{save_config.format}:{save_config.quality:.2f}:{save_config.fps}".encode())
        
        # 创建任务
        self.task = TaskInfo(
            image=normalized,
            task_hash=task_hash,
            config=save_config,
            fidelity_hash=fidelity_hash,
            path_plan_hash=path_plan_hash,
            params_hash=params_hash
        )
        
        return self.task
    
    @profile_call
    def prepare(self) -> PreparedList:
        """预处理数据（任务缓存）"""
        if self.task.prepared_list is not None:
            return self.task.prepared_list
        
        # Alpha 通道处理
        processed = self._process_alpha(self.task.image, self.task.config)
        
        # Hifi Level 处理（需要升级 HDR 的色彩映射为按 Hifi Level 线性映射数据 + 色彩映射）
        if self.task.config.hifi_level:
            processed = self._apply_hdr(processed, self.task.config)
        else:
            processed = self._apply_sdr(processed)
        
        # 分批
        batches = self._split_batches(processed, self.task.config)
        prepared = PreparedList(batches)
        
        # 更新任务缓存
        from dataclasses import replace
        self.task = replace(self.task, prepared_list=prepared)
        
        return prepared
    
    def _process_alpha(self, image: np.ndarray, config: SaveConfig) -> np.ndarray:
        """Alpha 通道处理（保持原逻辑）"""
        if not config.keep_alpha or image.shape[-1] != 4:
            return image
        
        bg_value = 1.0 if config.replace_white else 0.0
        
        if image.dtype == np.uint8:
            max_val = 255.0
        elif image.dtype in (np.float16, np.float32, np.float64):
            max_val = 1.0
        else:
            max_val = 65535.0 if image.dtype == np.uint16 else 1.0
        
        alpha = image[..., 3:4].astype(np.float32)
        rgb = image[..., :3].astype(np.float32)
        result = bg_value + (rgb - bg_value) * alpha / max_val
        
        return np.clip(result, 0, max_val).astype(image.dtype)
    
    def _apply_hdr(self, image: np.ndarray, config: SaveConfig) -> np.ndarray:
        """HDR处理（保持原逻辑）"""
        if config.hdr_mapping == "log":
            epsilon = np.finfo(image.dtype).eps * 10
            safe = np.clip(image, epsilon, None)
            max_val = max(np.max(safe), 1.0)
            return np.log1p(safe) / np.log1p(max_val) if max_val > epsilon else safe
        elif config.hdr_mapping == "gamma2.2":
            gamma = 2.2
            max_val = np.max(image) if np.max(image) > 1.0 else 1.0
            normalized = image / max_val if max_val > 1.0 else image
            return np.power(normalized, 1/gamma)
        return image
    
    def _apply_sdr(self, image: np.ndarray) -> np.ndarray:
        """SDR处理"""
        if image.dtype in (np.float32, np.float64, np.float16):
            return (np.clip(image, 0, 1) * 255).astype(np.uint8)
        return np.clip(image, 0, 255).astype(np.uint8)
    
    def _split_batches(self, image: np.ndarray, config: SaveConfig) -> List[np.ndarray]:
        """分批处理"""
        if config.max_frames_per_file is None or config.max_frames_per_file == 0:
            return [image]
        
        max_frames = config.max_frames_per_file
        total_frames = image.shape[0]
        
        batches = []
        for start in range(0, total_frames, max_frames):
            end = min(start + max_frames, total_frames)
            batches.append(image[start:end])
        
        return batches
    
    @profile_call
    def plan(self) -> PathPlan:
        """路径规划（环节缓存）"""
        # 简化为直接调用path_hook
        suffixes = config.suffixes or []
        if config.size:
            if isinstance(config.size, tuple):
                suffixes = [f"{config.size[0]}x{config.size[1]}"] + suffixes
            else:
                suffixes = [str(config.size)] + suffixes
        
        return self.path_hook.plan_path(
            filename_prefix=self.task.config.filename_prefix,
            suffix=suffixes,
            timefolder=self.task.config.timefolder
        )
    
    @profile_call
    def reserve(self, path_plan: PathPlan) -> PathContext:
        """预占路径（任务缓存）"""
        if self.task.path_context is not None:
            return self.task.path_context
        
        prepared = self.prepare()
        batch_size = len(prepared.batches)
        
        full_paths = self.path_hook.get_full_paths(
            path_plan=path_plan,
            extension=self.task.config._format_info.extension,
            batch_size=batch_size,
            timestamp=False,
            counter_digits=5
        )
        
        context = PathContext(full_paths)
        
        # 更新任务缓存
        from dataclasses import replace
        self.task = replace(self.task, path_context=context)
        
        return context
    
    @profile_call
    def write(self) -> SaveResult:
        """执行写入"""
        if self.task is None:
            raise RuntimeError("No task built")
        
        prepared = self.task.prepared_list or self.prepare()
        path_plan = self.plan()
        path_context = self.task.path_context or self.reserve(path_plan)
        
        # 获取写入参数
        write_params = self._get_write_params()
        
        # 执行写入
        saved_paths = []
        for i, batch_data in enumerate(prepared.batches):
            if i >= len(path_context.full_paths):
                logger.warning(f"Batch {i} has no path")
                continue
            
            full_path = path_context.full_paths[i]
            
            try:
                with atomic_write(full_path) as temp_path:
                    write_image(
                        data=batch_data,
                        path=temp_path,
                        media_meta=self.task.config._format_info,
                        save_config=self.task.config,
                        write_params=write_params
                    )
                saved_paths.append(full_path)
            except Exception as e:
                logger.error(f"Write batch {i} failed: {e}")
                raise
        
        return SaveResult(saved_paths, path_plan)
    
    def _get_write_params(self) -> Dict[str, Any]:
        """获取写入参数（复用原image_saver逻辑）"""
        config = self.task.config
        fmt = config._format_info.container
        
        params = {}
        
        if fmt in ("jpeg", "jpg"):
            params["quality"] = int(10 + config.quality * 90)
        elif fmt == "webp":
            params["lossless"] = config.quality >= 0.95
            params["quality"] = int(config.quality * 100)
        elif fmt in ("png", "apng"):
            params["compress_level"] = int(1 + config.quality * 8)
        elif fmt in ("tiff", "tif"):
            params["compression"] = "none" if config.quality >= 0.9 else "deflate"
        elif fmt == "gif":
            params["colors"] = min(256, int(2 + config.quality * 254))
        
        # 视频参数
        if config._format_info.vision_codec:
            params["fps"] = config.fps
            params["output_params"] = [
                "-c:v", "libx264",
                "-crf", str(int(23 - config.quality * 5)),
                "-preset", "medium" if config.quality > 0.5 else "fast"
            ]
        
        # 序列参数
        if config._format_info.media_type == MediaType.SEQUENCE:
            params["duration"] = round(1000 / config.fps) if config.fps else 40
        
        return params

def _compute_hash(data: Union[bytes, np.ndarray]) -> str:
    """计算哈希"""
    try:
        import xxhash
        if isinstance(data, np.ndarray):
            data = data.tobytes()
        return xxhash.xxh3_64(data).hexdigest()
    except ImportError:
        import hashlib
        if isinstance(data, np.ndarray):
            data = data.tobytes()
        return hashlib.blake2b(data, digest_size=16).hexdigest()


"""
io/atomic.py
原子写入（提取自path_hook）
"""

from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
from typing import Union
from ..utils.logger import logger

@contextmanager
def atomic_write(final_path: Union[str, Path]):
    """
    原子写入上下文管理器
    保持原path_hook的完整调试逻辑
    """
    final_path = Path(final_path)
    
    logger.debug(f"[atomic_write] START - final_path: {final_path}")
    logger.debug(f"[atomic_write] File exists: {final_path.exists()}")
    
    try:
        # 创建目录
        final_path.parent.mkdir(parents=True, exist_ok=True)
        
        # 清理残留
        temp_candidates = list(final_path.parent.glob(f"{final_path.stem}{final_path.suffix}.*.tmp"))
        for temp in temp_candidates:
            try:
                temp.unlink()
                logger.debug(f"[atomic_write] Cleaned residual: {temp}")
            except OSError:
                pass
        
        # 删除已存在文件
        if final_path.exists():
            try:
                final_path.unlink()
                logger.debug(f"[atomic_write] Removed existing: {final_path}")
            except OSError:
                pass
        
        # 创建空文件
        final_path.write_bytes(b'')
        logger.debug(f"[atomic_write] Created empty file")
        
        # 返回路径供写入
        yield str(final_path)
        
        # 验证写入结果
        if not final_path.exists():
            raise RuntimeError(f"File missing: {final_path}")
        
        size = final_path.stat().st_size
        if size == 0:
            raise RuntimeError(f"Zero-byte file: {final_path}")
        
        logger.debug(f"[atomic_write] SUCCESS - size: {size}")
        
    except Exception as e:
        logger.error(f"[atomic_write] EXCEPTION: {type(e).__name__}: {e}")
        if final_path.exists():
            try:
                final_path.unlink()
            except OSError:
                pass
        raise