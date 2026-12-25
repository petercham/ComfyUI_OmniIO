#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV CodecContext Detector v8.4.0 - 逻辑修正版
=================================================================
修正：回归 test_encodercontext.py 的探测逻辑。
1. 分辨率探测起点修正 (上限 1920x1080, 下限 640x480)。
2. 移除独立的 FPS 探测，整合至 Stress Test 环节。
3. 码率探测增加降级逻辑，确保正确识别超大分辨率下的 FPS 支持。
"""

import sys
import os
import importlib
import functools
import time
import fractions
import traceback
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

__version__ = "v8.4.0"
_BASE_PREFIX = "av_context_video"


def _worker_atomic_probe(codec_name: str, mode: str, width: int, height: int, 
                         fps: int, bitrate: int, pix_fmt: str, result_queue: Queue):
    try:
        ctx = av.CodecContext.create(codec_name, mode)
        ctx.width, ctx.height, ctx.pix_fmt = width, height, pix_fmt
        ctx.framerate = fps
        ctx.time_base = fractions.Fraction(1, int(fps))
        ctx.bit_rate = bitrate
        ctx.open()
        
        frame = av.VideoFrame(width, height, format=pix_fmt)
        for plane in frame.planes: plane.update(bytes(plane.buffer_size))
        frame.pts = 0
        
        for _ in ctx.encode(frame): pass
        for _ in ctx.encode(): pass
        
        result_queue.put((True, None))
    except Exception as e:
        result_queue.put((False, str(e)))


class ContextCore:
    MAX_LIMIT = 32768
    _PAD = " " * 60

    @classmethod
    def process(cls, pre: Dict[str, Any]) -> Dict[str, Any]:
        t0, av_codec_cleaned = time.time(), av_codec_detector.get_cleaned() or {}
        video_codecs = {n: i for n, i in av_codec_cleaned.items() 
                       if isinstance(i, dict) and i.get("type") == "video"}

        encoders = cls._classify(video_codecs)
        cats = {k: len(v) for k, v in encoders.items()}
        print(f"    [CORE] Total: {sum(cats.values())} (N:{cats['normal']}/S:{cats['special']}/H:{cats['hardware']}/V:{cats['nvenc']})")

        probe_results, all_timings, cat_timings = {}, [], defaultdict(list)
        
        global_idx = 0
        total_count = sum(cats.values())

        for cat, codec_dict in [('NORMAL', encoders['normal']), ('SPECIAL', encoders['special']), 
                                ('HW', encoders['hardware']), ('NVENC', encoders['nvenc'])]:
            if not codec_dict: continue
            cat_t0 = time.time()
            print(f"\n    [CORE] [{cat}] Testing {len(codec_dict)}...")

            for name in sorted(codec_dict.keys()):
                global_idx += 1
                count_str = f"{global_idx:3}/{total_count}"
                prefix = f"      [{count_str}] {name:25}"
                
                print(f"{prefix} [INIT]{cls._PAD}", end='\r', flush=True)
                
                t_start = time.perf_counter()
                result = cls._probe_encoder(name, codec_dict[name], prefix)
                elapsed = time.perf_counter() - t_start
                
                if result.get("failed"):
                    err_stage = result.get('stage', 'Unk')
                    err_fmt = result.get('fmt', 'Unk')
                    err_msg = result.get('error', 'Unknown')
                    print(f"{prefix} ❌ Failed @ {err_stage} [{err_fmt}]: {err_msg}{cls._PAD}")
                else:
                    d = result
                    # 统计结果
                    max_w = max(v['max_res'][0] for v in d['formats_data'].values())
                    max_h = max(v['max_res'][1] for v in d['formats_data'].values())
                    min_w = min(v['min_res'][0] for v in d['formats_data'].values())
                    min_h = min(v['min_res'][1] for v in d['formats_data'].values())
                    
                    all_fps = set()
                    for v in d['formats_data'].values(): all_fps.update(v['fps_list'])
                    max_br = max(v['max_br'] for v in d['formats_data'].values())
                    
                    res_str = f"max=({max_w},{max_h}), min=({min_w},{min_h})"
                    fps_str = f"fps={max(all_fps)}"
                    br_str = f"br={max_br}"
                    print(f"{prefix} ✅ DONE: {res_str}, {fps_str}, {br_str}{cls._PAD}")

                probe_results[name] = result
                all_timings.append((name, elapsed * 1000, cat, {}))
                cat_timings[cat].append((name, elapsed * 1000, {}))

            print(f"      [{cat}] Done{cls._PAD}")
            cat_timings[cat].append(("__CAT__", (time.time() - cat_t0) * 1000, {}))

        cls._print_report(all_timings, cat_timings, time.time() - t0)
        return {
            'cleaned': cls._build_cleaned(video_codecs, probe_results),
            '_probe_stats': {'total_ms': (time.time() - t0) * 1000},
            'structure': pre.get('structure'), 'raw_data': pre.get('raw_data'),
        }

    @classmethod
    def _run_atomic_probe(cls, name: str, fmt: str, w: int, h: int, fps: int, br: int) -> Tuple[bool, str]:
        q = Queue()
        p = Process(target=_worker_atomic_probe, args=(name, 'w', w, h, fps, br, fmt, q))
        p.start()
        p.join(timeout=10)
        
        if p.is_alive():
            p.terminate()
            p.join()
            return False, "Timeout (10s)"
            
        if p.exitcode != 0:
            return False, f"Crash (code {p.exitcode})"
            
        if not q.empty():
            return q.get()
        return False, "No result"

    @classmethod
    def _calc_br(cls, w, h, fps): return max(1, int(w * h * fps * 0.15))

    @classmethod
    def _probe_encoder(cls, name: str, info: Dict, prefix: str) -> Dict:
        formats = [f for f in info.get('is_encoder', {}).get('video_formats', ['yuv420p']) 
                  if f not in ['cuda', 'd3d11', 'dxva2_vld']]
        
        if not formats:
            return {"failed": True, "error": "No formats", "stage": "Init"}

        all_formats_data = {}
        
        for fmt in formats:
            # 1. 分辨率探测 (修正起点逻辑)
            msg = f"{prefix} [RES] {fmt}{cls._PAD}"
            print(msg, end='\r', flush=True)
            
            min_res, max_res, err_msg = cls._find_res_boundaries(name, fmt)
            
            if not max_res:
                return {"failed": True, "error": err_msg, "stage": "RES", "fmt": fmt}

            # 2. 压力测试 (FPS + Bitrate 整合探测)
            # 移除独立的 _probe_fps_list
            # 直接对 max_res 遍历 FPS，并尝试找到可用码率
            
            fps_candidates = [960, 480, 300, 240, 144, 120, 60, 30, 12, 6, 1]
            valid_fps_list = []
            final_max_br = 0
            
            w, h = max_res
            print(f"{prefix} [STR] {fmt} {w}x{h}{cls._PAD}", end='\r', flush=True)
            
            for fps in fps_candidates:
                # 尝试寻找最大码率 (包含降级逻辑)
                ok, br = cls._find_max_bitrate(name, fmt, w, h, fps)
                if ok:
                    valid_fps_list.append(fps)
                    if br > final_max_br:
                        final_max_br = br

            if not valid_fps_list:
                return {"failed": True, "error": "No FPS support (Stress Test)", "stage": "STR", "fmt": fmt}

            all_formats_data[fmt] = {
                "min_res": min_res,
                "max_res": max_res,
                "fps_list": valid_fps_list,
                "max_br": final_max_br,
                "min_br": 1 # 暂不探测下限
            }

        if not all_formats_data:
            return {"failed": True, "error": "No valid config", "stage": "Final"}
            
        return {"failed": False, "formats_data": all_formats_data}

    @classmethod
    def _find_res_boundaries(cls, name: str, fmt: str) -> Tuple[Optional[Tuple], Optional[Tuple], str]:
        """
        分辨率边界探测。
        上限起点：1920x1080
        下限起点：640x480
        """
        # 1. 基准探测 (上限起点)
        ok, err = cls._run_atomic_probe(name, fmt, 1920, 1080, 30, cls._calc_br(1920, 1080, 30))
        if not ok:
            return (None, None), None, f"Base 1920x1080 failed: {err}"

        # 2. 上限探测 (从 1920x1080 开始)
        max_w, max_h = None, None
        # Width (固定高度 1080)
        lo, hi = 1920, 1920
        while hi <= cls.MAX_LIMIT:
            ok, _ = cls._run_atomic_probe(name, fmt, hi, 1080, 30, cls._calc_br(hi, 1080, 30))
            if ok: lo = hi; hi *= 2
            else: break
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            ok, _ = cls._run_atomic_probe(name, fmt, mid, 1080, 30, cls._calc_br(mid, 1080, 30))
            if ok: lo = mid
            else: hi = mid
        max_w = lo
            
        # Height (固定宽度 1920)
        lo, hi = 1080, 1080
        while hi <= cls.MAX_LIMIT:
            ok, _ = cls._run_atomic_probe(name, fmt, 1920, hi, 30, cls._calc_br(1920, hi, 30))
            if ok: lo = hi; hi *= 2
            else: break
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            ok, _ = cls._run_atomic_probe(name, fmt, 1920, mid, 30, cls._calc_br(1920, mid, 30))
            if ok: lo = mid
            else: hi = mid
        max_h = lo
        
        # 3. 下限探测 (从 640x480 开始向下)
        min_w, min_h = None, None
        # Width (固定高度 480)
        lo, hi = 32, 640
        while lo <= hi:
            mid = (lo + hi) // 2
            ok, _ = cls._run_atomic_probe(name, fmt, mid, 480, 30, cls._calc_br(mid, 480, 30))
            if ok: min_w = mid; hi = mid - 1
            else: lo = mid + 1
            
        # Height (固定宽度 640)
        lo, hi = 32, 480
        while lo <= hi:
            mid = (lo + hi) // 2
            ok, _ = cls._run_atomic_probe(name, fmt, 640, mid, 30, cls._calc_br(640, mid, 30))
            if ok: min_h = mid; hi = mid - 1
            else: lo = mid + 1
        
        return (min_w or 32, min_h or 32), (max_w, max_h), "OK"

    @classmethod
    def _find_max_bitrate(cls, name: str, fmt: str, w: int, h: int, fps: int) -> Tuple[bool, int]:
        """
        寻找最大码率，同时验证 FPS 支持。
        逻辑：先试理论值 -> 失败则降级寻找锚点 -> 二分查找精确值。
        """
        theoretical = cls._calc_br(w, h, fps)
        
        # 1. 尝试理论最大值
        ok, _ = cls._run_atomic_probe(name, fmt, w, h, fps, theoretical)
        if ok:
            return True, theoretical
        
        # 2. 降级寻找锚点 (参考 test_encodercontext.py 逻辑)
        anchor_br = None
        # 尝试比例: 0.5, 0.1
        for ratio in [0.5, 0.1]:
            test_br = int(theoretical * ratio)
            if test_br < 1: test_br = 1
            ok, _ = cls._run_atomic_probe(name, fmt, w, h, fps, test_br)
            if ok:
                anchor_br = test_br
                break
        
        # 3. 如果锚点也没找到，该 FPS 不支持
        if not anchor_br:
            return False, 0
            
        # 4. (可选) 二分查找精确上限，这里简化处理，返回锚点即可证明支持
        # 为保证效率，直接返回锚点作为可用码率
        return True, anchor_br

    @classmethod
    def _classify(cls, video_codecs: Dict) -> Dict[str, Dict]:
        result = {k: {} for k in ['normal', 'special', 'hardware', 'nvenc']}
        special = {'dnxhd', 'h263', 'h261', 'dvvideo'}

        for name, info in video_codecs.items():
            if not (isinstance(info, dict) and info.get("is_encoder") 
                    and not isinstance(info.get("is_encoder"), bool)): continue
            lower = name.lower()
            if '_nvenc' in lower: key = 'nvenc'
            elif '_mf' in lower: key = 'hardware'
            elif any(x in lower for x in ['_qsv', '_d3d12va', '_vaapi', '_videotoolbox', '_dxva2', '_cuvid', '_cuda']):
                if not cls._has_hw_config(info): continue
                key = 'hardware'
            elif name in special: key = 'special'
            else: key = 'normal'
            result[key][name] = info
        return result

    @classmethod
    def _has_hw_config(cls, info: Dict) -> bool:
        encoder_info = info.get('is_encoder', {})
        if not isinstance(encoder_info, dict): return False
        hw_configs = encoder_info.get('hardware_configs', [])
        if not hw_configs: return False
        for config in hw_configs:
            if not isinstance(config, dict): continue
            if config.get('is_supported') is True: return True
            if 'is_supported' not in config and config.get('device_type'): return True
        return False

    @classmethod
    def _print_report(cls, all_timings: List, cat_timings: Dict, total_sec: float):
        print(f"\n    [CORE] {'='*60}\n    [CORE] PROBE COMPLETED: {total_sec:.1f}s")
        sorted_all = sorted([t for t in all_timings if not t[0].startswith("__")], key=lambda x: -x[1])
        print(f"    [CORE] Global Top 5 slowest:\n" + 
              "\n".join(f"      [{c:8}] {n:25}: {m:8.1f}ms" for n, m, c, _ in sorted_all[:5]))
        print(f"    [CORE] {'='*60}")

    @classmethod
    def _build_cleaned(cls, video_codecs, probe_results):
        return {n: {**i, "context": r} for n, i in video_codecs.items() 
                if i.get("type") == "video" and (r := probe_results.get(n))}

class ContextPre:
    MAX_DEPTH, SKIP_KEYS = 6, ["codec"]
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils', 'av_codec_detector']

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        av_codec_cleaned = av_codec_detector.get_cleaned() if av_codec_detector else {}
        sample_contexts = []
        for name, info in list(av_codec_cleaned.items()):
            if not (isinstance(info, dict) and info.get("type") == "video"): continue
            for mode in ['r', 'w']:
                try:
                    ctx = av.CodecContext.create(name, mode)
                    try: ctx.open()
                    except: pass
                    sample_contexts.append(ctx)
                except: continue
        print(f"  [PRE] Structure samples: {len(sample_contexts)}")
        analysis = Destructor(max_depth=cls.MAX_DEPTH).run_analysis(sample_contexts, skip_keys=cls.SKIP_KEYS)
        return {k: analysis[k] for k in ['structure', 'raw_data']}

class ContextPost:
    EXPORT_SCHEMA = ["cleaned", "encoders"]
    
    @classmethod
    def process(cls, core: Dict[str, Any]) -> Dict[str, Any]:
        cleaned = core.get('cleaned', {})
        tested = {n: d for n, d in cleaned.items() if 'context' in d}
        encoders = {n: d for n, d in tested.items() if 'valid_configs' in d.get('context', {})}
        failed = {n: d for n, d in tested.items() if d.get('context', {}).get('failed')}
        print(f"  [POST] Tested: {len(tested)}, Success: {len(encoders)}, Failed: {len(failed)}")
        
        for name, data in encoders.items():
            ctx = data.get('context', {})
            fmt_data = ctx.get('formats_data', {})
            valid_configs = {}
            max_res_data = {"width": 0, "height": 0, "formats": []}
            for fmt, d in fmt_data.items():
                res_key = f"{d['max_res'][0]}x{d['max_res'][1]}"
                valid_configs[fmt] = {res_key: d['fps_list']}
                if d['max_res'][0] * d['max_res'][1] > max_res_data["width"] * max_res_data["height"]:
                    max_res_data = {"width": d['max_res'][0], "height": d['max_res'][1], "formats": [fmt]}
            ctx['valid_configs'] = valid_configs
            ctx['max_resolution'] = max_res_data
            
        return {"cleaned": cleaned, "encoders": encoders, "_export_schema": cls.EXPORT_SCHEMA}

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
    print(f"\n{'='*60}\n🚀 AV CodecContext Detector (Video) {__version__}\n{'='*60}")
    data, meta, updated = _get_cached_pipeline_result()
    print(f"  cleaned: {len(data.get('cleaned', {}))}, encoders: {len(data.get('encoders', {}))}")
    if updated:
        pkg.get_export_manager(prefix=_BASE_PREFIX).export_all(data)

if __name__ == "__main__":
    main()
