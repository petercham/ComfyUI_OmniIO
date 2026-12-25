import os
import re
import sys
from pathlib import Path
from typing import Union, List, Iterator, Optional, Any, Dict, Tuple
from enum import Enum
import warnings
from collections import Counter

# 可选导入，用户可根据需要安装
try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    NUMPY_AVAILABLE = False
    np = None

try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False
    torch = None

try:
    import av
    PYAV_AVAILABLE = True
except ImportError:
    PYAV_AVAILABLE = False
    av = None

try:
    import imageio.v3 as iio
    IMAGEIO_AVAILABLE = True
except ImportError:
    IMAGEIO_AVAILABLE = False
    iio = None


class MediaType(Enum):
    """媒体类型枚举"""
    UNKNOWN = "unknown"
    SINGLE_IMAGE = "single_image"
    IMAGE_SEQUENCE = "image_sequence"
    VIDEO_FILE = "video_file"
    AUDIO_FILE = "audio_file"
    STREAMING_URL = "streaming_url"
    DEVICE_INPUT = "device_input"  # 摄像头、麦克风等设备
    DIRECTORY = "directory"
    FILE_LIST = "file_list"
    MEMORY_BUFFER = "memory_buffer"  # 内存缓冲区
    RAW_BYTES = "raw_bytes"  # 原始字节数据


class OutputFormat(Enum):
    """输出格式枚举"""
    FILTER = "filter"  # AVFrame for FilterGraph
    NUMPY = "numpy"    # numpy.ndarray
    TORCH = "torch"    # torch.Tensor


