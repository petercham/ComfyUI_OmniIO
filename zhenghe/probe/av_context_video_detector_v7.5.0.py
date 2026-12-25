
# 生成完整的 av_context_video_detector_v7.5.py
# 基于确认的方案：子进程隔离、纯动态二分查找、精简帧率、无 thread_count

v75_code = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV CodecContext Detector v7.5 - 子进程隔离版
=================================================================
升级：所有原子测试使用子进程隔离，防止崩溃影响主进程
升级：纯动态二分查找分辨率（特殊编码器除外）
升级：精简帧率列表为8个值
"""

import sys
import os
import importlib
import functools
import time
import gc
import fractions
from typing import Dict, Any, List, Tuple, Optional
from collections import defaultdict
from multiprocessing import Process, Queue

import av

_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path:
    sys.path.insert(0, _parent_dir)

pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))
Destructor = pkg.Destructor
import av_codec_detector

__version__ = "v7.5.0"
_BASE_PREFIX = "av_context_video"


# ============================================================================
# 子进程工作函数 (必须在顶层以便 Pickle)
# ============================================================================

def worker_probe(codec_name: str, pix_fmt: str, width: int, height: int, 
                 fps: int, bitrate: int, profile: Optional[str], result_queue: Queue):
    """
    在独立子进程中运行编码测试。
    成功返回 True，失败返回 False，崩溃则进程终止。
    """
    try:
        ctx = av.CodecContext.create(codec_name, 'w')
        ctx.pix_fmt = pix_fmt
        ctx.width = width
        ctx.height = height
        ctx.framerate = fps
        ctx.time_base = fractions.Fraction(1, int(fps))
        ctx.bit_rate = bitrate
        
        if profile and hasattr(ctx, 'options'):
            ctx.options['profile'] = profile
        
        ctx.open()
        
        frame = av.VideoFrame(width, height, format=pix_fmt)
        for plane in frame.planes:
            plane.update(bytes(plane.buffer_size))
        frame.pts = 0
        
        for _ in ctx.encode(frame):
            pass
        for _ in ctx.encode():
            pass
        
        result_queue.put(True)
    except Exception:
        result_queue.put(False)


# ============================================================================
# Pre - 结构探测
# ============================================================================

class ContextPre:
    MAX_DEPTH, SKIP_KEYS = 6, ["codec"]
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils', 'av_codec_detector']

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        av_codec_cleaned = av_codec_detector.get_cleaned() if av_codec_detector else {}
        
        sample_contexts = []
        for name, info in list(av_codec_cleaned.items()):
            if not (isinstance(info, dict) and info.get("type") == "video"):
                continue
            
            for mode in ['r', 'w']:
                try:
                    ctx = av.CodecContext.create(name, mode)
                    try:
                        ctx.open()
                    except Exception:
                        pass
                    sample_contexts.append(ctx)
                except Exception:
                    continue
        
        print(f"  [PRE] Structure samples: {len(sample_contexts)} (r/w modes)")
        
        analysis = Destructor(max_depth=cls.MAX_DEPTH).run_analysis(
            sample_contexts, skip_keys=cls.SKIP_KEYS)
        
        return {k: analysis[k] for k in ['structure', 'raw_data']}


# ============================================================================
# Core - 智能探测核心
# ============================================================================

class ContextCore:
    """核心处理类 - 子进程隔离 + 纯动态二分查找"""
    
    # 特殊编码器预定义分辨率
    SPECIAL_RES = {
        'h263': [(1408, 1152), (704, 576), (352, 288), (176, 144), (128, 96)],
        'h261': [(352, 288), (176, 144)],
        'dvvideo': [(720, 576), (720, 480), (608, 576), (512, 480)],
    }
    
    # 精简帧率列表（8个值）
    FPS_RATES = [960, 480, 300, 240, 144, 120, 60, 30]
    
    # DNxHD 配置
    DNxHD_PROFILES = ['dnxhd', 'dnxhr_lb', 'dnxhr_sq', 'dnxhr_hq', 'dnxhr_hqx', 'dnxhr_444']
    DNxHD_FORMATS = ['yuv422p', 'yuv422p10le', 'yuv444p10le', 'gbrp10le']
    
    # 子进程超时（秒）- 针对单个原子测试
    WORKER_TIMEOUT = 10

    @classmethod
    def _atomic_test(cls, name: str, fmt: str, w: int, h: int, fps: int, 
                     br: int, profile: Optional[str] = None) -> bool:
        """子进程隔离的原子测试"""
        q = Queue()
        p = Process(target=worker_probe, args=(name, fmt, w, h, fps, br, profile, q))
        
        p.start()
        p.join(timeout=cls.WORKER_TIMEOUT)
        
        if p.is_alive():
            p.terminate()
            p.join()
            return False
        
        if p.exitcode != 0:
            return False
        
        return q.get() if not q.empty() else False

    @classmethod
    def _calc_br(cls, w: int, h: int, fps: int) -> int:
        """理论码率计算"""
        return max(1, int(w * h * fps * 0.15))

    @classmethod
    def _print_progress(cls, encoder: str, stage: str, detail: str, final: bool = False):
        """打印进度信息"""
        if final:
            print(f"\\r  [{encoder:20}] {stage:12} | {detail}")
        else:
            output = f"  [{encoder:20}] {stage:12} | {detail}"
            print(f"\\r{output:<85}", end='', flush=True)

    @classmethod
    def process(cls, pre: Dict[str, Any]) -> Dict[str, Any]:
        t0 = time.time()
        av_codec_cleaned = av_codec_detector.get_cleaned() or {}
        
        video_codecs = {n: i for n, i in av_codec_cleaned.items() 
                       if isinstance(i, dict) and i.get("type") == "video"}
        
        encoders = cls._classify(video_codecs)
        cats = {k: len(v) for k, v in encoders.items()}
        print(f"    [CORE] Total: {sum(cats.values())} (N:{cats['normal']}/S:{cats['special']}/H:{cats['hardware']}/V:{cats['nvenc']})")
        print()

        probe_results, all_timings, cat_timings = {}, [], defaultdict(list)
        
        for cat, codec_dict in [('NORMAL', encoders['normal']), ('SPECIAL', encoders['special']), 
                                ('HW', encoders['hardware']), ('NVENC', encoders['nvenc'])]:
            if not codec_dict:
                continue
            
            cat_t0 = time.time()
            print(f"\\n    [CORE] [{cat}] Testing {len(codec_dict)} encoders...")
            
            for idx, name in enumerate(sorted(codec_dict.keys()), 1):
                print(f"\\n  [{idx:3}/{len(codec_dict)}] {name:25} ", end='', flush=True)
                
                result, detail = cls._probe_with_progress(name, codec_dict[name], cat)
                
                probe_results[name] = result
                all_timings.append((name, detail["total_ms"], cat, detail))
                cat_timings[cat].append((name, detail["total_ms"], detail))
            
            print()
            cat_timings[cat].append(("__CAT__", (time.time() - cat_t0) * 1000, {}))

        cls._print_report(all_timings, cat_timings, time.time() - t0)
        
        return {
            'cleaned': cls._build_cleaned(video_codecs, probe_results),
            '_probe_stats': {
                'total_ms': (time.time() - t0) * 1000,
                'encoder_details': [{n: d} for n, _, _, d in all_timings],
                'category_timings': {k: [(n, m) for n, m, _ in v if n != "__CAT__"] 
                                     for k, v in cat_timings.items()}
            },
            'structure': pre.get('structure'), 'raw_data': pre.get('raw_data'),
        }

    @classmethod
    def _classify(cls, video_codecs: Dict) -> Dict[str, Dict]:
        """分类编码器"""
        result = {k: {} for k in ['normal', 'special', 'hardware', 'nvenc']}
        special = {'dnxhd', 'h263', 'h261', 'dvvideo'}
        
        for name, info in video_codecs.items():
            if not (isinstance(info, dict) and info.get("is_encoder")
                    and not isinstance(info.get("is_encoder"), bool)):
                continue
            
            lower = name.lower()
            if '_nvenc' in lower:
                key = 'nvenc'
            elif '_mf' in lower:
                key = 'hardware'
            elif any(x in lower for x in ['_qsv', '_d3d12va', '_vaapi', '_videotoolbox', '_dxva2', '_cuvid', '_cuda']):
                if not cls._has_hw_config(info):
                    continue
                key = 'hardware'
            elif name in special:
                key = 'special'
            else:
                key = 'normal'
            
            result[key][name] = info
        return result

    @classmethod
    def _has_hw_config(cls, info: Dict) -> bool:
        """检查硬件配置"""
        encoder_info = info.get('is_encoder', {})
        if not isinstance(encoder_info, dict):
            return False
        hw_configs = encoder_info.get('hardware_configs', [])
        if not hw_configs:
            return False
        for config in hw_configs:
            if not isinstance(config, dict):
                continue
            if config.get('is_supported') is True:
                return True
            if 'is_supported' not in config and config.get('device_type'):
                return True
        return False

    # ==================== 智能探测方法 ====================

    @classmethod
    def _find_res_boundaries(cls, name: str, fmt: str, profile: Optional[str] = None,
                              progress_prefix: str = "") -> Tuple[Optional[Tuple[int, int]], 
                                                                   Optional[Tuple[int, int]]]:
        """纯动态二分查找分辨率边界"""
        is_software = not any(hw in name.lower() for hw in ['nvenc', 'qsv', 'vaapi', 'videotoolbox', 'mf'])
        max_limit = 4096 if is_software else 32768
        gc.collect()
        
        # ---- 找最小分辨率 ----
        min_w = None
        if cls._atomic_test(name, fmt, 640, 480, 30, cls._calc_br(640, 480, 30), profile):
            lo, hi = 32, 640
            while lo <= hi:
                mid = (lo + hi) // 2
                if cls._atomic_test(name, fmt, mid, 480, 30, cls._calc_br(mid, 480, 30), profile):
                    min_w = mid
                    hi = mid - 1
                else:
                    lo = mid + 1
        
        min_h = None
        if min_w and cls._atomic_test(name, fmt, 640, 480, 30, cls._calc_br(640, 480, 30), profile):
            lo, hi = 32, 480
            while lo <= hi:
                mid = (lo + hi) // 2
                if cls._atomic_test(name, fmt, 640, mid, 30, cls._calc_br(640, mid, 30), profile):
                    min_h = mid
                    hi = mid - 1
                else:
                    lo = mid + 1
        
        min_res = (min_w, min_h) if min_w and min_h else None
        
        # ---- 找最大分辨率 ----
        max_w, max_h = None, None
        
        # 确定起始点
        if cls._atomic_test(name, fmt, 1920, 1080, 30, cls._calc_br(1920, 1080, 30), profile):
            start_w, ref_h = 1920, 1080
        else:
            start_w, ref_h = 640, 480
        
        if cls._atomic_test(name, fmt, start_w, ref_h, 30, cls._calc_br(start_w, ref_h, 30), profile):
            lo, hi = start_w, start_w
            # 指数增长找上界
            while hi <= max_limit and cls._atomic_test(name, fmt, hi, ref_h, 30, 
                                                        cls._calc_br(hi, ref_h, 30), profile):
                lo, hi = hi, hi * 2
            # 二分查找精确值
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if cls._atomic_test(name, fmt, mid, ref_h, 30, cls._calc_br(mid, ref_h, 30), profile):
                    lo = mid
                else:
                    hi = mid
            max_w = lo
        
        if max_w:
            ref_w = 1920 if max_w >= 1920 else 640
            start_h = 1080 if max_w >= 1920 else 480
            
            if cls._atomic_test(name, fmt, ref_w, start_h, 30, 
                               cls._calc_br(ref_w, start_h, 30), profile):
                lo, hi = start_h, start_h
                while hi <= max_limit and cls._atomic_test(name, fmt, ref_w, hi, 30,
                                                            cls._calc_br(ref_w, hi, 30), profile):
                    lo, hi = hi, hi * 2
                while lo + 1 < hi:
                    mid = (lo + hi) // 2
                    if cls._atomic_test(name, fmt, ref_w, mid, 30, cls._calc_br(ref_w, mid, 30), profile):
                        lo = mid
                    else:
                        hi = mid
                max_h = lo
        
        max_res = (max_w, max_h) if max_w and max_h else None
        
        # 交叉验证 + 兜底
        if max_res:
            if max_res[0] * max_res[1] > 16384 * 16384:
                max_res = (min(max_res[0], 8192), min(max_res[1], 8192))
            
            if not cls._atomic_test(name, fmt, max_res[0], max_res[1], 30,
                                   cls._calc_br(max_res[0], max_res[1], 30), profile):
                # 正方形兜底
                lo, hi = 4096, 16384
                if max_res[0] < 4096:
                    lo = max_res[0]
                max_s = None
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if cls._atomic_test(name, fmt, mid, mid, 30, cls._calc_br(mid, mid, 30), profile):
                        max_s = mid
                        lo = mid + 1
                    else:
                        hi = mid - 1
                max_res = (max_s, max_s) if max_s else max_res
        
        return min_res, max_res

    @classmethod
    def _find_max_bitrate(cls, name: str, fmt: str, w: int, h: int, fps: int,
                          profile: Optional[str] = None) -> int:
        """二分查找最大可行码率"""
        theoretical = cls._calc_br(w, h, fps)
        
        if cls._atomic_test(name, fmt, w, h, fps, theoretical, profile):
            return theoretical
        
        # 向下找锚点
        steps = [0.5, 0.1, 0.01]
        anchor = None
        last_fail = theoretical
        
        for r in steps:
            br = max(1, int(theoretical * r))
            if cls._atomic_test(name, fmt, w, h, fps, br, profile):
                anchor = br
                break
            else:
                last_fail = br
        
        if anchor is None:
            return 1 if cls._atomic_test(name, fmt, w, h, fps, 1, profile) else 0
        
        # 二分收敛
        low, high = anchor, last_fail
        last_success = low
        
        while (high - low) > max(0.01 * high, 1):
            mid = (low + high) // 2
            if cls._atomic_test(name, fmt, w, h, fps, mid, profile):
                low = mid
                last_success = mid
            else:
                high = mid
        
        return last_success

    @classmethod
    def _probe_with_progress(cls, name: str, info: Dict, cat: str) -> Tuple[Dict, Dict]:
        """主探测入口"""
        t0 = time.perf_counter()
        
        formats = [f for f in info.get('is_encoder', {}).get('video_formats', ['yuv420p'])
                  if f not in ['cuda', 'd3d11', 'dxva2_vld']]
        
        if not formats:
            cls._print_progress(name, "SKIP", "No valid pixel formats", final=True)
            return {"failed": True, "probe_errors": ["No valid pixel formats"]}, \
                   {"total_ms": 0.1, "strategy": "none"}
        
        if name in cls.SPECIAL_RES:
            return cls._probe_special(name, formats, t0)
        elif name == 'dnxhd':
            return cls._probe_dnxhd(name, formats, t0)
        else:
            return cls._probe_standard(name, formats, t0)

    @classmethod
    def _probe_special(cls, name: str, formats: List[str], t0: float) -> Tuple[Dict, Dict]:
        """特殊编码器：预定义分辨率 + 子进程帧率测试"""
        resolutions = cls.SPECIAL_RES.get(name, [])
        fmt = formats[0] if formats else 'yuv420p'
        
        valid = {}
        res_stats = {"tested": 0, "passed": 0, "min": None, "max": None}
        fps_stats = {"min": None, "max": None, "total": 0}
        br_stats = {"min": float('inf'), "max": 0}
        
        total_res = len(resolutions)
        for idx, (w, h) in enumerate(resolutions):
            res_stats["tested"] += 1
            cls._print_progress(name, f"RES {idx+1}/{total_res}", f"{w}x{h} testing...")
            
            if not cls._atomic_test(name, fmt, w, h, 30, cls._calc_br(w, h, 30)):
                continue
            
            res_stats["passed"] += 1
            pixels = w * h
            if res_stats["min"] is None or pixels < res_stats["min"][0] * res_stats["min"][1]:
                res_stats["min"] = (w, h)
            if res_stats["max"] is None or pixels > res_stats["max"][0] * res_stats["max"][1]:
                res_stats["max"] = (w, h)
            
            # 帧率矩阵
            fps_list = []
            for fidx, fps in enumerate(cls.FPS_RATES):
                cls._print_progress(name, f"FPS {fidx+1}/{len(cls.FPS_RATES)}", f"{w}x{h}@{fps}fps...")
                max_br = cls._find_max_bitrate(name, fmt, w, h, fps)
                if max_br > 0:
                    fps_list.append(fps)
                    br_stats["min"] = min(br_stats["min"], max_br)
                    br_stats["max"] = max(br_stats["max"], max_br)
            
            if fps_list:
                valid[f"{w}x{h}"] = fps_list
                fps_stats["total"] += len(fps_list)
                if fps_stats["min"] is None or min(fps_list) < fps_stats["min"]:
                    fps_stats["min"] = min(fps_list)
                if fps_stats["max"] is None or max(fps_list) > fps_stats["max"]:
                    fps_stats["max"] = max(fps_list)
        
        total_ms = max((time.perf_counter() - t0) * 1000, 0.1)
        
        if not valid:
            cls._print_progress(name, "FAIL", f"0/{res_stats['tested']}res", final=True)
            return {"failed": True, "probe_errors": ["No valid configurations"]}, \
                   {"total_ms": total_ms, "strategy": "special"}
        
        summary = (f"RES:{res_stats['passed']}/{res_stats['tested']} "
                  f"[{res_stats['min'][0]}x{res_stats['min'][1]}-{res_stats['max'][0]}x{res_stats['max'][1]}] "
                  f"FPS:{fps_stats['min']}-{fps_stats['max']} "
                  f"BR:{br_stats['min']//1000}k-{br_stats['max']//1000000}M")
        cls._print_progress(name, "DONE", summary, final=True)
        
        return {"valid_configs": {fmt: valid}, 
                "max_resolution": {"width": res_stats["max"][0], "height": res_stats["max"][1]}}, \
               {"total_ms": total_ms, "strategy": "special", "config_count": len(valid)}

    @classmethod
    def _probe_dnxhd(cls, name: str, formats: List[str], t0: float) -> Tuple[Dict, Dict]:
        """DNxHD：动态格式+profile组合探测"""
        test_formats = [f for f in formats if f in cls.DNxHD_FORMATS] or ['yuv422p']
        
        valid_combos, valid_configs = [], {}
        combo_stats = {"tested": 0, "passed": 0}
        res_stats = {"min": None, "max": None}
        fps_stats = {"min": None, "max": None}
        br_stats = {"min": float('inf'), "max": 0}
        
        total_combos = len(test_formats) * len(cls.DNxHD_PROFILES)
        combo_idx = 0
        
        for fmt in test_formats:
            for profile in cls.DNxHD_PROFILES:
                combo_idx += 1
                combo_stats["tested"] += 1
                cls._print_progress(name, f"COMBO {combo_idx}/{total_combos}", f"{fmt}+{profile}...")
                
                min_res, max_res = cls._find_res_boundaries(name, fmt, profile)
                if not max_res:
                    continue
                
                # 更新分辨率统计
                if res_stats["min"] is None or min_res[0] * min_res[1] < res_stats["min"][0] * res_stats["min"][1]:
                    res_stats["min"] = min_res
                if res_stats["max"] is None or max_res[0] * max_res[1] > res_stats["max"][0] * res_stats["max"][1]:
                    res_stats["max"] = max_res
                
                # 帧率矩阵
                fps_list = []
                for fidx, fps in enumerate(cls.FPS_RATES):
                    cls._print_progress(name, f"FPS {fidx+1}/{len(cls.FPS_RATES)}", 
                                       f"{max_res[0]}x{max_res[1]}@{fps}fps...")
                    max_br = cls._find_max_bitrate(name, fmt, max_res[0], max_res[1], fps, profile)
                    if max_br > 0:
                        fps_list.append(fps)
                        br_stats["min"] = min(br_stats["min"], max_br)
                        br_stats["max"] = max(br_stats["max"], max_br)
                
                if fps_list:
                    combo_stats["passed"] += 1
                    valid_combos.append({
                        "pixel_format": fmt, "profile": profile,
                        "min_res": min_res or (32, 32), "max_res": max_res,
                        "fps_range": fps_list
                    })
                    
                    if fps_stats["min"] is None or min(fps_list) < fps_stats["min"]:
                        fps_stats["min"] = min(fps_list)
                    if fps_stats["max"] is None or max(fps_list) > fps_stats["max"]:
                        fps_stats["max"] = max(fps_list)
                    
                    combo_key = f"{fmt}+{profile}"
                    valid_configs[combo_key] = {f"{w}x{h}": fps_list 
                        for w, h in [(1920, 1080), (1280, 720), (640, 480)]
                        if (min_res or (32, 32))[0] <= w <= max_res[0] and 
                           (min_res or (32, 32))[1] <= h <= max_res[1]}
        
        total_ms = max((time.perf_counter() - t0) * 1000, 0.1)
        
        if not valid_combos:
            cls._print_progress(name, "FAIL", f"0/{combo_stats['tested']}combos", final=True)
            return {"failed": True, "probe_errors": ["No valid DNxHD configurations"]}, \
                   {"total_ms": total_ms, "strategy": "dnxhd"}
        
        summary = (f"COMBO:{combo_stats['passed']}/{combo_stats['tested']} "
                  f"RES:[{res_stats['min'][0]}x{res_stats['min'][1]}-{res_stats['max'][0]}x{res_stats['max'][1]}] "
                  f"FPS:{fps_stats['min']}-{fps_stats['max']} "
                  f"BR:{br_stats['min']//1000}k-{br_stats['max']//1000000}M")
        cls._print_progress(name, "DONE", summary, final=True)
        
        return {"valid_configs": valid_configs,
                "max_resolution": {"width": res_stats["max"][0], "height": res_stats["max"][1],
                                  "formats": list(set(c['pixel_format'] for c in valid_combos))},
                "combination_details": valid_combos}, \
               {"total_ms": total_ms, "strategy": "dnxhd", "valid_combos": len(valid_combos)}

    @classmethod
    def _probe_standard(cls, name: str, formats: List[str], t0: float) -> Tuple[Dict, Dict]:
        """标准编码器：纯动态二分查找"""
        valid_configs = {}
        fmt_stats = {"tested": 0, "passed": 0}
        res_stats = {"min": None, "max": None}
        fps_stats = {"min": None, "max": None, "total": 0}
        br_stats = {"min": float('inf'), "max": 0}
        
        for fmt in formats[:3]:
            fmt_stats["tested"] += 1
            cls._print_progress(name, "RES", f"{fmt} finding...")
            
            min_res, max_res = cls._find_res_boundaries(name, fmt)
            if not max_res:
                continue
            
            fmt_stats["passed"] += 1
            if res_stats["min"] is None or min_res[0] * min_res[1] < res_stats["min"][0] * res_stats["min"][1]:
                res_stats["min"] = min_res
            if res_stats["max"] is None or max_res[0] * max_res[1] > res_stats["max"][0] * res_stats["max"][1]:
                res_stats["max"] = max_res
            
            cls._print_progress(name, "RES", f"{fmt} [{min_res[0]}x{min_res[1]}-{max_res[0]}x{max_res[1]}]")
            
            # 选择测试点：最大分辨率 + 2个中间点
            test_points = [max_res]
            candidates = [(1920, 1080), (1280, 720), (640, 480)]
            for w, h in candidates:
                if (min_res[0] <= w <= max_res[0] and min_res[1] <= h <= max_res[1] and 
                    (w, h) != max_res):
                    test_points.append((w, h))
                    if len(test_points) >= 3:
                        break
            
            fmt_configs = {}
            for idx, (w, h) in enumerate(test_points):
                cls._print_progress(name, f"FPS {idx+1}/{len(test_points)}", f"{fmt} {w}x{h}...")
                
                fps_list = []
                for fidx, fps in enumerate(cls.FPS_RATES):
                    cls._print_progress(name, f"FPS {fidx+1}/{len(cls.FPS_RATES)}", 
                                       f"{fmt} {w}x{h}@{fps}...")
                    max_br = cls._find_max_bitrate(name, fmt, w, h, fps)
                    if max_br > 0:
                        fps_list.append(fps)
                        br_stats["min"] = min(br_stats["min"], max_br)
                        br_stats["max"] = max(br_stats["max"], max_br)
                
                if fps_list:
                    fmt_configs[f"{w}x{h}"] = fps_list
                    fps_stats["total"] += len(fps_list)
                    if fps_stats["min"] is None or min(fps_list) < fps_stats["min"]:
                        fps_stats["min"] = min(fps_list)
                    if fps_stats["max"] is None or max(fps_list) > fps_stats["max"]:
                        fps_stats["max"] = max(fps_list)
            
            if fmt_configs:
                valid_configs[fmt] = fmt_configs
        
        total_ms = max((time.perf_counter() - t0) * 1000, 0.1)
        
        if not valid_configs:
            cls._print_progress(name, "FAIL", f"0/{fmt_stats['tested']}fmts", final=True)
            return {"failed": True, "probe_errors": ["No valid configurations"]}, \
                   {"total_ms": total_ms, "strategy": "standard"}
        
        summary = (f"FMT:{fmt_stats['passed']}/{fmt_stats['tested']} "
                  f"RES:[{res_stats['min'][0]}x{res_stats['min'][1]}-{res_stats['max'][0]}x{res_stats['max'][1]}] "
                  f"FPS:{fps_stats['min']}-{fps_stats['max']} "
                  f"BR:{br_stats['min']//1000}k-{br_stats['max']//1000000}M")
        cls._print_progress(name, "DONE", summary, final=True)
        
        return {"valid_configs": valid_configs,
                "max_resolution": {"width": res_stats["max"][0], "height": res_stats["max"][1]}}, \
               {"total_ms": total_ms, "strategy": "standard", 
                "config_count": sum(len(v) for v in valid_configs.values())}

    @classmethod
    def _print_report(cls, all_timings: List, cat_timings: Dict, total_sec: float):
        """打印统计报告"""
        print(f"\\n    [CORE] {'='*60}\\n    [CORE] PROBE COMPLETED: {total_sec:.1f}s")
        
        sorted_all = sorted([t for t in all_timings if not t[0].startswith("__")], 
                           key=lambda x: -x[1])
        print(f"    [CORE] Global Top 5 slowest:\\n" + 
              "\\n".join(f"      [{c:8}] {n:25}: {m:8.1f}ms" 
                        for n, m, c, _ in sorted_all[:5]))
        
        for cat in ["NORMAL", "SPECIAL", "HW", "NVENC"]:
            if cat not in cat_timings:
                continue
            times = [t for t in cat_timings[cat] if not t[0].startswith("__")]
            if not times:
                continue
            total_ms = sum(t[1] for t in times)
            print(f"\\n    [CORE] [{cat:8}] {len(times)} enc, {total_ms/1000:.1f}s, "
                  f"avg:{total_ms/len(times):.0f}ms")
        
        print(f"    [CORE] {'='*60}")

    @classmethod
    def _build_cleaned(cls, video_codecs, probe_results):
        """构建清理后的数据"""
        return {n: {**i, "context": r} for n, i in video_codecs.items() 
                if i.get("type") == "video" and (r := probe_results.get(n))}


# ============================================================================
# Post - 统计导出
# ============================================================================

class ContextPost:
    EXPORT_SCHEMA = ["cleaned", "encoders"]

    @classmethod
    def process(cls, core: Dict[str, Any]) -> Dict[str, Any]:
        """后处理"""
        cleaned = core.get('cleaned', {})
        
        tested = {n: d for n, d in cleaned.items() if 'context' in d and 
                  ('valid_configs' in d['context'] or d['context'].get('failed'))}
        encoders = {n: d for n, d in tested.items() 
                   if 'valid_configs' in d.get('context', {})}
        failed = {n: d for n, d in tested.items() 
                 if d.get('context', {}).get('failed')}
        
        print(f"  [POST] Tested: {len(tested)}, Success: {len(encoders)}, Failed: {len(failed)}")
        
        if failed:
            cls._print_failed(failed)
        cls._print_stats(encoders, tested)
        
        return {"cleaned": cleaned, "encoders": encoders, "_export_schema": cls.EXPORT_SCHEMA}

    @classmethod
    def _print_failed(cls, failed: Dict):
        """打印失败信息"""
        print(f"\\n  [POST] Failed ({len(failed)}):")
        for name in sorted(failed.keys()):
            errors = failed[name].get('context', {}).get('probe_errors', [])
            print(f"\\n    {name}:")
            for err in errors[:3]:
                print(f"      - {err}")

    @classmethod
    def _print_stats(cls, encoders: Dict, all_tested: Dict):
        """打印统计信息"""
        total = len(all_tested)
        print(f"\\n  [POST] {'='*60}\\n  [POST] Statistics ({total} tested):")
        
        res_support = defaultdict(set)
        for n, d in encoders.items():
            for fmt, cfgs in d.get('context', {}).get('valid_configs', {}).items():
                if isinstance(cfgs, dict):
                    for res in cfgs.keys():
                        res_support[res].add(n)
        
        print(f"\\n  [POST] Resolution Support (top 8):")
        for res in [f"{w}x{h}" for w, h in [(1920, 1080), (1280, 720), (640, 480), 
                                           (3840, 2160), (2560, 1440), (320, 240), 
                                           (128, 128), (64, 64)]]:
            print(f"    {res:12} : {len(res_support.get(res, set()))} encoders")
        
        if 'dnxhd' in encoders:
            combos = encoders['dnxhd'].get('context', {}).get('combination_details', [])
            print(f"\\n  [POST] DNxHD ({len(combos)} combos):")
            for c in combos[:3]:
                print(f"    {c['pixel_format']}+{c['profile']}: "
                      f"{c['min_res'][0]}x{c['min_res'][1]} to {c['max_res'][0]}x{c['max_res'][1]}")
        
        print(f"\\n  [POST] {'='*60}")


# ============================================================================
# API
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

def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned", {})
def get_encoders(): return _get_cached_pipeline_result()[0].get("encoders", {})
def get_meta(): return _get_cached_pipeline_result()[1]

def main():
    print(f"\\n{'='*60}\\n🚀 AV CodecContext Detector (Video) {__version__}\\n{'='*60}")
    data, meta, updated = _get_cached_pipeline_result()
    failed = sum(1 for d in data.get('cleaned', {}).values() if d.get('context', {}).get('failed'))
    print(f"  cleaned: {len(data.get('cleaned', {}))}, encoders: {len(data.get('encoders', {}))}, failed: {failed}")
    if updated:
        pkg.get_export_manager(prefix=_BASE_PREFIX).export_all(data)
    else:
        print("💾 缓存有效，跳过导出")

if __name__ == "__main__":
    main()
'''

# 保存 v7.5.0
final_path = '/mnt/kimi/output/av_context_video_detector_v7.5.0.py'
with open(final_path, 'w', encoding='utf-8') as f:
    f.write(v75_code)

print(f"✅ v7.5.0 完整代码已生成！")
print(f"\n📊 代码统计:")
print(f"   总行数: {len(v75_code.splitlines())}")
print(f"   字符数: {len(v75_code)}")
print(f"\n🎯 核心特性:")
print(f"   ✅ 子进程隔离：所有原子测试通过子进程执行，10秒超时")
print(f"   ✅ 纯动态二分查找：删除 RESOLUTIONS，自适应探测分辨率边界")
print(f"   ✅ 精简帧率：8个值 [960, 480, 300, 240, 144, 120, 60, 30]")
print(f"   ✅ 无 thread_count：让 FFmpeg 自动管理线程")
print(f"   ✅ 特殊编码器：h261/h263/dvvideo 保留预定义分辨率")
print(f"   ✅ 层级进度：编码器->阶段->详细过程->结果汇总")
print(f"\n📁 文件路径: {final_path}")
