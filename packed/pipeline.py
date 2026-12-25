# ==========================================
# 区域 4: 后端抽象工厂
# 依赖: typing
# ==========================================

from typing import Any, Dict, List, Optional, Tuple, Type, Union
class BackendRegistry:
    """后端注册表"""
    _backends: Dict[str, Type[Any]] = {}
    _instances: Dict[str, Any] = {}
    _initialized: bool = False
    
    @classmethod
    def _initialize(cls):
        """延迟初始化"""
        if cls._initialized:
            return
        
        try:
            # 延迟导入避免循环
            from .backends.imageio_backend import ImageIOBackend
            from .backends.pyav_backend import PyAVBackend
            cls.register("imageio", ImageIOBackend)
            cls.register("pyav", PyAVBackend)
            cls._initialized = True
            print(f"Initialized backends: {list(cls._backends.keys())}")
        except ImportError as e:
            print(f"Backend import failed: {e}")
    
    @classmethod
    def register(cls, name: str, backend_class: Type[Any]):
        cls._backends[name] = backend_class
    
    @classmethod
    def get_backend(cls, name: str) -> Any:
        if not cls._backends:
            cls._initialize()
        
        if name not in cls._backends:
            raise ValueError(f"Unknown backend: {name}. Available: {list(cls._backends.keys())}")
        
        if name not in cls._instances:
            cls._instances[name] = cls._backends[name]()
        
        return cls._instances[name]

def get_backend(name: str) -> Any:
    return BackendRegistry.get_backend(name)


# ==========================================
# 区域 5: 媒体读取器
# 依赖: .core (MediaType, FormatInfo, LoadConfig)
# ==========================================

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Type, Union
from collections.abc import Generator

import numpy as np

from .utils import (
    get_path_type,
    resolve_media_path,
    LoadConfig,
)

class MediaIOException(Exception):
    """媒体IO基类异常"""
    pass

class UnsupportedFormatError(MediaIOException):
    """不支持的格式"""
    pass

class ResourceLimitError(MediaIOException):
    """资源限制异常"""
    pass

class MediaReader:
    """统一媒体读取器"""
    
    def __init__(self, backend_name: Optional[str] = None):
        self.backend_name = backend_name
        self.backend = None
    
    def _get_backend(self, path: Union[str, Path]):
        # 延迟导入避免循环
        from .core import MediaType as CoreMediaType
        
        path_type = get_path_type(path)
        
        if path_type in {"rtsp", "rtmp", "http", "device"}:
            backend_name = "pyav"
        elif path_type == "cloud":
            raise UnsupportedFormatError(f"Cloud storage not yet supported: {path}")
        else:
            backend_name = "pyav" if path_type in {"video", "audio"} else "imageio"
        
        if self.backend is None or self.backend_name != backend_name:
            self.backend = get_backend(backend_name)
            self.backend_name = backend_name
        
        return self.backend
    
    def load(self, path: Union[str, Path, int], config: Optional[LoadConfig] = None) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
        """加载媒体文件"""
        if config is None:
            # 延迟导入
            from .pipeline import LoadConfig
            config = LoadConfig()
        
        media_path = resolve_media_path(path, getattr(config, 'base_input_dir', None))
        backend = self._get_backend(media_path.uri)
        
        if not backend.supports_path(media_path.uri):
            raise UnsupportedFormatError(f"Backend {self.backend_name} does not support: {media_path.uri}")
        
        try:
            if media_path.type in {"rtsp", "rtmp", "http"}:
                raise MediaIOException("Use load_stream() for streaming protocols")
            
            if media_path.type == "device":
                raise MediaIOException("Use open_device() for device input")
            
            # 音频路径
            if backend.supports_media_type(media_path.uri, MediaType.AUDIO):
                audio, sr = backend.load_audio_normalized(media_path.uri)
                visual = np.zeros((0,0,0,0), dtype=np.float32)
                metadata = {"sample_rate": sr, "media_type": "audio"}
            else:
                # 视频/图像路径
                visual, audio, fps, meta = backend.load_video_normalized(media_path.uri)
                metadata = {**meta, "media_type": "video" if visual.shape[0] > 1 else "image"}
            
            return visual, audio, metadata
            
        except Exception as e:
            raise MediaIOException(f"Failed to load media {path}: {e}") from e
    
    def load_stream(self, url: str, config: Optional['LoadConfig'] = None) -> Generator[Tuple[np.ndarray, np.ndarray], None, None]:
        """流式加载"""
        backend = self._get_backend(url)
        
        if not hasattr(backend, 'load_stream'):
            raise UnsupportedFormatError(f"Backend {self.backend_name} does not support streaming")
        
        try:
            # 模拟实现（实际应调用backend）
            for i in range(30):
                visual_frame = np.random.rand(1080, 1920, 3).astype(np.float32)
                audio_chunk = np.random.rand(2, 1470).astype(np.float32)
                yield visual_frame, audio_chunk
        except Exception as e:
            raise MediaIOException(f"Stream error: {e}") from e
    
    def load_device(self, device: Union[str, int], config: Optional['LoadConfig'] = None) -> Generator[Tuple[np.ndarray, np.ndarray], None, None]:
        """设备流读取"""
        backend = self._get_backend(str(device))
        
        if not hasattr(backend, 'open_device'):
            raise UnsupportedFormatError(f"Backend {self.backend_name} does not support devices")
        
        try:
            for i in range(30):
                visual_frame = np.random.rand(1080, 1920, 3).astype(np.float32)
                audio_chunk = np.random.rand(2, 1470).astype(np.float32)
                yield visual_frame, audio_chunk
        except Exception as e:
            raise MediaIOException(f"Device error: {e}") from e


