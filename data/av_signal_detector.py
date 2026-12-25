#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 信号格式探测器 v92.2 (规范导出版)
- [FIX] 移除类结构，改为全局函数模式 (无 self)
- [FIX] 修复 clean_nulls 调用，允许递归清洗 components 内部
- [FIX] 移除 plane/0 值，仅保留有效元数据
- [EXPORT] 规范化导出文件名：raw、cleaned、outputs
- [EXPORT] 明确数据处理层级：raw 不清理，cleaned 只清理，outputs 筛选并移除 is_input
"""

import av
import json
import sys
import os
import subprocess
import copy
from typing import Dict, Any, List, Optional

# --- OIO 基础模块导入 ---
import oio_object_destructor
import oio_hash_cacher
import oio_env_detector

env_detector = oio_env_detector.EnvironmentDetector()

# --- 模块配置 ---
SCRIPT_NAME = "av_signal_detector"
SCRIPT_VERSION = "v92.2"
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_DEPTH = 4

# 输出文件名（规范化命名）
OUTPUT_RAW_FILENAME = "av_signal_raw.json"
OUTPUT_CLEANED_FILENAME = "av_signal_cleaned.json"
OUTPUT_OUTPUTS_FILENAME = "av_signal_cleaned_outputs.json"
OUTPUT_STRUCTURE_FILENAME = "av_signal_structure.json"

def print_flush(msg):
    print(msg)
    if hasattr(sys.stdout, 'flush'):
        sys.stdout.flush()

# ============================================================================
# 1. 样本准备与辅助处理函数
# ============================================================================

def _run_ffmpeg(args: List[str]) -> str:
    """运行FFmpeg命令并返回输出"""
    try:
        env = {k: v for k, v in os.environ.items() 
               if k in ["PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"]}
        result = subprocess.run(
            ['ffmpeg'] + args,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='ignore',
            timeout=15,
            env=env
        )
        return result.stdout
    except Exception:
        return ""

def _fetch_cli_data() -> Dict[str, Dict]:
    """
    从 FFmpeg CLI 获取格式列表 (修复表头解析)
    """
    cli_data = {'video': {}, 'audio': {}}
    
    # --- 1. 获取像素格式 ---
    pix_output = _run_ffmpeg(['-hide_banner', '-pix_fmts'])
    if pix_output:
        lines = pix_output.split('\n')
        parsing = False
        for line in lines:
            if not parsing:
                if '---' in line:
                    parsing = True
                continue
            if not line.strip(): continue
            
            parts = line.split()
            if len(parts) >= 4:
                name = parts[1]
                if not any(c.isalpha() for c in name): continue
                try:
                    cli_data['video'][name] = {
                        'flags': parts[0],
                        'nb_components': int(parts[2]),
                        'bits_per_pixel': int(parts[3])
                    }
                except ValueError: pass

    # --- 2. 获取采样格式 ---
    sample_output = _run_ffmpeg(['-hide_banner', '-sample_fmts'])
    if sample_output:
        lines = sample_output.strip().split('\n')
        for i, line in enumerate(lines):
            if i == 0: continue
            if not line.strip(): continue
            
            parts = line.split()
            if len(parts) >= 2:
                name = parts[0]
                if name == 'NAME': continue
                cli_data['audio'][name] = {'depth_str': parts[1]}
    return cli_data

def _prepare_pyav_samples(cli_data: Dict) -> List[Any]:
    """基于 CLI 列表构建 PyAV 对象"""
    samples = []
    for name in cli_data['video'].keys():
        try: samples.append(av.VideoFormat(name))
        except: pass
    for name in cli_data['audio'].keys():
        try: samples.append(av.AudioFormat(name))
        except: pass
    return samples

def _post_process_components(item: Dict):
    """
    处理 Video 的 Components 结构
    """
    if 'components' not in item: return
    raw_comps = item['components']
    if not raw_comps:
        del item['components']
        return

    if isinstance(raw_comps, dict):
        raw_comps = list(raw_comps.values())

    new_comps = {}
    all_planes_zero = True
    for comp in raw_comps:
        if not isinstance(comp, dict): continue
        idx_val = comp.get('index')
        idx_key = idx_val if idx_val is not None else len(new_comps)
        if comp.get('plane', 0) != 0: all_planes_zero = False
        new_comp = dict(comp)
        if 'index' in new_comp: del new_comp['index']
        new_comps[str(idx_key)] = new_comp

    if all_planes_zero:
        for comp in new_comps.values():
            if 'plane' in comp: del comp['plane']
    item['components'] = new_comps

# ============================================================================
# 2. 流水线业务层
# ============================================================================

def _produce_raw_probe() -> Dict[str, Any]:
    """
    [L2 Producer] 核心探测生产者
    """
    print_flush(f"  [L2] Fetching CLI data...")
    cli_data = _fetch_cli_data()
    samples = _prepare_pyav_samples(cli_data)
    print_flush(f"  [L2] Running deep scan (Depth: {MAX_DEPTH}) on {len(samples)} samples...")
    
    probe = oio_object_destructor.Destructor(max_depth=MAX_DEPTH)
    SCAN_ARGS = {} 
    analysis_result = probe.run_analysis(samples, terminate_types=[], skip_keys=SCAN_ARGS)
    
    all_schemas = oio_object_destructor.Destructor.get_schema(analysis_result)
    all_raw_data = oio_object_destructor.Destructor.get_raw_data(analysis_result)

    if not all_schemas:
        print_flush("  [L2] No schema found.")
        return {'structure': {}, 'raw_data': {}, 'raw_formats': {}, 'cli_data': cli_data}
    
    # [EXPORT] 构建原始格式映射（不做任何清理）
    raw_formats = {}
    for class_type, instances in all_raw_data.items():
        if isinstance(instances, dict):
            for idx, item in instances.items():
                if not isinstance(item, dict): continue
                name = item.get('name')
                if name:
                    raw_formats[name] = dict(item)
    
    print_flush(f"  [L2] Identified {len(raw_formats)} raw formats.")
    
    return {
        'structure': all_schemas,
        'raw_data': all_raw_data,
        'raw_formats': raw_formats,  # [EXPORT] 新增原始格式数据
        'cli_data': cli_data
    }

def _process_raw_data(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    [L1 Processor - Stage 1] 处理原始数据（不做清理，只合并和推断）
    """
    print_flush(f"  [L1-1] Processing raw data (Merging & Inference)...")
    
    raw_map = payload.get('raw_data', {})
    structure_map = payload.get('structure', {})
    cli_data = payload.get('cli_data', {})
    
    final_result = {}
    for class_type, instances in raw_map.items():
        if isinstance(instances, dict):
            for idx, item in instances.items():
                if not isinstance(item, dict): continue
                name = item.get('name')
                if not name: continue
                final_result[name] = dict(item)
    
    # 对所有条目进行类型推断和 CLI 信息合并
    for name, item in final_result.items():
        # 1. 推断 Type
        fmt_type = 'unknown'
        if name in cli_data['video']: fmt_type = 'video'
        elif name in cli_data['audio']: fmt_type = 'audio'
        item['type'] = fmt_type
        
        # 2. 获取 CLI 补充信息
        cli_info = {}
        if fmt_type == 'video': cli_info = cli_data.get('video', {}).get(name, {})
        elif fmt_type == 'audio': cli_info = cli_data.get('audio', {}).get(name, {})
        
        # 3. 合并标志位
        flags = cli_info.get('flags', '')
        if not item.get('is_input'): item['is_input'] = 'I' in flags
        if not item.get('is_output'): item['is_output'] = 'O' in flags
        
        # 4. 视频特有处理
        if fmt_type == 'video':
            if not item.get('is_hwaccel'): item['is_hwaccel'] = 'H' in flags
            if not item.get('is_paletted'): item['is_paletted'] = 'P' in flags
            if not item.get('is_bit_stream'): item['is_bit_stream'] = 'B' in flags
            
            _post_process_components(item)
            
            # 推断布局和色彩空间
            layout = 'packed'
            color_space = 'OTHER'
            
            components = item.get('components')
            if components and not item.get('is_paletted') and not item.get('is_hwaccel'):
                comp_list = list(components.values()) if isinstance(components, dict) else components
                planes = [c.get('plane', 0) for c in comp_list if isinstance(c, dict)]
                unique_planes = set(planes)
                
                if len(unique_planes) == 1: layout = 'packed'
                elif len(unique_planes) == 2: layout = 'semi-planar'
                elif len(unique_planes) >= 3: layout = 'planar'
                
                if 'xyz' in name: color_space = 'XYZ'
                elif len(comp_list) <= 2: color_space = 'GRAY'
                else:
                    has_luma = any(c.get('is_luma', False) for c in comp_list if isinstance(c, dict))
                    color_space = 'YUV' if has_luma else 'RGB'
            
            item['layout'] = layout
            item['color_space'] = color_space
    
    print_flush(f"  [L1-1] Raw data processing finished ({len(final_result)} formats).")
    
    return {
        "formats": final_result,
        "structure": structure_map,
        "raw_map": raw_map
    }

