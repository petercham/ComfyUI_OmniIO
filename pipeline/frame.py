# pipeline/frame.py
import numpy as np
import torch
from typing import Tuple, Optional

from typing import Union, Optional, Dict, Any
import numpy as np
import torch
import av

class MediaFrame:
    """
    统一帧容器：剥离具体内存载体，聚焦「语义 + 元信息」
    """
    def __init__(
        self,
        carrier: Any,                     # 可为: av.VideoFrame, np.ndarray, torch.Tensor, bytes
        *,
        # —— 核心语义元信息（源自 FFmpeg 模型）——
        format: str,                      # e.g., 'rgb24', 'yuv420p', 'gray', 's16', 'flt'
        width: Optional[int] = None,      # 视频/图像
        height: Optional[int] = None,
        channels: Optional[int] = None,   # 逻辑通道数（rgb24 → 3）
        sample_rate: Optional[int] = None, # 音频
        frame_rate: Optional[float] = None,# 视频
        pts: Optional[float] = None,      # presentation timestamp
        time_base: Optional[tuple] = None,# (num, den)
        # —— 载体信息 ——
        carrier_type: str = "unknown",    # 'av_frame', 'numpy', 'torch', 'raw_bytes'
        layout: Optional[str] = None,     # 'HWC', 'CHW', 'HW', 'CT', 'TC', 'planar', 'packed'
        device: str = "cpu"
    ):
        self.carrier = carrier
        self.format = format
        self.width = width
        self.height = height
        self.channels = channels
        self.sample_rate = sample_rate
        self.frame_rate = frame_rate
        self.pts = pts
        self.time_base = time_base
        self.carrier_type = carrier_type
        self.layout = layout
        self.device = device

    @property
    def is_video(self) -> bool:
        return self.width is not None and self.height is not None

    @property
    def is_audio(self) -> bool:
        return self.sample_rate is not None

    @property
    def shape(self) -> tuple:
        if self.layout == "HWC":
            return (self.height, self.width, self.channels)
        elif self.layout == "CHW":
            return (self.channels, self.height, self.width)
        elif self.layout == "CT":  # audio: channel-first time
            return (self.channels, -1)
        elif self.layout == "TC":
            return (-1, self.channels)
        else:
            return getattr(self.carrier, "shape", ())

    def to(self, target_format: Optional[str] = None, 
           target_layout: Optional[str] = None,
           target_dtype: Optional[str] = None,
           device: Optional[str] = None) -> 'MediaFrame':
        """
        统一转换入口 → 委托给 MediaTransform
        """
        from .transform import MediaTransform
        return MediaTransform.convert(
            self,
            format=target_format,
            layout=target_layout,
            dtype=target_dtype,
            device=device
        )

    def __repr__(self):
        return f"<MediaFrame {self.format} {self.shape} {self.layout} on {self.device}>"

    # =================================================================
    # 1. NumPy 协议支持：__array__, __array_interface__
    # =================================================================
    def __array__(self, dtype: Optional[np.dtype] = None) -> np.ndarray:
        """
        支持 np.asarray(frame)，自动导出为 numpy 数组
        优先级：若 carrier 已是 numpy，直接返回；否则通过 MediaTransform
        """
        if self.carrier_type == "numpy":
            arr = self.carrier
        else:
            # 委托给 MediaTransform 转换
            arr = MediaTransform._to_numpy(self).carrier
        
        if dtype is not None:
            arr = arr.astype(dtype)
        return arr
    
    @property
    def __array_interface__(self) -> dict:
        """
        支持 memoryview 协议，允许 numpy 直接 wrap 底层 buffer（如 av.Frame.planes）
        ⚠️ 仅当 carrier 支持 buffer 协议时有效
        """
        if hasattr(self.carrier, "__array_interface__"):
            return self.carrier.__array_interface__
        
        # fallback: 转为 numpy 再提供接口
        arr = np.asarray(self)
        return arr.__array_interface__
    
    # =================================================================
    # 2. PyTorch 协议支持：__torch_function__, 自动设备迁移
    # =================================================================
    def __torch_function__(self, func, types, args=(), kwargs=None):
        """
        支持 torch.func(MediaFrame)，自动识别并转换
        参考：https://pytorch.org/docs/stable/notes/extending.html#extending-torch-with-custom-tensor-like-types
        """
        if kwargs is None:
            kwargs = {}
        
        # 将 self 替换为 torch.Tensor
        new_args = []
        for arg in args:
            if arg is self:
                if self.carrier_type == "torch":
                    tensor = self.carrier
                else:
                    # numpy → torch（零拷贝）
                    np_arr = np.asarray(self)
                    tensor = torch.from_numpy(np_arr)
                
                # 设备迁移
                if self.device and self.device.startswith("cuda"):
                    tensor = tensor.to(device=self.device)
                
                new_args.append(tensor)
            else:
                new_args.append(arg)
        
        # 调用原始 torch 函数
        return func(*new_args, **kwargs)
    
    def as_tensor(self, device: Optional[str] = None) -> torch.Tensor:
        """显式转为 torch.Tensor"""
        if self.carrier_type == "torch":
            tensor = self.carrier
        else:
            tensor = torch.from_numpy(np.asarray(self))
        
        if device:
            tensor = tensor.to(device=device)
        return tensor
    
    # =================================================================
    # 3. 上下文管理器：自动处理载体生命周期
    # =================================================================
    def __enter__(self):
        """进入上下文，可预锁内存"""
        if self.carrier_type == "av_frame":
            # av.Frame 需要手动 ref/unref
            self._ref_count = getattr(self, "_ref_count", 0) + 1
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """退出上下文，自动释放资源"""
        if self.carrier_type == "av_frame":
            self._ref_count -= 1
            if self._ref_count == 0:
                # 释放 av.Frame
                if hasattr(self.carrier, "close"):
                    self.carrier.close()
                self.carrier = None
    
    # =================================================================
    # 4. 调试与可视化
    # =================================================================
    def preview(self, max_size: Tuple[int, int] = (256, 256)) -> np.ndarray:
        """
        快速预览：转换为 uint8 HWC 缩略图（用于可视化）
        """
        # 转 numpy HWC
        preview = np.asarray(self)
        if preview.ndim == 4:
            preview = preview[0]  # 取第一帧
        
        # 转 HWC
        if preview.ndim == 3 and preview.shape[0] in [1,3,4]:
            preview = preview.transpose(1,2,0)  # CHW → HWC
        
        # 归一化到 0-255
        if preview.dtype in (np.float32, np.float64):
            preview = (np.clip(preview, 0, 1) * 255).astype(np.uint8)
        elif preview.dtype == np.uint16:
            preview = (preview >> 8).astype(np.uint8)  # 8-bit 预览
        
        # 缩略图
        from PIL import Image
        img = Image.fromarray(preview)
        img.thumbnail(max_size)
        return np.array(img)
    
    def metadata(self) -> dict:
        """导出可序列化的元信息"""
        return {
            "format": self.format,
            "shape": self.shape,
            "layout": self.layout,
            "carrier_type": self.carrier_type,
            "device": self.device,
            "is_video": self.is_video,
            "is_audio": self.is_audio,
        }