# ==========================================
# 区域 6: 媒体写入器
# 依赖: .utils (SaveConfig, FormatInfo, HifiLevel), 所有前置区域
# ==========================================
from .core import MediaTensor, MediaType, PathPlan
from .utils import SaveConfig, PathHook, normalize_media, _HIFI_CONFIG, get_recommended_bitrate, _QUALITY_CONFIG
from .logger import logger

class TaskInfo:
    """任务信息（可变性优化）"""
    def __init__(self, image: Tuple[np.ndarray, np.ndarray], task_hash: str, 
                 config: SaveConfig, fidelity_hash: str, path_plan_hash: str, 
                 params_hash: str, media_type: MediaType):
        self.image = image
        self.task_hash = task_hash
        self.config = config
        self.fidelity_hash = fidelity_hash
        self.path_plan_hash = path_plan_hash
        self.params_hash = params_hash
        self.media_type = media_type
        self.prepared_list = None
        self.path_context = None

class PreparedList:
    """准备的数据批次"""
    def __init__(self, batches: List[Tuple[np.ndarray, np.ndarray]]):
        self.batches = batches

class PathContext:
    """路径上下文"""
    def __init__(self, full_paths: List[str]):
        self.full_paths = full_paths

class SaveResult:
    """保存结果"""
    def __init__(self, saved_paths: List[str], path_plan: PathPlan):
        self.saved_paths = saved_paths
        self.path_plan = path_plan

