#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV CodecContext Detector v3.7 - 完整版（集成 Destructor 数据结构探测）
=================================================================
文件名: av_context_audio_detector.py
修复：
1. 引入 Destructor 完成 AudioCodecContext 对象的数据结构探测
2. 将完整的数据结构结果并入 raw 和 structure 字典
3. 完全模仿 av_codec_detector 的探测模式
"""

import sys
import os
import threading
import tempfile
import importlib
import functools
from typing import Dict, Any, List, Tuple, Optional
import av

# ============================================================================
# 0. 标准头部
# ============================================================================

_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path:
    sys.path.insert(0, _parent_dir)

pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))
clean_nulls = pkg.clean_nulls

# 导入 Destructor（模仿 av_codec_detector）
if not hasattr(pkg, 'Destructor') or not hasattr(pkg, 'clean_nulls'):
    print("错误: 依赖的 pkg 模块缺少必要的工具类")
    sys.exit(1)

Destructor = pkg.Destructor
SIMPLE_TYPE = pkg.common_utils.SIMPLE_TYPE

import av_codec_detector


__version__ = "v3.7.0"
_BASE_PREFIX = "av_context_audio"


# ============================================================================
# 1. Pre 层：原始数据生产（集成 Destructor 探测）
# ============================================================================

class ContextPre:
    """[PRE] 执行 3 阶段探测 + Destructor 数据结构扫描，输出原始数据"""

    MAX_DEPTH = 6
    SKIP_KEYS = ["codec"]
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils', 'av_codec_detector']

    SAMPLE_RATES = [7350, 8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 
                    64000, 88200, 96000, 176400, 192000, 352800, 384000, 512000, 576000]
    FORMATS = [("dbl", 64), ("dblp", 64), ("s32", 32), ("s32p", 32), ("flt", 32), ("fltp", 32),
               ("s16", 16), ("s16p", 16), ("u8", 8), ("u8p", 8)]
    LAYOUTS = [
        ("22.2", 24), ("hexadecagonal", 16), ("9.1.6", 16),
        ("7.1.6", 14), ("7.1.4", 12), ("5.1.6", 12),
        ("7.1.2", 10), ("5.1.4", 10), ("3.1.6", 10),
        ("octagonal", 8), ("cube", 8), ("7.1", 8),
        ("7.1(wide)", 8), ("7.1(wide-side)", 8), ("7.1(wide-back)", 8),
        ("6.1(back)", 8), ("6.1", 7), ("6.1(front)", 7),
        ("7.0", 7), ("7.0(front)", 7),
        ("5.1", 6), ("5.1(side)", 6), ("5.1(back)", 6),
        ("6.0", 6), ("6.0(front)", 6), ("hexagonal", 6),
        ("5.0", 5), ("5.0(side)", 5), ("4.1", 5),
        ("4.0", 5), ("quad", 4), ("3.1", 4),
        ("2.1", 3), ("3.0", 3), ("3.0(back)", 3),
        ("surround", 3), ("stereo", 2), ("2.0", 2),
        ("downmix", 2), ("mono", 1)
    ]
    BITRATES = [6300, 32000, 40000, 48000, 56000, 64000, 80000, 96000, 
                112000, 128000, 144000, 160000, 192000, 384000]
    SPECIAL = {"aac_mf": 48000, "ac3_mf": 48000, "adpcm_swf": 22050, 
                "adpcm_ima_amv": 22050, "g723_1": 8000, "roq_dpcm": 22050}
    MP2 = {"mp2", "mp2fixed", "libtwolame"}

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """[PRE] 输出原始 Payload（包含 Destructor 结构探测结果）"""
        # 1. 准备 AudioCodecContext 样本（模仿 av_codec_detector._prepare_all）
        samples, layout_results = cls._prepare_all()

        # 2. 使用 Destructor 探测数据结构
        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis = probe.run_analysis(samples, skip_keys=cls.SKIP_KEYS)

        # 3. 获取静态 Codec 数据
        static = av_codec_detector.get_cleaned() if av_codec_detector else {}
        audio_codecs = [(n, i) for n, i in static.items() if isinstance(i, dict) and i.get("type") == "audio"]
        print(f"  [PRE] {len(audio_codecs)} audio codecs to probe")

        # 4. 执行功能探测
        raw_context_data = cls._probe_all(audio_codecs)

        return {
            'structure': analysis['structure'],           # Destructor 探测的结构
            'raw_data': analysis['raw_data'],             # Destructor 探测的原始数据
            'raw_context_data': raw_context_data,         # AudioCodecContext 功能探测结果
            'probe_audio_layouts': layout_results,        # 布局探测结果
            'static': static                              # av_codec_detector 的 cleaned 数据
        }

    @classmethod
    def _prepare_all(cls) -> Tuple[List[Any], Dict[str, Dict]]:
        """准备 AudioCodecContext 样本（模仿 av_codec_detector 模式）"""
        samples, layout_results = [], {}

        # 获取所有音频编解码器名称
        audio_codec_names = set()
        for codec_name in sorted(av.codecs_available):
            try:
                codec = av.Codec(codec_name, 'r')
                if codec.type == 'audio':
                    audio_codec_names.add(codec_name)
            except:
                pass
            try:
                codec = av.Codec(codec_name, 'w')
                if codec.type == 'audio':
                    audio_codec_names.add(codec_name)
            except:
                pass

        # 创建 AudioCodecContext 样本
        r_mode = 0
        w_mode = 0
        for codec_name in sorted(audio_codec_names):
            # 尝试创建解码器上下文
            try:
                ctx = av.CodecContext.create(codec_name, 'r')
                samples.append(ctx)
                r_mode += 1
            except:
                pass

            # 尝试创建编码器上下文
            try:
                ctx = av.CodecContext.create(codec_name, 'w')
                samples.append(ctx)
                w_mode += 1
            except:
                pass

        print(f"    [PRE] Total AudioCodecContext Samples: {len(samples)}, R mode: {r_mode}, W mode: {w_mode}")
        return samples, layout_results

    @classmethod
    def _probe_all(cls, codecs: List[Tuple[str, Dict]]) -> Dict[str, Any]:
        """探测所有编解码器"""
        total = len(codecs)
        results = {}
        for i, (name, item) in enumerate(codecs):
            print(f"    [{i+1}/{total}] {name:20}", end='\r')
            if not isinstance(item, dict) or item.get("type") != "audio":
                continue
            src = item.get('is_encoder') or item.get('is_decoder') or {}
            params = {k: src.get(k) for k in ["audio_formats", "audio_rates"] if src.get(k)}

            entry = {
                "is_decoder": cls._probe_decoder(name) if item.get('is_decoder') else None,
                "is_encoder": None
            }
            if item.get('is_encoder'):
                try:
                    entry["is_encoder"] = cls._probe_mp2(name, params) if name in cls.MP2 else cls._probe_encoder(name, params)
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    entry["is_encoder"] = {"error": str(e)}
            results[name] = entry
        print()
        return results

    @classmethod
    def _probe_decoder(cls, name: str) -> Dict[str, Any]:
        """Stage 1: 解码器探测"""
        info = {}
        try:
            ctx = av.CodecContext.create(name, 'r')
            ctx.open()
            info["no_param_open"] = True
            if hasattr(ctx, 'bit_rate') and ctx.bit_rate:
                info['bit_rate'] = ctx.bit_rate
            if hasattr(ctx, 'format') and ctx.format:
                info['format'] = ctx.format.name
            if hasattr(ctx, 'channels') and ctx.channels:
                info['channels'] = ctx.channels
            if hasattr(ctx, 'sample_rate') and ctx.sample_rate:
                info['sample_rate'] = ctx.sample_rate
            if hasattr(ctx, 'frame_size') and ctx.frame_size:
                info['frame_size'] = ctx.frame_size
            if hasattr(ctx, 'profiles') and ctx.profiles:
                info['profiles'] = list(ctx.profiles)
            if hasattr(ctx, 'qscale') and ctx.qscale:
                info['qscale'] = ctx.qscale
        except Exception as e:
            info["no_param_open"] = False
            info["error"] = str(e)
        return info

    @classmethod
    def _probe_encoder(cls, name: str, params: Dict) -> Dict[str, Any]:
        """Stage 2 & 3: 通用编码器探测"""
        is_mf = name.endswith('_mf')
        max_br = 0

        fmts = cls._build_format_map(params.get("audio_formats"))
        rates = sorted(params.get("audio_rates", cls.SAMPLE_RATES))
        fixed = bool(params.get("audio_rates"))
        init_sr = cls.SPECIAL.get(name) or max(min(rates), 8000)

        # Stage 2: 探测布局
        layouts = []
        for fmt, depth in fmts:
            for layout, ch in cls.LAYOUTS:
                if layout not in layouts and cls._try_open(name, is_mf, fmt, layout, init_sr, cls._br(depth, ch, init_sr)):
                    layouts.append(layout)

        # 兜底
        if not layouts:
            found_brs = []
            for test_br in cls.BITRATES:
                found = False
                for fmt, depth in fmts:
                    for layout, ch in cls.LAYOUTS:
                        if layout not in layouts and cls._try_open(name, is_mf, fmt, layout, init_sr, test_br):
                            layouts.append(layout)
                            found = True
                if found:
                    found_brs.append(test_br)
            max_br = max(found_brs) if found_brs else 0
            if not layouts:
                return {"error": "No layouts found"}

        # Stage 3: 全矩阵
        configs, final_rates = {}, set()
        ch_map = dict(cls.LAYOUTS)
        layouts_sorted = sorted(layouts, key=lambda x: ch_map[x], reverse=True)

        for fmt, depth in fmts:
            fmt_cfg = {}
            for layout in layouts_sorted:
                ch = ch_map[layout]
                rates_for_layout = []
                curr_pending_remove = []
                current_test_rates = list(rates)

                for rate in current_test_rates:
                    if cls._try_open(name, is_mf, fmt, layout, rate, cls._br(depth, ch, rate, max_br)):
                        rates_for_layout.append(rate)
                        final_rates.add(rate)
                        if not fixed and curr_pending_remove:
                            rates = [r for r in rates if r not in curr_pending_remove]
                            curr_pending_remove = []
                    elif not fixed:
                        curr_pending_remove.append(rate)

                fmt_cfg[layout] = rates_for_layout

                if max_br == 0 and layout == layouts_sorted[0] and rates_for_layout:
                    max_sr = rates_for_layout[-1]
                    next_fail = next((r for r in cls.SAMPLE_RATES if r > max_sr and not cls._try_open(name, is_mf, fmt, layout, r, cls._br(depth, ch, r))), None)
                    if next_fail:
                        lo, hi = max_sr, next_fail
                        for _ in range(6):
                            mid = (lo + hi) // 2
                            if mid == lo:
                                break
                            if cls._try_open(name, is_mf, fmt, layout, mid, cls._br(depth, ch, mid)):
                                lo = mid
                            else:
                                hi = mid
                        max_br = cls._br(depth, ch, lo)
                    elif max_sr == cls.SAMPLE_RATES[-1]:
                        max_br = cls._br(depth, ch, max_sr)
            configs[fmt] = fmt_cfg

        return {
            "supported_layouts": layouts,
            "audio_rates": sorted(final_rates) if final_rates else rates,
            "max_bit_rate": max_br,
            "valid_configs": configs
        }

    @classmethod
    def _probe_mp2(cls, name: str, params: Dict) -> Dict[str, Any]:
        """MP2 家族特例探测"""
        fmts = cls._build_format_map(params.get("audio_formats", ["s16"]))
        configs, final_rates = {}, set()
        ch_map = dict(cls.LAYOUTS)

        for fmt, depth in fmts:
            cfg = {}
            for layout, ch in [("stereo", 2), ("mono", 1)]:
                rates = []
                for r in [16000, 22050, 24000, 32000, 44100, 48000]:
                    if cls._try_open(name, False, fmt, layout, r, min(cls._br(depth, ch, r), 160000 if r < 32000 else 384000)):
                        rates.append(r)
                        final_rates.add(r)
                cfg[layout] = rates
            configs[fmt] = cfg

        return {
            "supported_layouts": ["stereo", "mono"],
            "audio_rates": sorted(final_rates),
            "max_bit_rate": [160000, 384000],
            "valid_configs": configs
        }

    @classmethod
    def _build_format_map(cls, formats: Optional[List[str]]) -> List[Tuple[str, int]]:
        if not formats:
            return cls.FORMATS
        fmt_map = [(f, next((d for fmt, d in cls.FORMATS if fmt == f), 16)) for f in formats]
        return sorted(fmt_map, key=lambda x: x[1], reverse=True)

    @classmethod
    def _try_open(cls, codec: str, is_mf: bool, fmt: str, layout: str, sr: int, br: int) -> bool:
        if is_mf:
            return cls._try_open_mf(codec, fmt, layout, sr, br)
        else:
            return cls._try_open_normal(codec, fmt, layout, sr, br)

    @classmethod
    def _try_open_mf(cls, codec: str, fmt: str, layout: str, sr: int, br: int) -> bool:
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        tmp.close()
        container = None
        try:
            container = av.open(tmp.name, mode='w')
            ctx = container.add_stream(codec).codec_context
            ctx.format, ctx.layout, ctx.sample_rate, ctx.bit_rate = fmt, layout, sr, br
            ctx.open()
            return True
        except:
            return False
        finally:
            if container:
                try:
                    container.close()
                except:
                    pass
            if os.path.exists(tmp.name):
                try:
                    os.remove(tmp.name)
                except:
                    pass

    @classmethod
    def _try_open_normal(cls, codec: str, fmt: str, layout: str, sr: int, br: int) -> bool:
        try:
            ctx = av.CodecContext.create(codec, 'w')
            ctx.format, ctx.layout, ctx.sample_rate, ctx.bit_rate = fmt, layout, sr, br
            return cls._open_with_timeout(ctx)
        except:
            return False

    @staticmethod
    def _open_with_timeout(ctx, timeout: int = 3) -> bool:
        result = {"ok": False}
        def target():
            try:
                ctx.open()
                result["ok"] = True
            except:
                pass
        t = threading.Thread(target=target)
        t.daemon = True
        t.start()
        t.join(timeout)
        return result["ok"]

    @staticmethod
    def _br(depth: int, ch: int, sr: int, max_br: int = 0) -> int:
        raw = depth * ch * sr
        return min(raw, max_br) if max_br > 0 else raw


# ============================================================================
# 2. Core 层：数据整合与分类（接收 Destructor 输出）
# ============================================================================

class ContextCore:
    """
    [CORE] 数据整合与分类：
    1. 接收 Pre 的 raw_data（Destructor 探测结果）和 raw_context_data（功能探测）
    2. 与 av_codec_detector 的 Codec cleaned 数据整合
    3. 输出必备数据：raw, cleaned, structure
    """

    EXPORT_SCHEMA = ["raw", "cleaned", "structure", "encoders", "index"]

    @classmethod
    def process(cls, pre: Dict[str, Any]) -> Dict[str, Any]:
        """[CORE] 整合 Destructor 探测结果和功能探测结果"""
        print(f"  [CORE] Processing...")

        # 1. 获取 Destructor 探测结果
        raw_data_map = pre.get('raw_data', {})
        structure = pre.get('structure', {})
        print(f"    [CORE] Destructor raw_data length: {len(raw_data_map.keys())}")
        print(f"    [CORE] Destructor structure keys: {list(structure.keys())}")

        # 2. 获取功能探测结果
        raw_context_data = pre.get('raw_context_data', {})
        static_data = pre.get('static', {})

        # 3. 清洗功能探测数据
        cleaned_context = {k: clean_nulls(v) for k, v in raw_context_data.items()}

        # 4. 整合：将 context 更新到 Codec 字典中
        cleaned = {}
        for codec_name, codec_dict in static_data.items():
            if not isinstance(codec_dict, dict):
                continue
            if codec_dict.get("type") != "audio":
                continue

            # 复制原有 Codec 字典
            merged = dict(codec_dict)

            # 更新 context 键
            context_data = cleaned_context.get(codec_name, {"is_decoder": None, "is_encoder": None})
            merged["context"] = context_data

            cleaned[codec_name] = merged

        # 5. 筛选 encoders
        encoders = {}
        for name, data in cleaned.items():
            ctx = data.get("context", {})
            enc = ctx.get("is_encoder")
            if enc and isinstance(enc, dict) and "error" not in enc:
                encoders[name] = data

        print(f"    [DEBUG] cleaned: {len(cleaned)}, encoders: {len(encoders)}")

        # 6. 构建索引
        has_decoder = lambda d: (ctx := d.get("context", {})) and ctx.get("is_decoder") and "error" not in ctx.get("is_decoder", {})
        has_encoder = lambda d: (ctx := d.get("context", {})) and ctx.get("is_encoder") and "error" not in ctx.get("is_encoder", {})

        index = {
            "with_decoder": sorted([n for n, d in cleaned.items() if has_decoder(d)]),
            "with_encoder": sorted([n for n, d in cleaned.items() if has_encoder(d)]),
            "all": sorted(cleaned.keys())
        }

        return {
            "raw": raw_data_map,           # Destructor 原始数据
            "cleaned": cleaned,            # 整合后的音频编解码器数据
            "structure": structure,        # Destructor 结构信息
            "encoders": encoders,          # 仅含有效 encoder 的子集
            "index": index,
            "raw_context_data": raw_context_data,  # 保留原始功能探测数据
            "_export_schema": cls.EXPORT_SCHEMA
        }


# ============================================================================
# 3. Post 层：导出准备
# ============================================================================

class ContextPost:
    """[POST] 导出准备"""

    @classmethod
    def process(cls, core: Dict[str, Any]) -> Dict[str, Any]:
        print(f"  [POST] Preparing export...")

        # 透传 Core 的输出，确保 raw 和 cleaned 存在
        return {
            "raw": core["raw"],
            "cleaned": core["cleaned"],
            "structure": core["structure"],
            "encoders": core["encoders"],
            "index": core["index"],
            "_export_schema": core["_export_schema"]
        }


# ============================================================================
# 4. API 层
# ============================================================================

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_BASE_PREFIX,
        func_pre=ContextPre.produce,
        func_core=ContextCore.process,
        func_post=ContextPost.process,
        context_objects=[ContextPre, ContextCore, ContextPost],
        script_version=__version__,
        verbose=True
    )

def get_raw(): return _get_cached_pipeline_result()[0].get("raw", {})
def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned", {})
def get_structure(): return _get_cached_pipeline_result()[0].get("structure", {})
def get_encoders(): return _get_cached_pipeline_result()[0].get("encoders", {})
def get_index(): return _get_cached_pipeline_result()[0].get("index", {})
def get_meta(): return _get_cached_pipeline_result()[1]


def main():
    print(f"\n{'='*60}\n🚀 AV CodecContext Detector {__version__}\n{'='*60}")
    data, meta, updated = _get_cached_pipeline_result()

    raw = data.get("raw", {})
    cleaned = data.get("cleaned", {})
    structure = data.get("structure", {})
    index = data.get("index", {})

    print(f"  原始数据: {len(raw)}  整合数据: {len(cleaned)}")
    print(f"  结构类型: {list(structure.keys())}")
    print(f"  解码器: {len(index.get('with_decoder', []))}  编码器: {len(index.get('with_encoder', []))}")
    print("-" * 60)

    if updated:
        print("导出数据...")
        mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
        mgr.export_all(data)
    else:
        print("💾 数据未变化，跳过导出")
    print("\n✅ 任务完成")


if __name__ == "__main__":
    main()