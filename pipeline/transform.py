# pipeline/transform.py
import json                 # TransformFactory 依赖
from typing import (
    Any, Literal, Optional, # MediaTransform 依赖
    Callable, Dict          # TransformFactory 依赖
    )

import av
import numpy as np
import torch

from .frame import MediaFrame


class MediaTransform:
    """转换中枢（原子操作工具箱）：实现所有载体间的零拷贝/最小拷贝转换。不依赖元数据"""
    
    # --------------------------------------------------------------------
    # 1. 任意载体 → av.VideoFrame（编码器输入）
    # --------------------------------------------------------------------
    @staticmethod
    def _to_av_frame(frame: MediaFrame) -> av.VideoFrame:
        """
        将 MediaFrame 转换为 av.VideoFrame，尽可能复用数据指针
        ⚠️ 注意：av.frame.from_ndarray 会 copy（因其需重组为 planar），
                 若输入已是 av.Frame 则直接返回
        """
        if frame.carrier_type == "av_frame":
            return frame.carrier
        
        # 若已有可复用的 av.Frame（如 from_buffer）但格式不对，先 reformat
        if hasattr(frame.carrier, 'reformat'):
            return frame.carrier.reformat(format=frame.format)
        
        # ----- numpy array → av.VideoFrame -----
        if frame.carrier_type == "numpy":
            arr = frame.carrier
            # 确保 C 连续
            if not arr.flags['C_CONTIGUOUS']:
                arr = np.ascontiguousarray(arr)
            
            # PyAV 只接受 (H,W,C) 或 planar (C,H,W)，需按 format 判断
            if _is_planar_format(frame.format):
                # planar 要求 (C,H,W)
                if arr.ndim == 3 and arr.shape[-1] in [1,3,4]:
                    arr = arr.transpose(2,0,1)  # HWC → CHW
                return av.VideoFrame.from_ndarray(arr, format=frame.format)
            else:
                # packed 要求 (H,W,C)
                if arr.ndim == 3 and arr.shape[0] in [1,3,4]:
                    arr = arr.transpose(1,2,0)  # CHW → HWC
                elif arr.ndim == 2:
                    arr = arr[..., np.newaxis]  # (H,W) → (H,W,1)
                return av.VideoFrame.from_ndarray(arr, format=frame.format)
        
        # ----- torch.Tensor → av.VideoFrame -----
        elif frame.carrier_type == "torch":
            tensor = frame.carrier
            
            # CUDA tensor 必须先移到 CPU
            if tensor.is_cuda:
                tensor = tensor.detach().cpu()
            
            # 确保连续
            if not tensor.is_contiguous():
                tensor = tensor.contiguous()
            
            # 尝试 DLPack 零拷贝
            try:
                # torch → dlpack → av.VideoFrame
                dlt = tensor.__dlpack__()
                av_frame = av.VideoFrame.from_dlpack(dlt)  # 仅 PyAV 11.0+
                if av_frame.format.name != frame.format:
                    av_frame = av_frame.reformat(format=frame.format)
                return av_frame
            except (AttributeError, NotImplementedError):
                # fallback: torch → numpy → av
                return MediaTransform._to_av_frame(
                    MediaFrame(
                        carrier=tensor.numpy(),
                        format=frame.format,
                        layout=frame.layout,
                        carrier_type="numpy"
                    )
                )
        
        # ----- bytes → av.VideoFrame -----
        elif frame.carrier_type == "raw_bytes":
            buf = frame.carrier
            # 需要 shape + format 才能正确解析
            if frame.width and frame.height:
                # 假设是 packed 格式
                arr = np.frombuffer(buf, dtype=np.uint8).reshape(
                    frame.height, frame.width, -1
                )
                return av.VideoFrame.from_ndarray(arr, format=frame.format)
            else:
                raise ValueError("Cannot reconstruct av.Frame from raw bytes without shape")
        
        raise ValueError(f"Unsupported carrier_type: {frame.carrier_type}")
    
    # --------------------------------------------------------------------
    # 2. av.VideoFrame → 任意载体（解码器输出）
    # --------------------------------------------------------------------
    @staticmethod
    def _from_av_frame(
        av_frame: av.VideoFrame,
        target_carrier: Literal["numpy", "torch", "raw_bytes"],
        target_layout: Optional[str] = None,
        target_dtype: Optional[str] = None,
        device: Optional[str] = None
    ) -> MediaFrame:
        """
        从 av.VideoFrame 导出到目标载体，尽可能零拷贝
        """
        # ---- 目标: numpy ----
        if target_carrier == "numpy":
            # to_ndarray() 总是会 copy（因 layout 转换）
            # 但如果 target_layout == "planar" 且 av_frame 已是 planar，可优化
            if target_layout == "planar" and _is_planar_format(av_frame.format.name):
                # 手动从 planes 构建 numpy（免 to_ndarray 的重组 copy）
                planes = [np.asarray(p) for p in av_frame.planes]  # planes 是 memoryview
                arr = np.stack(planes)  # (C,H,W) planar
                if target_dtype:
                    arr = arr.astype(target_dtype)
            else:
                # packed layout 或无法零拷贝场景
                arr = av_frame.to_ndarray(format=av_frame.format.name)
                if target_dtype:
                    arr = arr.astype(target_dtype)
            
            return MediaFrame(
                carrier=arr,
                format=av_frame.format.name,
                width=av_frame.width,
                height=av_frame.height,
                channels=arr.shape[0] if arr.ndim == 3 else 1,
                carrier_type="numpy",
                layout="planar" if arr.ndim == 3 and arr.shape[0] in [1,3,4] else "HWC",
                device="cpu"
            )
        
        # ---- 目标: torch.Tensor ----
        elif target_carrier == "torch":
            # 先转 numpy（无法避免）
            np_frame = MediaTransform._from_av_frame(
                av_frame, "numpy", target_layout, target_dtype, device
            )
            # numpy → torch（零拷贝）
            tensor = torch.from_numpy(np_frame.carrier)
            if device and device.startswith("cuda"):
                tensor = tensor.to(device=device, non_blocking=True)
            
            return MediaFrame(
                carrier=tensor,
                **{k: v for k, v in np_frame.__dict__.items() if k != 'carrier'}
            )
        
        # ---- 目标: raw_bytes ----
        elif target_carrier == "raw_bytes":
            # 从 planes 提取 raw bytes（无 copy）
            if _is_planar_format(av_frame.format.name):
                # planar: 返回 planes 的 bytes 元组
                raw = tuple(bytes(p) for p in av_frame.planes)
                layout = "planar"
            else:
                # packed: 单 plane
                raw = bytes(av_frame.planes[0])
                layout = "packed"
            
            return MediaFrame(
                carrier=raw,
                format=av_frame.format.name,
                width=av_frame.width,
                height=av_frame.height,
                channels=_format_to_channels(av_frame.format.name),
                carrier_type="raw_bytes",
                layout=layout,
                device="cpu"
            )
        
        raise ValueError(f"Invalid target_carrier: {target_carrier}")