class InputSourceDetector:
    """输入源检测器，智能识别输入源类型"""
    
    # 视频文件扩展名
    VIDEO_EXTENSIONS = {
        '.mp4', '.avi', '.mov', '.mkv', '.flv', '.wmv', '.webm', '.m4v', '.mpg', '.mpeg',
        '.3gp', '.mts', '.m2ts', '.ts', '.vob', '.ogv', '.mxf'
    }
    
    # 图像文件扩展名
    IMAGE_EXTENSIONS = {
        '.png', '.jpg', '.jpeg', '.tiff', '.tif', '.bmp', '.gif', '.webp', 
        '.ppm', '.pgm', '.pbm', '.ico', '.svg', '.exr', '.hdr', '.jp2'
    }
    
    # 音频文件扩展名
    AUDIO_EXTENSIONS = {
        '.mp3', '.wav', '.flac', '.aac', '.ogg', '.m4a', '.wma', '.opus'
    }
    
    # 流媒体协议前缀
    STREAMING_PROTOCOLS = {
        'rtmp://', 'rtsp://', 'http://', 'https://', 'udp://', 'tcp://',
        'srt://', 'rtp://', 'rtmp://', 'rtsps://', 'rtmps://', 'hls://',
        'dash://', 'mms://', 'mmsh://'
    }
    
    # 设备输入模式 (不同平台的设备标识符)
    DEVICE_PATTERNS = {
        # Linux视频设备
        r'^/dev/video\d+$',
        r'^video=\d+$',
        r'^/dev/v4l/video\d+$',
        
        # Windows DirectShow设备
        r'^video=Integrated Camera$',
        r'^video=USB Camera$',
        r'^audio=Microphone$',
        
        # macOS AVFoundation设备
        r'^\d+:\d+$',  # 如 "0:0" 表示第一个视频设备
        r'^FaceTime HD Camera$',
        r'^Built-in Microphone$',
        
        # 通用设备模式
        r'^\d+$',  # 纯数字，可能是设备索引
        r'^@device_pnp_\\?\\\\.*$',
    }
    
    @classmethod
    def detect_media_type(cls, source: Any) -> MediaType:
        """
        检测输入源类型
        
        Args:
            source: 输入源，可以是文件路径、目录、URL、文件列表、设备标识符、字节数据等
            
        Returns:
            MediaType: 检测到的媒体类型
        """
        # 1. 检查是否是字节数据或内存缓冲区
        if isinstance(source, (bytes, bytearray, memoryview)):
            return MediaType.RAW_BYTES
        
        # 2. 检查是否是类文件对象（有read方法）
        if hasattr(source, 'read'):
            if hasattr(source, 'fileno'):
                # 是文件对象
                return MediaType.VIDEO_FILE
            else:
                # 是类文件对象，但不是真实文件
                return MediaType.MEMORY_BUFFER
        
        # 3. 如果source是字符串
        if isinstance(source, str):
            # 检查是否是流媒体URL
            lower_source = source.lower()
            for protocol in cls.STREAMING_PROTOCOLS:
                if lower_source.startswith(protocol):
                    return MediaType.STREAMING_URL
            
            # 检查是否是设备输入
            for pattern in cls.DEVICE_PATTERNS:
                if re.match(pattern, source, re.IGNORECASE):
                    return MediaType.DEVICE_INPUT
            
            # 检查文件或目录路径
            try:
                path = Path(source)
            except:
                # 不是有效路径，可能是设备标识符或其他
                return MediaType.UNKNOWN
            
            if path.exists():
                if path.is_dir():
                    # 如果是目录，检查是否包含图像序列
                    image_files = [f for f in path.iterdir() 
                                 if f.suffix.lower() in cls.IMAGE_EXTENSIONS]
                    if image_files:
                        return MediaType.IMAGE_SEQUENCE
                    return MediaType.DIRECTORY
                
                # 是文件，检查扩展名
                ext = path.suffix.lower()
                if ext in cls.VIDEO_EXTENSIONS:
                    return MediaType.VIDEO_FILE
                elif ext in cls.IMAGE_EXTENSIONS:
                    return MediaType.SINGLE_IMAGE
                elif ext in cls.AUDIO_EXTENSIONS:
                    return MediaType.AUDIO_FILE
            else:
                # 文件不存在，可能是设备标识符、格式字符串或无效路径
                # 检查是否有常见的视频/音频格式扩展名
                if '.' in source:
                    ext = Path(source).suffix.lower()
                    if ext in cls.VIDEO_EXTENSIONS:
                        return MediaType.VIDEO_FILE
                    elif ext in cls.IMAGE_EXTENSIONS:
                        return MediaType.SINGLE_IMAGE
                    elif ext in cls.AUDIO_EXTENSIONS:
                        return MediaType.AUDIO_FILE
        
        # 4. 如果是列表或元组
        elif isinstance(source, (list, tuple)):
            if len(source) == 0:
                return MediaType.UNKNOWN
            
            # 检查第一个元素
            first_item = source[0]
            if isinstance(first_item, (str, Path)):
                try:
                    first_path = Path(first_item)
                    if first_path.suffix.lower() in cls.IMAGE_EXTENSIONS:
                        return MediaType.IMAGE_SEQUENCE
                    elif first_path.suffix.lower() in cls.VIDEO_EXTENSIONS:
                        return MediaType.FILE_LIST
                except:
                    pass
            return MediaType.FILE_LIST
        
        # 5. 如果已经是Path对象
        elif isinstance(source, Path):
            return cls.detect_media_type(str(source))
        
        # 6. 检查是否是数字（可能是设备索引）
        elif isinstance(source, (int, float)):
            return MediaType.DEVICE_INPUT
        
        return MediaType.UNKNOWN
    
    @classmethod
    def extract_sequence_pattern(cls, file_list: List[Union[str, Path]]) -> Optional[str]:
        """
        从文件列表中提取序列模式
        
        Args:
            file_list: 文件路径列表
            
        Returns:
            序列模式字符串，如 "frame_%04d.png"，如果没有明显模式则返回None
        """
        if not file_list or len(file_list) < 2:
            return None
        
        # 转换为Path对象并排序
        paths = [Path(f) for f in file_list]
        paths = sorted(paths, key=lambda x: x.name)
        
        # 提取公共前缀和后缀
        first = paths[0]
        last = paths[-1]
        
        # 找到公共前缀
        prefix = os.path.commonprefix([p.name for p in paths])
        
        # 提取数字部分
        pattern_parts = []
        for p in paths[:3]:  # 检查前几个文件
            name = p.stem
            # 查找数字
            numbers = re.findall(r'\d+', name)
            if numbers:
                # 找到最后一个数字（通常是最有意义的）
                last_num = numbers[-1]
                idx = name.rfind(last_num)
                if idx != -1:
                    prefix_part = name[:idx]
                    suffix_part = name[idx + len(last_num):]
                    pattern = f"{prefix_part}%0{len(last_num)}d{suffix_part}{p.suffix}"
                    pattern_parts.append(pattern)
        
        if pattern_parts:
            # 返回最常见的模式
            counter = Counter(pattern_parts)
            return counter.most_common(1)[0][0]
        
        return None
    
    @classmethod
    def get_device_input_format(cls, source: Any, platform: str = None) -> Tuple[Optional[str], Dict[str, Any]]:
        """
        获取设备输入所需的格式和参数
        
        Args:
            source: 设备输入源
            platform: 平台标识，可选（'linux', 'windows', 'darwin'）
            
        Returns:
            (format_str, options_dict): 格式字符串和参数字典
        """
        if platform is None:
            platform = sys.platform
        
        options = {}
        
        if isinstance(source, str):
            # 根据不同平台和设备模式确定格式
            if platform.startswith('linux'):
                # Linux: 通常使用v4l2
                if source.isdigit():
                    # 数字索引，如 "0"
                    return 'video4linux2', {'video_device': f'/dev/video{source}'}
                elif source.startswith('/dev/video'):
                    return 'video4linux2', {'video_device': source}
                else:
                    return 'video4linux2', {'video_device': source}
            
            elif platform.startswith('win'):
                # Windows: 使用dshow
                if source.isdigit():
                    return 'dshow', {'video': f'video={source}'}
                else:
                    return 'dshow', {'video': source}
            
            elif platform.startswith('darwin'):
                # macOS: 使用avfoundation
                if ':' in source or source.isdigit():
                    return 'avfoundation', {'video': source}
                else:
                    return 'avfoundation', {'video': source}
        
        elif isinstance(source, int):
            # 数字设备索引
            if platform.startswith('linux'):
                return 'video4linux2', {'video_device': f'/dev/video{source}'}
            elif platform.startswith('win'):
                return 'dshow', {'video': f'video={source}'}
            elif platform.startswith('darwin'):
                return 'avfoundation', {'video': f'{source}:0'}
        
        return None, {}