# =================================================================
# 辅助验证函数
# =================================================================
def _test_protocols():
    """测试 MediaFrame 与 numpy/pytorch 生态的无缝集成"""
    print("🧪 测试 MediaFrame 协议支持...")
    
    # 1. NumPy 协议
    frame = MediaFrame(
        carrier=np.random.rand(1080, 1920, 3).astype(np.float32),
        format="rgb24",
        layout="HWC",
        carrier_type="numpy"
    )
    
    # __array__ 协议
    arr = np.asarray(frame)
    assert isinstance(arr, np.ndarray) and arr.shape == (1080, 1920, 3)
    print("  ✅ __array__ 协议通过")
    
    # __array_interface__ 协议
    interface = frame.__array_interface__
    assert interface["shape"] == (1080, 1920, 3)
    print("  ✅ __array_interface__ 协议通过")
    
    # 2. PyTorch 协议
    tensor_frame = MediaFrame(
        carrier=torch.rand(3, 1080, 1920),
        format="rgb24",
        layout="CHW",
        carrier_type="torch"
    )
    
    # __torch_function__ 协议
    result = torch.nn.functional.interpolate(tensor_frame, size=(540, 960))
    assert isinstance(result, torch.Tensor)
    print("  ✅ __torch_function__ 协议通过")
    
    # as_tensor 方法
    tensor2 = tensor_frame.as_tensor(device="cpu")
    assert isinstance(tensor2, torch.Tensor)
    print("  ✅ as_tensor() 方法通过")
    
    print("🎉 所有协议测试通过！")

if __name__ == "__main__":
    _test_protocols()