def _process_cleaned_data(raw_formats: Dict[str, Dict]) -> Dict[str, Dict]:
    """
    [L1 Processor - Stage 2] 清理数据（不做筛选）
    """
    print_flush(f"  [L1-2] Cleaning data (No filtering)...")
    
    cleaned_result = {}
    for name, item in raw_formats.items():
        # 深拷贝避免修改原始数据
        item_copy = copy.deepcopy(item)
        
        # 清洗数据（只做清理，不做筛选）
        clean_item = oio_object_destructor.clean_nulls(
            item_copy, 
            exceptions=['default', 'min', 'max', 'depth_str', 'plane'] 
        )
        
        if clean_item:
            cleaned_result[name] = clean_item
    
    print_flush(f"  [L1-2] Cleaning finished ({len(cleaned_result)} formats).")
    return cleaned_result

def _process_outputs_data(cleaned_formats: Dict[str, Dict]) -> Dict[str, Dict]:
    """
    [L1 Processor - Stage 3] 生成输出数据（筛选 is_output 为真，且移除 is_input 键）
    """
    print_flush(f"  [L1-3] Filtering outputs (is_output=True)...")
    
    outputs_result = {}
    for name, item in cleaned_formats.items():
        if not item.get('is_output'):
            continue
        
        # 深拷贝避免修改原始数据
        item_copy = copy.deepcopy(item)

        # 也移除临时推理字段（如 is_hwaccel、is_paletted 等基于标志位推导的字段）
        # 保留业务逻辑字段（layout、color_space 等）
        temp_fields = ['is_hwaccel', 'is_paletted', 'is_bit_stream']
        for field in temp_fields:
            item_copy.pop(field, None)
        
        outputs_result[name] = item_copy
    
    print_flush(f"  [L1-3] Outputs filtering finished ({len(outputs_result)} formats).")
    return outputs_result