class BaseMediaReader:
    """媒体读取器基类"""
    
    def __init__(self, source: Any, output_format: OutputFormat = OutputFormat.NUMPY, **kwargs):
        """
        初始化媒体读取器
        
        Args:
            source: 输入源
            output_format: 输出格式
            **kwargs: 其他参数
        """
        self.source = source
        self.output_format = output_format
        self.kwargs = kwargs
        
        # 如果用户指定了media_type，使用用户指定的，否则自动检测
        self.media_type = kwargs.get('media_type')
        if self.media_type is None:
            self.media_type = InputSourceDetector.detect_media_type(source)
        elif isinstance(self.media_type, str):
            self.media_type = MediaType(self.media_type)
        
        # 检查必要的库
        self._check_dependencies()
    
    def _check_dependencies(self):
        """检查必要的依赖库"""
        if self.output_format == OutputFormat.NUMPY and not NUMPY_AVAILABLE:
            raise ImportError("numpy is required for NUMPY output format")
        
        if self.output_format == OutputFormat.TORCH and not TORCH_AVAILABLE:
            raise ImportError("torch is required for TORCH output format")
    
    def read_frame(self, index: Optional[int] = None) -> Any:
        """读取一帧数据"""
        raise NotImplementedError
    
    def __iter__(self) -> Iterator[Any]:
        """迭代器"""
        raise NotImplementedError
    
    def __len__(self) -> int:
        """返回帧数（如果可计算）"""
        raise NotImplementedError
    
    def get_info(self) -> Dict[str, Any]:
        """获取媒体信息"""
        return {
            "media_type": self.media_type.value if isinstance(self.media_type, MediaType) else str(self.media_type),
            "source": str(self.source),
            "output_format": self.output_format.value
        }