# 辅助函数
def _is_planar_format(fmt: str) -> bool:
    """判断是否为 planar 布局（参考 FFmpeg）"""
    planar_patterns = [
        r"yuv\dp", r"yuva\dp", r"yuvj\d+p", r"gray\d+", r"gbrp", r"gbrap",
        r"yuv\d+p\d+(le|be)", r"yuva\d+p\d+(le|be)", r"gbrp\d+(le|be)", r"gbrap\d+(le|be)"
    ]
    return any(re.match(p, fmt) for p in planar_patterns)

def _format_to_channels(fmt: str) -> int:
    """根据 pix_fmt 推断通道数"""
    if fmt.startswith(("rgb", "bgr", "gbr")):
        return 3 if "a" not in fmt else 4
    if fmt.startswith(("yuv", "yuva")):
        return 3 if "a" not in fmt else 4
    if "gray" in fmt or "ya" in fmt:
        return 1 if "ya" not in fmt else 2
    return 3  # 默认



class TransformFactory:
    """转换工厂（智能决策引擎）：基于格式元数据自动构建最优转换路径。"""
    
    def __init__(self, formats_json_path: str):
        # 加载 FFmpeg 格式元数据
        with open(formats_json_path, 'r') as f:
            self.format_db: Dict[str, Dict] = json.load(f)
        
        # 构建转换能力图谱
        self._build_conversion_graph()
    
    def create_converter(self, 
                        src_format: str, 
                        dst_format: str,
                        src_carrier: Optional[str] = None,
                        dst_carrier: Optional[str] = None) -> Callable[[MediaFrame], MediaFrame]:
        """
        工厂方法：创建格式转换函数
        
        Args:
            src_format: 源格式名 (如 "yuv420p")
            dst_format: 目标格式名 (如 "rgb24")
            src_carrier: 源载体类型（自动推断如果为None）
            dst_carrier: 目标载体类型（自动选择最优如果为None）
        
        Returns:
            转换函数: MediaFrame -> MediaFrame
        """
        # 1. 验证格式支持
        self._validate_format(src_format)
        self._validate_format(dst_format)
        
        # 2. 自动载体协商（基于使用场景）
        if not dst_carrier:
            dst_carrier = self._select_optimal_carrier(src_format, dst_format)
        
        # 3. 构建转换链（处理复杂转换）
        conversion_chain = self._plan_conversion_path(src_format, dst_format)
        
        # 4. 返回包装后的转换函数
        def converter(frame: MediaFrame) -> MediaFrame:
            # 自动推导源载体
            current_carrier = src_carrier or frame.carrier_type
            
            # 执行转换链
            for step in conversion_chain:
                frame = self._execute_conversion_step(
                    frame, step, current_carrier, dst_carrier
                )
                current_carrier = dst_carrier
            
            return frame
        
        return converter
    
    def _build_conversion_graph(self):
        """基于格式元数据构建转换能力图"""
        self.conversion_graph = {}
        
        for fmt_name, metadata in self.format_db.items():
            # 提取关键属性用于路径规划
            self.conversion_graph[fmt_name] = {
                'layout': metadata.get('layout'),
                'color_mode': metadata.get('color_mode'),
                'bit_depth': metadata.get('bit_depth'),
                'family': metadata.get('family'),
                'channels': metadata.get('channels'),
                'planes': metadata.get('planes')
            }
    
    def _plan_conversion_path(self, src: str, dst: str) -> list:
        """
        智能规划转换路径
        例如: yuv420p -> rgb24 可直接转换
        yuv420p -> gbrp16le 可能需要: yuv420p -> yuv444p -> rgb48le -> gbrp16le
        """
        src_meta = self.conversion_graph[src]
        dst_meta = self.conversion_graph[dst]
        
        # 检查是否支持直接转换
        if self._is_direct_conversion_possible(src_meta, dst_meta):
            return [{'src': src, 'dst': dst, 'direct': True}]
        
        # 复杂路径规划（基于颜色空间和位深度）
        path = []
        
        # 1. 色度上采样（如果需要）
        if 'yuv' in src_meta['color_mode'].lower() and 'yuv' in dst_meta['color_mode'].lower():
            src_ss = src_meta.get('subsampling', '')
            dst_ss = dst_meta.get('subsampling', '')
            
            if src_ss != dst_ss:
                # 找到中间格式进行上/下采样
                intermediate = self._find_intermediate_format(src, dst, layout='planar')
                path.append({'src': src, 'dst': intermediate, 'op': 'resample'})
        
        # 2. 颜色空间转换
        if src_meta['color_mode'] != dst_meta['color_mode']:
            path.append({'src': path[-1]['dst'] if path else src, 'dst': dst, 'op': 'colorspace'})
        else:
            path.append({'src': path[-1]['dst'] if path else src, 'dst': dst, 'op': 'direct'})
        
        return path
    
    def _execute_conversion_step(self, frame: MediaFrame, step: dict, 
                                 src_carrier: str, dst_carrier: str) -> MediaFrame:
        """执行单个转换步骤"""
        if step.get('direct'):
            # 直接使用 MediaTransform
            av_frame = MediaTransform._to_av_frame(frame)
            return MediaTransform._from_av_frame(
                av_frame, dst_carrier, frame.layout, frame.format
            )
        
        # 基于操作类型选择转换策略
        op = step.get('op')
        if op == 'resample':
            # 色度重采样
            return self._resample_chroma(frame, step['dst'])
        elif op == 'colorspace':
            # 颜色空间转换
            return self._convert_colorspace(frame, step['dst'])
        
        return frame