def _process_signal_data(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    [L1 Processor] 数据后处理（三阶段：raw -> cleaned -> outputs）
    """
    print_flush(f"  [L1] Processing signal data...")
    
    raw_map = payload.get('raw_data', {})
    structure_map = payload.get('structure', {})
    raw_formats = payload.get('raw_formats', {})
    
    # 第一阶段：处理原始数据（不做清理，只合并和推断）
    stage1_result = _process_raw_data(payload)
    raw_processed = stage1_result['formats']
    
    # 第二阶段：清理数据（不做筛选）
    cleaned_formats = _process_cleaned_data(raw_processed)
    
    # 第三阶段：生成输出数据（筛选 is_output 为真，且移除 is_input 键）
    outputs_formats = _process_outputs_data(cleaned_formats)
    
    result = {
        "formats": cleaned_formats,        # [EXPORT] cleaned 数据（已清理，未筛选）
        "outputs": outputs_formats,        # [EXPORT] outputs 数据（已清理且已筛选）
        "structure": structure_map,
        "raw": raw_map,
        "raw_formats": raw_formats        # [EXPORT] raw 数据（未清理）
    }
    print_flush(f"  [L1] All processing finished.")
    return result

# ============================================================================
# 3. 公共 API
# ============================================================================

_MEMORY_CACHE: Optional[Dict[str, Any]] = None

def get_raw(force_update: bool = False) -> Dict[str, Any]:
    """[API] 获取原始完整数据"""
    global _MEMORY_CACHE
    if _MEMORY_CACHE is not None and not force_update:
        return _MEMORY_CACHE

    print_flush("Step 1: Checking Environment Context...")
    full_env_pkg = env_detector.get_brief()
    env_meta = full_env_pkg.get("_meta")
    env_brief = full_env_pkg.get("brief")
    env_hash = env_brief.get("env_hash") if env_brief else None

    cache_mgr = oio_hash_cacher.get_cache_manager(cache_dir=OUTPUT_DIR)

    config = oio_hash_cacher.PipelineConfig(
        core_ns='av_signal_probe', core_id='deep_scan_v1', core_ver='scan_v1.0',
        final_ns='av_signal_detector', final_id='main_result', final_ver=f'res_{SCRIPT_VERSION}',
        core_producer=_produce_raw_probe,
        post_processor=_process_signal_data,
        script_name=SCRIPT_NAME,
        script_path=os.path.abspath(__file__),
        script_version=SCRIPT_VERSION,
        modules_map={
            "oio_object_destructor": oio_object_destructor,
            "oio_hash_cacher": oio_hash_cacher
        },
        env_hash=env_hash,
        env_brief=env_brief,
        env_meta=env_meta,
        core_deps_modifier=lambda deps: {k:v for k,v in deps.items() if k != 'script_hash'},
        verbose=True
    )

    print_flush("Step 2: Running Pipeline (Cache Check / Regeneration)...")
    result = cache_mgr.get_or_run_pipeline(config)
    
    _MEMORY_CACHE = result
    return result

def get_raw_data() -> Dict[str, Dict]:
    """[API] 获取原始格式数据（不做任何清理）"""
    return get_raw().get("raw_formats", {})

def get_cleaned() -> Dict[str, Dict]:
    """[API] 获取清理后的格式数据（只清理，不筛选）"""
    return get_raw().get("formats", {})

def get_outputs() -> Dict[str, Dict]:
    """[API] 获取输出格式数据（已筛选 is_output=True，已移除 is_input）"""
    return get_raw().get("outputs", {})

def save_json_with_meta(filename: str, data: Any, full_result: Dict):
    full_path = os.path.join(OUTPUT_DIR, filename)
    final_data = {"_meta_data": full_result.get("_meta_data")}
    if isinstance(data, dict): final_data.update(data)
    elif isinstance(data, list): final_data["payload"] = data
    else: final_data["payload"] = data
    with open(full_path, "w", encoding="utf-8") as f:
        json.dump(final_data, f, indent=2, ensure_ascii=False)

# ============================================================================
# 4. CLI 入口
# ============================================================================

def main():
    print_flush("\n" + "="*60)
    print_flush(f"🚀 {SCRIPT_NAME} {SCRIPT_VERSION}")
    print_flush("="*60)
    
    full_cache = get_raw()
    metadata = full_cache.get("_meta_data", {})
    
    print_flush("-" * 60)
    print_flush("📊 数据统计简报:")
    
    raw_formats = get_raw_data()
    cleaned_formats = get_cleaned()
    outputs_formats = get_outputs()
    
    raw_count = len(raw_formats)
    cleaned_count = len(cleaned_formats)
    outputs_count = len(outputs_formats)
    
    video_count = sum(1 for v in cleaned_formats.values() if v.get('type') == 'video')
    audio_count = sum(1 for v in cleaned_formats.values() if v.get('type') == 'audio')
    
    print_flush(f"  Raw:     {raw_count} 个 (未清理)")
    print_flush(f"  Cleaned: {cleaned_count} 个 (已清理)")
    print_flush(f"  Outputs: {outputs_count} 个 (已筛选 is_output=True)")
    print_flush(f"  - 其中 视频: {video_count} 个")
    print_flush(f"  - 其中 音频: {audio_count} 个")
    print_flush("-" * 60)
    
    print_flush("正在导出数据文件...")
    # [EXPORT] 规范化导出文件名
    save_json_with_meta(OUTPUT_STRUCTURE_FILENAME, full_cache.get('structure'), full_cache)
    save_json_with_meta(OUTPUT_RAW_FILENAME, raw_formats, full_cache)
    save_json_with_meta(OUTPUT_CLEANED_FILENAME, cleaned_formats, full_cache)
    save_json_with_meta(OUTPUT_OUTPUTS_FILENAME, outputs_formats, full_cache)
    
    print_flush("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