class ImageIOReader(BaseMediaReader):
    """基于imageio的读取器，主要用于图像和图像序列"""
    
    def __init__(self, source: Any, output_format: OutputFormat = OutputFormat.NUMPY, **kwargs):
        super().__init__(source, output_format, **kwargs)
        
        if not IMAGEIO_AVAILABLE:
            raise ImportError("imageio is required for ImageIOReader")
        
        # 初始化文件列表
        self._init_file_list()
        self.current_idx = 0
    
    def _init_file_list(self):
        """初始化文件列表"""
        if self.media_type == MediaType.SINGLE_IMAGE:
            self.file_list = [self.source]
        elif self.media_type == MediaType.IMAGE_SEQUENCE:
            if isinstance(self.source, (list, tuple)):
                self.file_list = list(self.source)
            else:
                # 扫描目录
                path = Path(self.source)
                image_exts = InputSourceDetector.IMAGE_EXTENSIONS
                files = sorted([f for f in path.iterdir() 
                              if f.suffix.lower() in image_exts])
                self.file_list = [str(f) for f in files]
        else:
            raise ValueError(f"Unsupported media type for ImageIOReader: {self.media_type}")
    
    def read_frame(self, index: Optional[int] = None) -> Any:
        """读取一帧图像"""
        if index is not None:
            idx = index
        else:
            idx = self.current_idx
            self.current_idx += 1
        
        if idx >= len(self.file_list):
            raise StopIteration
        
        # 使用imageio读取图像
        file_path = self.file_list[idx]
        np_array = iio.imread(file_path)
        
        # 根据输出格式转换
        if self.output_format == OutputFormat.NUMPY:
            return np_array
        
        elif self.output_format == OutputFormat.TORCH:
            if not TORCH_AVAILABLE:
                raise ImportError("torch is required for TORCH output format")
            
            # 转换为torch tensor
            tensor = torch.from_numpy(np_array)
            
            # 调整维度顺序 (H, W, C) -> (C, H, W)
            if tensor.dim() == 3:
                tensor = tensor.permute(2, 0, 1)
            
            # 如果是uint8，转换为float并归一化
            if tensor.dtype == torch.uint8:
                tensor = tensor.float() / 255.0
            
            return tensor
        
        elif self.output_format == OutputFormat.FILTER:
            if not PYAV_AVAILABLE:
                raise ImportError("av (pyav) is required for FILTER output format")
            
            # 转换为AVFrame
            # 注意：imageio读取的是RGB格式，需要转换为AVFrame
            height, width = np_array.shape[:2]
            
            # 创建AVFrame
            frame = av.VideoFrame(width=width, height=height, format='rgb24')
            
            # 将数据复制到frame
            frame.planes[0].update(np_array.tobytes())
            
            return frame
        
        else:
            raise ValueError(f"Unsupported output format: {self.output_format}")
    
    def __iter__(self) -> Iterator[Any]:
        self.current_idx = 0
        return self
    
    def __next__(self) -> Any:
        try:
            return self.read_frame()
        except StopIteration:
            raise StopIteration
    
    def __len__(self) -> int:
        return len(self.file_list)
    
    def get_info(self) -> Dict[str, Any]:
        info = super().get_info()
        
        if self.file_list:
            # 读取第一张图片获取信息
            try:
                first_frame = iio.imread(self.file_list[0])
                info.update({
                    "frame_count": len(self.file_list),
                    "height": first_frame.shape[0],
                    "width": first_frame.shape[1],
                    "channels": first_frame.shape[2] if len(first_frame.shape) > 2 else 1,
                    "file_list": self.file_list
                })
            except:
                pass
        
        return info