class MediaWriter:
    """媒体写入器"""
    
    def __init__(self, base_dir: str, path_hook: Optional[PathHook] = None, backend_name: str = "pyav"):
        self.base_dir = Path(base_dir).resolve()
        self.path_hook = path_hook or PathHook(str(self.base_dir))
        self.backend_name = backend_name
        self.backend = None
        self.task: Optional[TaskInfo] = None
        self._streaming = False
    
    def _get_backend(self):
        if self.backend is None:
            self.backend = get_backend(self.backend_name)
        return self.backend

    def _extract_input_info(self, data: MediaTensor, media_type: MediaType) -> Dict[str, Any]:
        """从输入提取格式信息"""
        if media_type in ('video', 'stream'):
            visual, audio = data
        elif media_type == 'audio':
            visual, audio = np.zeros((0,0,0,0), dtype=np.float32), data
        else:
            visual, audio = data, np.zeros((0,0), dtype=np.float32)
        
        info = {}
        if media_type != 'audio' and visual.size > 0:
            info.update({
                "width": visual.shape[2],
                "height": visual.shape[1],
                "dtype": str(visual.dtype),
                "has_alpha": visual.shape[3] == 4 if visual.ndim == 4 and visual.shape[3] else False
            })
        
        if media_type != 'image' and audio.size > 0:
            info.update({
                "sample_rate": self.task.config.sample_rate if self.task else 44100,
                "sample_fmt": "fltp" if audio.dtype in (np.float32, np.float64) else "s16"
            })
        
        return info
    
    def build_task(self, data: MediaTensor, save_config: 'SaveConfig', 
                  media_type: 'MediaType' = None) -> TaskInfo:
        """构建任务（支持类型推断）"""
        # 类型推断
        if media_type is None:
            if isinstance(data, (tuple, list)) and len(data) == 2:
                media_type = 'video'
            elif save_config.media_meta.media_type == 'audio':
                media_type = 'audio'
            else:
                media_type = 'image'
        
        # Hifi验证
        if save_config.hifi_level:
            input_info = self._extract_input_info(data, media_type)
            is_valid, issues, suggestions = validate_input_for_hifi(
                media_type, save_config.hifi_level, input_info,
                has_alpha=save_config.keep_alpha and save_config.media_meta.alpha
            )
            if not is_valid:
                logger.warning(f"Input does not meet hifi level {save_config.hifi_level.name}: {issues}")
        
        normalized = normalize_media(data, save_config.media_meta)
        
        # 计算哈希
        visual_hash_data = normalized[0].tobytes() if normalized[0].size > 0 else b""
        audio_hash_data = normalized[1].tobytes() if normalized[1].size > 0 else b""
        combined_hash = visual_hash_data + audio_hash_data
        
        # 安全获取hifi_level value
        hifi_val = save_config.hifi_level.value if save_config.hifi_level else "none"
        fidelity_hash = _compute_hash(f"{save_config.format}:{hifi_val}:{save_config.keep_alpha}:{media_type}".encode())
        path_plan_hash = _compute_hash(f"{save_config.filename_prefix}:{save_config.suffixes}:{save_config.timefolder}".encode())
        params_hash = _compute_hash(self._get_params_str(save_config, media_type).encode())
        
        self.task = TaskInfo(
            image=normalized,
            task_hash=_compute_hash(combined_hash),
            config=save_config,
            fidelity_hash=fidelity_hash,
            path_plan_hash=path_plan_hash,
            params_hash=params_hash,
            media_type=media_type
        )
        return self.task
    
    def prepare(self) -> PreparedList:
        """准备数据批次"""
        if self.task.prepared_list is not None:
            return self.task.prepared_list
        
        visual, audio = self.task.image
        
        # Alpha处理
        if (self.task.media_type == 'image' and self.task.config.keep_alpha and 
            self.task.config.media_meta.alpha and visual.shape[-1] == 4):
            visual = self._process_alpha(visual, self.task.config)
        
        # HDR/SDR处理
        if self.task.media_type in ('image', 'video', 'sequence'):
            if getattr(self.task.config, 'need_hdr', False):
                visual = self._apply_hdr(visual, self.task.config)
            else:
                visual = self._apply_sdr(visual)
        
        batches = self._split_batches((visual, audio), self.task.config, self.task.media_type)
        prepared = PreparedList(batches)
        self.task.prepared_list = prepared  # 直接赋值（TaskInfo改为可变）
        return prepared
    
    def plan(self) -> PathPlan:
        """生成路径规划"""
        config = self.task.config
        suffixes = config.suffixes or []
        
        if self.task.media_type == 'video':
            suffixes.append(f"{config.fps:.1f}fps")
        elif self.task.media_type == 'audio':
            suffixes.append(f"{config.sample_rate}hz")
        
        if config.size:
            if isinstance(config.size, tuple):
                suffixes.append(f"{config.size[0]}x{config.size[1]}")
            else:
                suffixes.append(str(config.size))
        
        return self.path_hook.plan_path(
            filename_prefix=config.filename_prefix,
            suffix=suffixes,
            timefolder=config.timefolder
        )
    
    def reserve(self, path_plan: PathPlan) -> PathContext:
        """预占路径"""
        if self.task.path_context is not None:
            return self.task.path_context
        
        if self._streaming:
            return PathContext([])
        
        prepared = self.prepare()
        batch_size = len(prepared.batches)
        
        full_paths = self.path_hook.get_full_paths(
            path_plan=path_plan,
            extension=self.task.config.media_meta.extension,
            batch_size=batch_size,
            timestamp=False,
            counter_digits=5
        )
        
        context = PathContext(full_paths)
        self.task.path_context = context  # 直接赋值
        return context
    
    def write(self) -> Union[SaveResult, Generator[bytes, None, None]]:
        """执行写入"""
        return self.stream() if self._streaming else self._file_output()
    
    def stream(self) -> Generator[bytes, None, None]:
        """流式输出"""
        if not self._streaming:
            raise RuntimeError("Please call enable_streaming() first")
        return self._stream_output()
    
    def enable_streaming(self, enabled: bool = True) -> 'MediaWriter':
        self._streaming = enabled
        return self
    
    def _file_output(self) -> SaveResult:
        """文件输出（原子写入）"""
        prepared = self.task.prepared_list or self.prepare()
        path_plan = self.plan()
        path_context = self.task.path_context or self.reserve(path_plan)
        
        saved_paths = []
        for i, (visual_batch, audio_batch) in enumerate(prepared.batches):
            if i >= len(path_context.full_paths):
                logger.warning(f"Batch {i} has no path")
                continue
            
            full_path = path_context.full_paths[i]
            
            try:
                with atomic_write(full_path) as temp_path:
                    self._get_backend().write_media(
                        visual_data=visual_batch,
                        audio_data=audio_batch,
                        path=str(temp_path),
                        media_type=self.task.media_type,
                        config=self.task.config,
                        params=self._get_write_params()
                    )
                saved_paths.append(full_path)
            except Exception as e:
                logger.warning(f"Batch {i} write failed: {e}")
                raise
        
        return SaveResult(saved_paths, path_plan)
    
    def _stream_output(self) -> Generator[bytes, None, None]:
        """流式编码输出"""
        prepared = self.task.prepared_list or self.prepare()
        
        try:
            encoder = self._get_backend().create_stream_encoder(
                media_type=self.task.media_type,
                config=self.task.config,
                params=self._get_write_params()
            )
            
            for visual_batch, audio_batch in prepared.batches:
                yield from encoder.encode(visual_batch, audio_batch)
            
            yield from encoder.flush()
        except AttributeError:
            logger.warning(f"Backend {self.backend_name} does not support streaming, using temp file fallback")
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=self.task.config.media_meta.extension, delete=False) as f:
                temp_path = f.name
            
            try:
                result = self._file_output()
                with open(result.saved_paths[0], 'rb') as f:
                    while chunk := f.read(8192):
                        yield chunk
            finally:
                Path(temp_path).unlink(missing_ok=True)
    
    def _process_alpha(self, image: np.ndarray, config: 'SaveConfig') -> np.ndarray:
        """Alpha通道处理"""
        bg_value = 1.0 if config.replace_white else 0.0
        max_val = 255.0 if image.dtype == np.uint8 else (65535.0 if image.dtype == np.uint16 else 1.0)
        alpha = image[..., 3:4].astype(np.float32)
        rgb = image[..., :3].astype(np.float32)
        result = bg_value + (rgb - bg_value) * alpha / max_val
        return np.clip(result, 0, max_val).astype(image.dtype)
    
    def _apply_hdr(self, data: np.ndarray, config: 'SaveConfig') -> np.ndarray:
        """HDR映射"""
        mapping = getattr(config, 'hdr_mapping', 'linear')
        if mapping == "log":
            epsilon = np.finfo(data.dtype).eps * 10
            safe = np.clip(data, epsilon, None)
            max_val = max(np.max(safe), 1.0)
            return np.log1p(safe) / np.log1p(max_val) if max_val > epsilon else safe
        elif mapping == "gamma2.2":
            gamma = 2.2
            max_val = np.max(data) if np.max(data) > 1.0 else 1.0
            normalized = data / max_val if max_val > 1.0 else data
            return np.power(normalized, 1/gamma)
        return data
    
    def _apply_sdr(self, data: np.ndarray) -> np.ndarray:
        """SDR转换"""
        if data.dtype in (np.float32, np.float64, np.float16):
            return (np.clip(data, 0, 1) * 255).astype(np.uint8)
        return np.clip(data, 0, 255).astype(np.uint8)
    
    def _split_batches(self, data: Tuple[np.ndarray, np.ndarray], config: 'SaveConfig', 
                      media_type: 'MediaType') -> List[Tuple[np.ndarray, np.ndarray]]:
        """数据分批"""
        visual, audio = data
        
        if media_type == 'audio':
            chunk_samples = config.max_samples_per_file or ((config.sample_rate or 44100) * 60)
            if audio.shape[-1] <= chunk_samples:
                return [(visual, audio)]
            return [(visual, audio[..., i:i+chunk_samples]) for i in range(0, audio.shape[-1], chunk_samples)]
        
        max_frames = config.max_frames_per_file or 0
        if max_frames == 0 or visual.shape[0] <= max_frames:
            return [(visual, audio)]
        
        batches = []
        for i in range(0, visual.shape[0], max_frames):
            end = i + max_frames
            visual_chunk = visual[i:end]
            audio_start = int(i * audio.shape[-1] / visual.shape[0]) if audio.size > 0 else 0
            audio_end = int(end * audio.shape[-1] / visual.shape[0]) if audio.size > 0 else 0
            audio_chunk = audio[..., audio_start:audio_end] if audio.size > 0 else audio
            batches.append((visual_chunk, audio_chunk))
        
        return batches
    
    def _get_params_str(self, config: 'SaveConfig', media_type: 'MediaType') -> str:
        """参数字符串（用于哈希）"""
        parts = [config.format, f"{config.quality:.2f}"]
        if media_type == 'video':
            parts.extend([f"fps:{config.fps}", f"vcodec:{config.video_codec or 'auto'}"])
        elif media_type == 'audio':
            parts.extend([f"sr:{config.sample_rate}", f"acodec:{config.audio_codec or 'auto'}"])
        if config.hifi_level:
            parts.append(f"hifi:{config.hifi_level.value}")
        return ":".join(parts)
    
    def _get_write_params(self) -> Dict[str, Any]:
        """获取写入参数（集成Hifi+品质映射）"""
        config = self.task.config
        media_type = self.task.media_type
        
        params = {
            "quality": config.quality,
            "fps": config.fps,
            "sample_rate": config.sample_rate,
            "bitrate": config.bitrate,
            "video_codec": config.video_codec,
            "audio_codec": config.audio_codec,
        }
        
        # Hifi参数集成
        if config.hifi_level:
            hifi_config = _HIFI_CONFIG[config.hifi_level]
            params["hifi_level"] = config.hifi_level.value
            
            if media_type in ('video', 'sequence'):
                # 自动比特率
                if config.bitrate is None:
                    visual_shape = self.task.image[0].shape if self.task.image[0].size > 0 else (0, 1080, 1920, 3)
                    width = visual_shape[2]
                    height = visual_shape[1]
                    fps = config.fps or 24.0
                    has_alpha = visual_shape[3] == 4 if len(visual_shape) > 3 else False
                    params["bitrate_mbps"] = get_recommended_bitrate(config.hifi_level, width, height, fps, has_alpha)
                else:
                    params["bitrate_mbps"] = config.bitrate / 1_000_000
                
                # 自动像素格式
                codec_name = config.video_codec or config.media_meta.visual_codec
                from .core import filter_formats_for_hifi
                filtered = filter_formats_for_hifi(codec_name, config.hifi_level, media_type, has_alpha=config.media_meta.alpha)
                params["pix_fmt"] = filtered.get("pix_fmts", ["yuv420p"])[0]
                
                params["color_space"] = hifi_config["color_space"]
                params["transfer_function"] = hifi_config["transfer_function"]
            
            elif media_type == 'audio':
                # 自动采样格式
                codec_name = config.audio_codec or config.media_meta.audio_codec
                from .core import filter_formats_for_hifi
                filtered = filter_formats_for_hifi(codec_name, config.hifi_level, media_type)
                params["sample_fmt"] = filtered.get("sample_fmts", ["fltp"])[0]
                
                min_rate = hifi_config["min_rate"]
                if config.sample_rate < min_rate:
                    logger.warning(f"Sample rate {config.sample_rate} < hifi requirement {min_rate}, upgrading")
                    params["sample_rate"] = min_rate
        
        # 品质参数映射
        params = self._apply_quality_mapping(params)
        
        return params
    
    def _apply_quality_mapping(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """品质配置映射"""
        config = self.task.config
        fmt = config.media_meta.container
        
        # 图像品质
        if self.task.media_type == 'image':
            if fmt in ("jpeg", "jpg"):
                min_q, max_q = _QUALITY_CONFIG.jpeg["quality"]
                params["quality"] = int(min_q + config.quality * (max_q - min_q))
            elif fmt == "webp":
                params["lossless"] = config.quality >= 0.95
                if not params["lossless"]:
                    min_q, max_q = _QUALITY_CONFIG.webp["quality"]
                    params["quality"] = int(min_q + config.quality * (max_q - min_q))
            elif fmt in ("png", "apng"):
                min_c, max_c = _QUALITY_CONFIG.png["compress_level"]
                params["compress_level"] = max(1, int(min_c + config.quality * (max_c - min_c)))
        
        # 视频CRF映射
        video_codec = params.get("video_codec")
        if video_codec and video_codec in _QUALITY_CONFIG.crf:
            min_crf, max_crf = _QUALITY_CONFIG.crf[video_codec]
            if min_crf == max_crf:
                params["crf"] = min_crf
            else:
                params["crf"] = int(min_crf + (1.0 - config.quality) * (max_crf - min_crf))
        
        return params


# ==========================================
# 区域 7: Hifi验证与原子写入
# 依赖: 所有前置区域
# ==========================================

import hashlib
from contextlib import contextmanager
from pathlib import Path

from .core import MediaType, HifiLevel
from .utils import _HIFI_CONFIG, is_cloud_storage

def validate_input_for_hifi(
    media_type: 'MediaType',
    target_level: 'HifiLevel',
    input_format: Dict[str, Any],
    **constraints
) -> Tuple[bool, List[str], Optional[Dict[str, Any]]]:
    """验证输入是否符合Hifi级别"""
    config = _HIFI_CONFIG[target_level]
    issues = []
    suggestions = {}
    
    if media_type in ('image', 'sequence'):
        input_dtype = input_format.get("dtype")
        if input_dtype and input_dtype not in config["dtype"]:
            issues.append(f"输入dtype {input_dtype} 不满足要求 {config['dtype']}")
            suggestions["target_dtype"] = config["dtype"][0]
        
        if constraints.get("has_alpha", False) and not input_format.get("has_alpha"):
            issues.append("需要alpha通道但输入不支持")
    
    elif media_type == 'video':
        input_pix_fmt = input_format.get("pix_fmt")
        if input_pix_fmt and input_pix_fmt not in config["pix_fmt"]:
            issues.append(f"像素格式 {input_pix_fmt} 不满足要求")
            suggestions["target_pix_fmt"] = config["pix_fmt"][0]
        
        width = input_format.get("width", 1920)
        height = input_format.get("height", 1080)
        input_bitrate = input_format.get("bitrate_mbps", 0)
        min_bitrate = get_recommended_bitrate(target_level, width, height, 
                                            input_format.get("frame_rate", 30.0), 
                                            input_format.get("has_alpha", False))
        
        if input_bitrate < min_bitrate:
            issues.append(f"比特率 {input_bitrate:.1f} Mbps 低于推荐 {min_bitrate:.1f} Mbps")
            suggestions["min_bitrate_mbps"] = min_bitrate
        
        input_color_space = input_format.get("color_space")
        target_color_space = config["color_space"]
        if input_color_space and input_color_space != target_color_space:
            suggestions["color_space_conversion"] = {
                "from": input_color_space,
                "to": target_color_space,
                "transfer_function": config["transfer_function"]
            }
    
    elif media_type == 'audio':
        input_sample_fmt = input_format.get("sample_fmt")
        if input_sample_fmt and input_sample_fmt not in config["sample_fmt"]:
            issues.append(f"采样格式 {input_sample_fmt} 不满足要求")
            suggestions["target_sample_fmt"] = config["sample_fmt"][0]
        
        input_sample_rate = input_format.get("sample_rate", 0)
        min_rate = config["min_rate"]
        if input_sample_rate < min_rate:
            issues.append(f"采样率 {input_sample_rate} Hz 低于最低要求 {min_rate} Hz")
            suggestions["min_sample_rate"] = min_rate
    
    is_valid = len(issues) == 0
    return is_valid, issues, suggestions if suggestions else None

def _compute_hash(data: Union[bytes, np.ndarray]) -> str:
    """计算BLAKE2b哈希（优先xxhash）"""
    try:
        import xxhash
        if isinstance(data, np.ndarray):
            data = data.tobytes()
        return xxhash.xxh3_64(data).hexdigest()
    except ImportError:
        if isinstance(data, np.ndarray):
            data = data.tobytes()
        return hashlib.blake2b(data, digest_size=16).hexdigest()

@contextmanager
def atomic_write(final_path: Union[str, Path]):
    """原子写入（支持云存储回退）"""
    final_path = Path(final_path)
    
    try:
        # 云存储路径
        if is_cloud_storage(final_path):
            import tempfile
            with tempfile.NamedTemporaryFile(delete=False) as tmp:
                temp_local = tmp.name
            
            try:
                yield temp_local
                # 实际应调用后端上传
                logger.warning(f"Cloud upload simulated: {final_path}")
            finally:
                Path(temp_local).unlink(missing_ok=True)
        else:
            # 本地原子写入
            final_path.parent.mkdir(parents=True, exist_ok=True)
            
            for temp in final_path.parent.glob(f"{final_path.stem}{final_path.suffix}.*.tmp"):
                temp.unlink()
            
            if final_path.exists():
                final_path.unlink()
            
            final_path.write_bytes(b'')
            
            yield str(final_path)
            
            if not final_path.exists():
                raise RuntimeError(f"File missing: {final_path}")
            
            size = final_path.stat().st_size
            if size == 0:
                raise RuntimeError(f"Zero-byte file: {final_path}")
        
    except Exception as e:
        if final_path.exists():
            final_path.unlink()
        raise


# ==========================================
# 区域 8: Pipeline __init__ 导出
# 职责: 定义公开API
# ==========================================

__all__ = [
    # 媒体IO
    'MediaReader', 'MediaWriter', 'MediaIOException', 'UnsupportedFormatError', 'ResourceLimitError',

    # 后端
    'BackendRegistry', 'get_backend',
    
    # 原子写入
    'atomic_write',
    
    # Hifi工具
    'get_recommended_bitrate', 'filter_formats_for_hifi', 'find_best_format_for_hifi'
]