#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 容器格式探测器 v91.0 (标准化架构 & 规范导出版)
- [ARCH] 采用 PipelineConfig 标准双层流水线架构
- [FIX] 正确引用 oio_object_destructor 替代废弃的 oio_structure_probe
- [FIX] 使用 oio_object_destructor.clean_nulls 进行数据清洗
- [ENV] 适配 oio_env_detector v3.2.9，使用 brief.env_hash 校验缓存
- [STD] 统一 L2 Producer 和 L1 Processor 职责
- [API] 提供标准化的 get_raw / get_cleaned 接口
- [EXPORT] 规范化导出文件名，并在 outputs 文件中移除 is_input 键
"""

import av
import json
import sys
import os
import re
import copy
from typing import Any, Dict, List, Optional, Set, Tuple, Union

# --- OIO 基础模块导入 ---
import oio_object_destructor
import oio_hash_cacher
import oio_env_detector

clean_nulls = oio_object_destructor.clean_nulls

_SIMPLE_TYPE = (str, int, float, complex, bool, bytes)

# --- 模块配置 ---
SCRIPT_NAME = "av_container_detector"
SCRIPT_VERSION = "v91.0"
REQUIRED_PROBE_VERSION = "v68.32"
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_DEPTH = 6

# 输出文件名
OUTPUT_FILENAME = "av_container_cleaned_outputs.json"
OUTPUT_INDEX_FILENAME = "av_container_index.json"

def print_flush(msg):
    print(msg)
    if hasattr(sys.stdout, 'flush'):
        sys.stdout.flush()

# ============================================================================
# 1. 核心业务逻辑常量与函数
# ============================================================================

def prepare_samples() -> List[Any]:
    """准备探测样本 (L2 辅助)"""
    samples = []
    try:
        source_list = []
        if hasattr(av, 'formats_available'): source_list = av.formats_available
        elif hasattr(av.format, 'Formats') and hasattr(av.format.Formats, 'available'): source_list = av.format.Formats.available
        if not source_list: return []
            
        for fmt_name in sorted(source_list):
            try: samples.append(av.ContainerFormat(fmt_name, 'w'))
            except: pass
            try: samples.append(av.ContainerFormat(fmt_name, 'r'))
            except: pass
    except Exception as e: pass
    return samples

OPTION_FILTER_KEYS = {'flags', 'offset', 'unit'}

def transform_options(options_list: List[Dict]) -> Dict[str, Dict]:
    if not isinstance(options_list, list): return {}
    result = {}
    for opt in options_list:
        if not isinstance(opt, dict): continue
        name = opt.get('name'); opt_type = opt.get('type', 'UNKNOWN')
        if not name: continue
        new_opt = {}
        choices = opt.get('choices')
        if choices and isinstance(choices, list):
            processed_choices = {}
            for choice in choices:
                if not isinstance(choice, dict): continue
                c_name = choice.get('name'); c_val = choice.get('value')
                c_help = choice.get('help'); c_is_default = choice.get('is_default')
                choice_key = None
                if opt_type in ('INT', 'FLOAT', 'DOUBLE', 'FLAGS') and c_val is not None: choice_key = str(c_val)
                elif c_name: choice_key = c_name
                if choice_key:
                    choice_data = {}
                    if c_name: choice_data['name'] = c_name
                    if c_help: choice_data['help'] = c_help
                    if c_is_default: choice_data['is_default'] = c_is_default
                    processed_choices[choice_key] = choice_data
            if processed_choices: new_opt['choices'] = processed_choices
        for k, v in opt.items():
            if k == 'name' or k == 'choices' or k in OPTION_FILTER_KEYS: continue 
            new_opt[k] = v
        if new_opt: result[name] = new_opt
    return result

def process_raw_data(raw_data_map: Dict[int, Dict]) -> Dict[str, Dict]:
    """[L1 Internal] 容器数据清洗逻辑"""
    final_result = {}
    for idx, item in raw_data_map.items():
        if not isinstance(item, dict): continue
        name = item.get('name')
        if not name: continue
        if name not in final_result:
            final_result[name] = {"name": name, "is_input": {}, "is_output": {}}
        
        is_in = item.get('is_input', False); is_out = item.get('is_output', False)
        
        if is_in:
            target = final_result[name]['is_input']
            extracted = {}
            skip_keys = {'name', 'descriptor', 'is_input', 'is_output', 'flags', 'input', 'output'}
            raw_options = item.get('options')
            if raw_options: extracted['options'] = transform_options(raw_options)
            for k, v in item.items():
                if k not in skip_keys and k != 'options': extracted[k] = v
            descriptor_obj = item.get('descriptor')
            if isinstance(descriptor_obj, dict):
                desc_name = descriptor_obj.get('name')
                if desc_name: extracted['descriptor'] = desc_name
            target.update(extracted)
            
        elif is_out:
            target = final_result[name]['is_output']
            extracted = {}
            skip_keys = {'name', 'descriptor', 'is_input', 'is_output', 'flags', 'input', 'output'}
            raw_options = item.get('options')
            if raw_options: extracted['options'] = transform_options(raw_options)
            for k, v in item.items():
                if k not in skip_keys and k != 'options': extracted[k] = v
            descriptor_obj = item.get('descriptor')
            if isinstance(descriptor_obj, dict):
                desc_name = descriptor_obj.get('name')
                if desc_name: extracted['descriptor'] = desc_name
            target.update(extracted)
            
    return final_result

# ============================================================================
# 2. 流水线业务层
# ============================================================================

def _produce_core_scan() -> Dict[str, Any]:
    """[L2 Producer] 核心数据生产者"""
    samples = prepare_samples()
    print_flush(f"  [L2] Running deep scan (Depth: {MAX_DEPTH}) on {len(samples)} samples...")
    
    probe = oio_object_destructor.Destructor(max_depth=MAX_DEPTH)
    SCAN_ARGS = {}
    
    analysis_result = probe.run_analysis(samples, **SCAN_ARGS)
    
    structure_map = analysis_result.get('structure')
    raw_data_map = analysis_result.get('raw_data')
    
    target_type_name = None
    for t_name in structure_map.keys():
        if 'ContainerFormat' in t_name or 'Format' in t_name: 
            target_type_name = t_name
            break
    
    raw_payload = {
        'structure': structure_map,
        'raw_data': { 'ContainerFormat': raw_data_map.get(target_type_name, {}) if target_type_name else {} }
    }
    print_flush(f"  [L2] Scan finished (Type: {target_type_name}).")
    return raw_payload

def _process_scan_result(raw_payload: Dict[str, Any]) -> Dict[str, Any]:
    """[L1 Processor] 数据后处理器"""
    print_flush(f"  [L1] Processing container data (Cleaning & Merging)...")
    
    raw_data = raw_payload['raw_data'].get('ContainerFormat', {})
    structure = raw_payload['structure']
    
    processed = process_raw_data(raw_data)
    
    clean_exceptions = ['min', 'max', 'default', 'plane']
    processed = clean_nulls(processed, exceptions=clean_exceptions)
    
    if processed is None: processed = {}
    
    result = {
        "formats": processed,
        "structure": structure,
        "raw": raw_data
    }
    print_flush(f"  [L1] Processing finished.")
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

    # 1. 最低版本校验
    current_probe_version = oio_object_destructor.__version__
    parts_req = list(map(int, REQUIRED_PROBE_VERSION.replace('v', '').split('.')))
    parts_curr = list(map(int, current_probe_version.replace('v', '').split('.')))
    is_valid = True
    for r, c in zip(parts_req, parts_curr):
        if c < r: is_valid = False; break
    if not is_valid:
        raise RuntimeError(f"依赖模块版本过低 (当前: {current_probe_version}, 需要: {REQUIRED_PROBE_VERSION})")

    # 2. 获取环境完整包
    print_flush("Step 1: Checking Environment Context...")
    env_detector = oio_env_detector.EnvironmentDetector()
    full_env_pkg = env_detector.get_brief()

    # 3. 显式提取元数据和简报
    env_meta = full_env_pkg.get("_meta")
    env_brief = full_env_pkg.get("brief")
    env_hash = env_brief.get("env_hash") if env_brief else None

    # 4. 初始化缓存管理器
    cache_mgr = oio_hash_cacher.get_cache_manager(cache_dir=OUTPUT_DIR)

    # 5. 构建 PipelineConfig
    config = oio_hash_cacher.PipelineConfig(
        core_ns='av_container_core', core_id='deep_scan_v1', core_ver='scan_v1.0',
        final_ns='av_container_detector', final_id='main_result', final_ver=f'res_{SCRIPT_VERSION}',
        core_producer=_produce_core_scan,
        post_processor=_process_scan_result,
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

    # 6. 执行流水线
    print_flush("Step 2: Running Pipeline (Cache Check / Regeneration)...")
    result = cache_mgr.get_or_run_pipeline(config)
    
    _MEMORY_CACHE = result
    return result

def get_cleaned(filter_key: str, filter_value: Any = None) -> Dict[str, Dict]:
    data = get_raw().get("formats", {})
    result = {}
    for name, item in data.items():
        if filter_key not in item: continue
        val = item[filter_key]
        if filter_value is None:
            if val: result[name] = item
        else:
            if val == filter_value: result[name] = item
    return result

def get_containers() -> Dict[str, Dict]:
    """
    快捷接口：获取所有输出容器
    [EXPORT] 规范化：移除 is_input 键，仅保留输出相关配置
    """
    data = get_cleaned('is_output')
    cleaned_outputs = {}
    for name, item in data.items():
        # 使用 deepcopy 避免修改内存缓存中的原始数据结构
        item_copy = copy.deepcopy(item)
        item_copy.pop('is_input', None)
        cleaned_outputs[name] = item_copy
    return cleaned_outputs

def get_raw_data() -> Dict[int, Dict]:
    return get_raw()['raw']

def get_structure() -> Dict[str, Any]:
    return get_raw()['structure']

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
    formats = full_cache.get("formats", {})
    
    total_count = len(formats)
    output_count = sum(1 for v in formats.values() if v.get("is_output"))
    input_count = sum(1 for v in formats.values() if v.get("is_input"))
    
    print_flush(f"  总计:   {total_count} 个")
    print_flush(f"  输出:   {output_count} 个")
    print_flush(f"  输入:   {input_count} 个")
    print_flush("-" * 60)

    print_flush("正在导出数据文件...")
    # 1. 结构数据
    save_json_with_meta("av_container_structure.json", full_cache.get('structure'), full_cache)
    # 2. 原始数据
    save_json_with_meta("av_container_raw.json", full_cache.get('raw'), full_cache)
    # 3. 清洗后的完整数据
    save_json_with_meta("av_container_cleaned.json", full_cache.get('formats'), full_cache)
    # 4. 清洗后的输出数据 (自动处理 is_input 移除)
    save_json_with_meta(OUTPUT_FILENAME, get_containers(), full_cache)
    
    print_flush("  📊 正在生成高频查询索引...")
    
    # 使用处理过的 get_containers() 数据生成索引，确保索引数据源与导出文件一致
    output_containers_data = get_containers()
    output_containers_keys = list(output_containers_data.keys())
    
    index_data = {
        "all_outputs": output_containers_keys,
        "video_containers": [k for k, v in output_containers_data.items() if 'video' in v.get('descriptor', '').lower()],
        "audio_containers": [k for k, v in output_containers_data.items() if 'audio' in v.get('descriptor', '').lower()],
        "subtitle_containers": [k for k, v in output_containers_data.items() if 'subtitle' in v.get('descriptor', '').lower()],
    }
    save_json_with_meta(OUTPUT_INDEX_FILENAME, index_data, full_cache)
    
    print_flush("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