class PyAVReader(BaseMediaReader):
    """基于pyav的读取器，主要用于视频、音频、流媒体和设备输入"""
    
    def __init__(self, source: Any, output_format: OutputFormat = OutputFormat.FILTER, **kwargs):
        super().__init__(source, output_format, **kwargs)
        
        if not PYAV_AVAILABLE:
            raise ImportError("av (pyav) is required for PyAVReader")
        
        # 设备输入参数
        self.container_options = kwargs.get('container_options', {})
        self.device_format = kwargs.get('device_format')
        self.device_options = kwargs.get('device_options', {})
        
        # 打开容器
        self.container = self._open_container()
        
        # 选择流
        self.video_stream = None
        self.audio_stream = None
        
        if len(self.container.streams.video) > 0:
            self.video_stream = self.container.streams.video[0]
            self.video_stream.thread_type = 'AUTO'
        
        if len(self.container.streams.audio) > 0:
            self.audio_stream = self.container.streams.audio[0]
        
        # 解码器迭代器
        self.decoder = None
        self._init_decoder()
    
    def _open_container(self):
        """打开输入容器，支持文件、URL、设备等多种输入"""
        try:
            if self.media_type == MediaType.DEVICE_INPUT:
                # 设备输入
                if self.device_format:
                    # 用户指定了设备格式
                    options = {**self.device_options, **self.container_options}
                    return av.open(self.source, format=self.device_format, options=options)
                else:
                    # 自动检测设备格式
                    device_format, device_options = InputSourceDetector.get_device_input_format(self.source)
                    if device_format:
                        options = {**device_options, **self.container_options}
                        return av.open(self.source, format=device_format, options=options)
                    else:
                        # 让pyav自动尝试
                        return av.open(str(self.source), options=self.container_options)
            
            elif self.media_type == MediaType.STREAMING_URL:
                # 流媒体URL，设置适当的选项
                streaming_options = {
                    'rtsp_transport': 'tcp',  # 使用TCP传输，更稳定
                    'stimeout': '5000000',     # 5秒超时
                    'max_delay': '500000',     # 最大延迟500ms
                }
                options = {**streaming_options, **self.container_options}
                return av.open(str(self.source), options=options)
            
            elif self.media_type in [MediaType.MEMORY_BUFFER, MediaType.RAW_BYTES]:
                # 内存缓冲区或字节数据
                if isinstance(self.source, (bytes, bytearray, memoryview)):
                    # 字节数据
                    return av.open(av.io.BytesIO(self.source), options=self.container_options)
                else:
                    # 类文件对象
                    return av.open(self.source, options=self.container_options)
            
            else:
                # 普通文件
                return av.open(str(self.source), options=self.container_options)
        
        except Exception as e:
            raise IOError(f"Failed to open input source: {e}")
    
    def _init_decoder(self):
        """初始化解码器迭代器"""
        if self.video_stream:
            self.decoder = self.container.decode(video=0)
        elif self.audio_stream:
            self.decoder = self.container.decode(audio=0)
        else:
            raise ValueError("No video or audio stream found")
    
    def read_frame(self, index: Optional[int] = None) -> Any:
        """读取一帧"""
        if index is not None:
            # 对于随机访问，需要重新定位（简化实现）
            warnings.warn("Random frame access not efficiently supported, seeking to start")
            self.container.seek(0)
            self._init_decoder()
            
            for _ in range(index):
                try:
                    next(self.decoder)
                except StopIteration:
                    break
        
        try:
            frame = next(self.decoder)
        except StopIteration:
            raise StopIteration
        
        # 根据输出格式转换
        if self.output_format == OutputFormat.FILTER:
            return frame
        
        elif self.output_format == OutputFormat.NUMPY:
            if not NUMPY_AVAILABLE:
                raise ImportError("numpy is required for NUMPY output format")
            
            # 转换为numpy数组
            if isinstance(frame, av.VideoFrame):
                # 视频帧
                if frame.format.name == 'rgb24':
                    np_array = frame.to_ndarray(format='rgb24')
                else:
                    # 转换为RGB
                    np_array = frame.reformat(format='rgb24').to_ndarray()
                return np_array
            else:
                # 音频帧
                return frame.to_ndarray()
        
        elif self.output_format == OutputFormat.TORCH:
            if not TORCH_AVAILABLE:
                raise ImportError("torch is required for TORCH output format")
            
            # 先转换为numpy
            if isinstance(frame, av.VideoFrame):
                if frame.format.name == 'rgb24':
                    np_array = frame.to_ndarray(format='rgb24')
                else:
                    np_array = frame.reformat(format='rgb24').to_ndarray()
                
                # 转换为torch tensor
                tensor = torch.from_numpy(np_array)
                
                # 调整维度顺序 (H, W, C) -> (C, H, W)
                if tensor.dim() == 3:
                    tensor = tensor.permute(2, 0, 1)
                
                # 如果是uint8，转换为float并归一化
                if tensor.dtype == torch.uint8:
                    tensor = tensor.float() / 255.0
                
                return tensor
            else:
                # 音频帧
                np_array = frame.to_ndarray()
                return torch.from_numpy(np_array)
        
        else:
            raise ValueError(f"Unsupported output format: {self.output_format}")
    
    def __iter__(self) -> Iterator[Any]:
        # 重置解码器
        self.container.seek(0)
        self._init_decoder()
        return self
    
    def __next__(self) -> Any:
        try:
            return self.read_frame()
        except StopIteration:
            raise StopIteration
    
    def __len__(self) -> int:
        """返回帧数（如果可获取）"""
        if self.video_stream:
            return self.video_stream.frames
        return 0
    
    def get_info(self) -> Dict[str, Any]:
        info = super().get_info()
        
        if self.video_stream:
            info.update({
                "width": self.video_stream.width,
                "height": self.video_stream.height,
                "pix_fmt": str(self.video_stream.pix_fmt),
                "frame_rate": float(self.video_stream.average_rate or self.video_stream.base_rate),
                "frames": self.video_stream.frames,
                "duration": float(self.video_stream.duration * self.video_stream.time_base),
                "codec": self.video_stream.codec_context.name,
            })
        
        if self.audio_stream:
            info.update({
                "audio_channels": self.audio_stream.channels,
                "audio_sample_rate": self.audio_stream.sample_rate,
                "audio_format": str(self.audio_stream.format),
            })
        
        return info
    
    def close(self):
        """关闭容器"""
        if hasattr(self, 'container') and self.container:
            self.container.close()


class MediaReader:
    """统一媒体读取器，自动选择最佳后端"""
    
    def __init__(self, source: Any, output_format: Union[str, OutputFormat] = "numpy", **kwargs):
        """
        初始化统一媒体读取器
        
        Args:
            source: 输入源
            output_format: 输出格式，可以是"filter"、"numpy"或"torch"
            **kwargs: 传递给具体读取器的参数
        """
        self.source = source
        
        # 标准化输出格式
        if isinstance(output_format, str):
            output_format = OutputFormat(output_format.lower())
        self.output_format = output_format
        
        # 检测媒体类型
        self.media_type = kwargs.get('media_type')
        if self.media_type is None:
            self.media_type = InputSourceDetector.detect_media_type(source)
        elif isinstance(self.media_type, str):
            self.media_type = MediaType(self.media_type)
        
        # 根据媒体类型和输出格式选择读取器
        self.reader = self._create_reader(**kwargs)
    
    def _create_reader(self, **kwargs) -> BaseMediaReader:
        """创建具体的读取器实例"""
        
        # 如果明确指定了读取器
        if 'reader' in kwargs:
            reader_type = kwargs.pop('reader')
            if reader_type == 'imageio':
                if not IMAGEIO_AVAILABLE:
                    raise ImportError("imageio is not available")
                return ImageIOReader(self.source, self.output_format, **kwargs)
            elif reader_type == 'pyav':
                if not PYAV_AVAILABLE:
                    raise ImportError("av (pyav) is not available")
                return PyAVReader(self.source, self.output_format, **kwargs)
        
        # 自动选择读取器
        if self.media_type in [MediaType.SINGLE_IMAGE, MediaType.IMAGE_SEQUENCE]:
            if IMAGEIO_AVAILABLE:
                return ImageIOReader(self.source, self.output_format, **kwargs)
            elif self.output_format == OutputFormat.FILTER and PYAV_AVAILABLE:
                # 如果imageio不可用但需要filter格式，尝试用pyav
                return PyAVReader(self.source, self.output_format, **kwargs)
        
        # 视频、音频、流媒体、设备输入使用pyav
        if PYAV_AVAILABLE:
            return PyAVReader(self.source, self.output_format, **kwargs)
        
        # 回退方案
        if self.media_type in [MediaType.SINGLE_IMAGE, MediaType.IMAGE_SEQUENCE] and IMAGEIO_AVAILABLE:
            return ImageIOReader(self.source, self.output_format, **kwargs)
        
        raise ImportError("No suitable reader found. Install imageio and/or av (pyav)")
    
    def read_frame(self, index: Optional[int] = None) -> Any:
        """读取一帧"""
        return self.reader.read_frame(index)
    
    def __iter__(self) -> Iterator[Any]:
        return iter(self.reader)
    
    def __next__(self) -> Any:
        return next(self.reader)
    
    def __len__(self) -> int:
        if hasattr(self.reader, '__len__'):
            return len(self.reader)
        return 0
    
    def get_info(self) -> Dict[str, Any]:
        """获取媒体信息"""
        return self.reader.get_info()
    
    def close(self):
        """关闭读取器"""
        if hasattr(self.reader, 'close'):
            self.reader.close()


# 工具函数
def create_reader(source: Any, output_format: Union[str, OutputFormat] = "numpy", **kwargs) -> MediaReader:
    """创建媒体读取器的工厂函数"""
    return MediaReader(source, output_format, **kwargs)


# 测试代码
if __name__ == "__main__":
    # 测试不同类型的输入源检测
    test_sources = [
        "image.jpg",  # 单个图像
        "video.mp4",  # 视频文件
        "/path/to/images/",  # 图像序列目录
        ["img1.png", "img2.png", "img3.png"],  # 图像文件列表
        "rtmp://example.com/live/stream",  # 流媒体
        "audio.mp3",  # 音频文件
        "0",  # 设备索引（Linux: /dev/video0）
        "/dev/video0",  # Linux设备
        "video=Integrated Camera",  # Windows设备
        b"raw_bytes_data",  # 原始字节
    ]
    
    print("输入源类型检测测试:")
    for source in test_sources:
        media_type = InputSourceDetector.detect_media_type(source)
        print(f"  {source}: {media_type.value}")
    
    print("\n设备格式检测测试:")
    test_devices = [
        ("0", "linux"),
        ("/dev/video1", "linux"),
        ("0", "windows"),
        ("video=USB Camera", "windows"),
        ("0:0", "darwin"),
    ]
    
    for device, platform in test_devices:
        fmt, options = InputSourceDetector.get_device_input_format(device, platform)
        print(f"  设备: {device}, 平台: {platform} -> 格式: {fmt}, 选项: {options}")
    
    print("\n使用示例:")
    print("""
    # 1. 读取文件
    reader = MediaReader("video.mp4", "numpy")
    
    # 2. 读取设备（摄像头）
    # Linux
    reader = MediaReader("0", "numpy", media_type="device_input", device_format="video4linux2")
    
    # Windows
    reader = MediaReader("video=Integrated Camera", "numpy", media_type="device_input", device_format="dshow")
    
    # 3. 读取流媒体
    reader = MediaReader("rtsp://example.com/live", "filter", 
                         container_options={'rtsp_transport': 'tcp', 'stimeout': '5000000'})
    
    # 4. 读取内存数据
    with open("video.mp4", "rb") as f:
        data = f.read()
    reader = MediaReader(data, "numpy", media_type="raw_bytes")
    
    # 5. 读取类文件对象
    with open("video.mp4", "rb") as f:
        reader = MediaReader(f, "numpy", media_type="memory_buffer")
    """)
    
    # 测试字节数据读取
    print("\n字节数据测试:")
    try:
        # 模拟一个小的视频文件头（无效的，仅用于测试）
        fake_video_header = b'fake video data for testing'
        media_type = InputSourceDetector.detect_media_type(fake_video_header)
        print(f"  字节数据检测: {media_type.value}")
    except Exception as e:
        print(f"  字节数据检测错误: {e}")
