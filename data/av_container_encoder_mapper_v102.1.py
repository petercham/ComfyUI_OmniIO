#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 容器-编码器映射探测器 v102.1 (现代化架构 + 任务调度优化)
- [FIX] 修复 Stream OK 统计错误
- [NEW] 显示被跳过的容器列表
- [FIX] 硬件编码器后缀识别
- [NEW] 优化单进程性能
- [NEW] 采用 subprocess 隔离，按容器分批执行
- [NEW] 引入 av_compatibility_tester.py 作为执行引擎
- [FIX] 缓存失效问题
- [NEW] 提高过滤透明度
"""

import json
import sys
import os
import time
from typing import Dict, Any, List, Set, Tuple, Optional
from collections import defaultdict

import av

# --- OIO 基础模块导入 (新架构) ---
try:
    import oio_hash_cacher
    import oio_env_detector
except ImportError as e:
    print(f">>> ERROR: Cannot import OIO modules: {e}")
    sys.exit(1)

# --- 业务依赖导入 (保持 v1.4.7 的原始依赖) ---
import av_codecs_detector
import av_container_detector
import av_compatibility_tester

SCRIPT_NAME = "av_container_encoder_mapper"
SCRIPT_VERSION = "v102.1" # <--- Increment version to force cache update
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))

# --- 配置区域 (保持 v1.4.7 原始设置) ---
TIMEOUT_SECONDS = 30.0
MAX_WORKERS = 1
MAX_TASKS_PER_CHILD = 1

PROTOCOL_CONTAINERS = {}

# 容器基础参数 (v1.4.7 保持为空，依赖默认值)
SPECIAL_CONTAINERS = {}

DEFAULT_WIDTH = 64
DEFAULT_HEIGHT = 64
DEFAULT_RATE = 1

CONTAINER_TYPES = {
    "audio_only": [
        # v1.4.7 中保留为空列表，由数据清洗逻辑决定
    ],
    "subtitle_only": [
        # v1.4.7 中保留为空
    ],
}

USELESS_ENCODERS = set() # v1.4.7 中为空

def print_flush(msg, **kwargs):
    try:
        print(msg, **kwargs)
    except UnicodeEncodeError:
        safe_msg = msg.encode('ascii', 'ignore').decode('ascii')
        print(safe_msg, **kwargs)
    if hasattr(sys.stdout, 'flush'):
        sys.stdout.flush()

# 全局变量用于子进程访问
GLOBAL_HW_SUFFIXES = set()

# ============================================================================
# 2. 流水线业务层 (新架构 + 任务调度优化)
# ============================================================================

def _produce_raw_mapping() -> Dict[str, Any]:
    """[L2 Producer] 执行昂贵的映射扫描任务 (通过 subprocess 隔离按容器分批)"""
    print_flush(f"  [L2] Starting Mapping Scan (using subprocess isolation by container)...")

    # --- 1. 获取环境与数据 ---
    try:
        env_pkg = oio_env_detector.EnvironmentDetector().get_brief()
        env_brief = env_pkg.get("brief", {})
        hw_data = env_brief.get("hardware_acceleration", {})
        hw_suffixes = set(hw_data.keys())
        print_flush(f"  [L2] HW Suffixes detected: {', '.join(sorted(hw_suffixes))}")
    except Exception as e:
        print_flush(f"  [L2] Warning: Failed to load env brief ({e}), assuming no HW.")
        hw_suffixes = set()

    # 补充已知硬件后缀，防止漏网之鱼
    KNOWN_HW_SUFFIXES = {'_nvenc', '_mf', '_amf', '_qsv', '_vaapi', '_d3d12va', '_videotoolbox'}
    target_hw_suffixes = hw_suffixes.union(KNOWN_HW_SUFFIXES)

    # 设置全局变量，供 _apply_encoder_strategy 使用 (如果在主进程中需要的话，但本次 subprocess 模式不需要)
    global GLOBAL_HW_SUFFIXES
    GLOBAL_HW_SUFFIXES = target_hw_suffixes

    try:
        containers_meta = av_container_detector.get_cleaned("is_output")
        encoders_dict = av_codecs_detector.get_encoders()
    except Exception as e:
        print_flush(f"  [L2] Error loading dependencies: {e}")
        return {}

    if not encoders_dict or not containers_meta:
        print_flush("  [L2] No data to scan.")
        return {}

    # --- 2. 准备容器列表 & 记录过滤信息 ---
    all_containers_from_source = set(containers_meta.keys())
    # Filter out protocol containers
    filtered_by_protocol = {name for name in all_containers_from_source if name in PROTOCOL_CONTAINERS}
    # Filter out device/grab containers
    filtered_by_descriptor = set()
    containers_list = []
    for name, c_info in containers_meta.items():
        if name in PROTOCOL_CONTAINERS: continue
        descriptor = c_info.get("descriptor", "").lower()
        if "device" in descriptor or "grab" in descriptor:
            filtered_by_descriptor.add(name)
            continue
        containers_list.append(name)

    print_flush(f"  [L2] Loaded {len(all_containers_from_source)} containers from source.")
    print_flush(f"  [L2] Filtered out by PROTOCOL_CONTAINERS: {len(filtered_by_protocol)} -> {sorted(list(filtered_by_protocol))}")
    print_flush(f"  [L2] Filtered out by descriptor ('device'/'grab'): {len(filtered_by_descriptor)} -> {sorted(list(filtered_by_descriptor))}")
    print_flush(f"  [L2] Final list for testing: {len(containers_list)} -> {sorted(list(containers_list))}")


    # --- 3. 分类编码器 (用于统计等，本次流程不直接用) ---
    software_encoders = []
    hw_encoders_groups = defaultdict(list)
    
    all_encoders_list = []
    
    for enc_name, enc_obj in encoders_dict.items():
        if isinstance(enc_obj, dict) and enc_obj.get("is_encoder"):
            enc_type = enc_obj.get("type", "unknown")
            if "video" in enc_type.lower(): final_type = "video"
            elif "audio" in enc_type.lower(): final_type = "audio"
            elif "subtitle" in enc_type.lower(): final_type = "subtitle"
            else: final_type = "unknown"
            
            all_encoders_list.append((enc_name, final_type))
    
    for enc_name, enc_type in all_encoders_list:
        matched_suffix = None
        for suffix in target_hw_suffixes:
            if enc_name.endswith(suffix):
                matched_suffix = suffix
                break
        
        if matched_suffix:
            hw_encoders_groups[matched_suffix].append((enc_name, enc_type))
        else:
            software_encoders.append((enc_name, enc_type))

    print_flush(f"  [L2] Found {len(software_encoders)} soft, {len(all_encoders_list)-len(software_encoders)} hw encoders.")

    # --- 4. 初始化与恢复 ---
    json_output_path = os.path.join(OUTPUT_DIR, "container_encoder_mapping_raw.json")
    raw_result = {}

    # 尝试从旧 JSON 恢复
    if os.path.exists(json_output_path):
        print_flush(f"  [L2] Checking existing JSON resume file...")
        try:
            with open(json_output_path, 'r', encoding='utf-8') as f:
                full_json = json.load(f)
            json_ver = full_json.get("_meta_data", {}).get("script", {}).get("version")
            if json_ver == SCRIPT_VERSION:
                print_flush(f"  [L2] Version matched ({json_ver}), attempting resume...")
                raw_result = {k:v for k,v in full_json.items() if k != "_meta_data"}
            else:
                print_flush(f"  [L2] Version mismatch. Starting fresh scan.")
                raw_result = {}
        except Exception as e:
            print_flush(f"  [L2] Failed to load JSON: {e}, starting fresh.")
            raw_result = {}
    
    valid_containers = set(containers_list)
    keys_to_remove = [k for k in raw_result if k not in valid_containers]
    if keys_to_remove:
        print_flush(f"  [L2] Cleaning up {len(keys_to_remove)} outdated entries.")
        for k in keys_to_remove:
            del raw_result[k]

    # 初始化 raw_result
    for container in containers_list:
        if container not in raw_result:
            raw_result[container] = {
                "video_encoders": [], "audio_encoders": [], "subtitle_encoders": [],
                "_stream": {"video_encoders": [], "audio_encoders": [], "subtitle_encoders": []}
            }
        else:
            if "_stream" not in raw_result[container]: raw_result[container]["_stream"] = {}
            for k in ["video_encoders", "audio_encoders", "subtitle_encoders"]:
                if k not in raw_result[container]["_stream"]: raw_result[container]["_stream"][k] = []
                if k not in raw_result[container]: raw_result[container][k] = []

    # --- 5. 执行扫描 (使用 subprocess 隔离，按容器分批) ---
    import subprocess

    def run_container_all_encoders(container_name, hw_suffixes_json_str, patch_config_json_str):
        """在 subprocess 中运行对单个容器的所有编码器测试"""
        # 构造 av_compatibility_tester.py 的绝对路径
        tester_script_path = os.path.join(OUTPUT_DIR, "av_compatibility_tester.py")
        
        try:
            cmd = [
                sys.executable, tester_script_path,
                "--container-all-encoders",
                container_name, hw_suffixes_json_str, patch_config_json_str
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS * 10) # Longer timeout per container
            if result.returncode == 0:
                output = result.stdout.strip()
                # Extract last non-empty line as potential JSON
                lines = [line.strip() for line in output.split('\n') if line.strip()]
                if not lines:
                    print(f"  [L2] Subprocess for container {container_name} returned empty output. STDERR: {result.stderr.strip()}")
                    return []
                potential_json_line = lines[-1] # Take the last non-empty line
                try:
                    parsed_result = json.loads(potential_json_line) # Parse the extracted line
                    if "results" in parsed_result:
                        return parsed_result["results"] # List of (c, enc, typ, is_stream, is_mux, error_msg)
                    else:
                        print(f"  [L2] Subprocess for container {container_name} returned unexpected structure: {parsed_result}")
                        return []
                except json.JSONDecodeError:
                    print(f"  [L2] Subprocess for container {container_name} returned invalid JSON in last line: {potential_json_line}. STDERR: {result.stderr.strip()}")
                    return []
            else:
                error_msg = result.stderr.strip()
                print(f"  [L2] Subprocess FAILED (exit code {result.returncode}) for container {container_name}: {error_msg}")
                return []
        except subprocess.TimeoutExpired:
            print(f"  [L2] Subprocess timed out for container {container_name}")
            return []
        except Exception as e:
            print(f"  [L2] Subprocess call error for container {container_name}: {e}")
            return []


    total_containers = len(containers_list)
    print_flush(f"  [L2] Running scan across {total_containers} containers using subprocess isolation...")

    hw_suffixes_json_str = json.dumps(list(GLOBAL_HW_SUFFIXES))
    patch_config_json_str = json.dumps(None) 

    completed_containers = 0
    successful_containers = 0
    failed_containers = 0

    for i, container_name in enumerate(containers_list):
        # 检查是否已存在结果（从缓存恢复）
        if container_name in raw_result and \
           (raw_result[container_name].get("video_encoders") or \
            raw_result[container_name].get("audio_encoders") or \
            raw_result[container_name].get("subtitle_encoders")):
            print_flush(f"  [L2] Container {container_name} already has results, skipping.")
            completed_containers += 1
            successful_containers += 1
            continue

        container_index = i + 1
        start_time = time.time()

        print_flush(f"  [L2] Testing container [{container_index}/{total_containers}]: {container_name} ... ", end="")
        
        batch_results = run_container_all_encoders(container_name, hw_suffixes_json_str, patch_config_json_str)

        duration = time.time() - start_time
        completed_containers += 1

        if batch_results is not None: # Got some results back, even if empty list means all failed
            successful_containers += 1
            # Process results for this container
            for res in batch_results:
                c, enc, typ, is_stream, is_mux, _ = res # Ignore error_msg for storage
                
                typ_key = f"{typ}_encoders"
                if is_mux:
                    if typ_key not in raw_result[c]:
                        raw_result[c][typ_key] = []
                    raw_result[c][typ_key].append(enc)
                
                elif is_stream: # 仅能创建流
                    stream_key = "_stream"
                    if stream_key not in raw_result[c]:
                        raw_result[c][stream_key] = {}
                    if typ_key not in raw_result[c][stream_key]:
                        raw_result[c][stream_key][typ_key] = []
                    raw_result[c][stream_key][typ_key].append(enc)
            
            v_count = sum(1 for r in batch_results if r[4]) # Count mux success
            s_count = sum(1 for r in batch_results if r[3] and not r[4]) # Count stream-only success
            f_count = len(batch_results) - v_count - s_count # Count failures
            print_flush(f"OK -> V:{v_count:2d}, S:{s_count:2d}, F:{f_count:2d}, T:{duration:.2f}s")
        else:
            failed_containers += 1
            print_flush("FAILED")

    print_flush(f"  [L2] Scan completed. Successful: {successful_containers}, Failed: {failed_containers}, Total: {completed_containers}.")

    # --- 6. 整理结果 ---
    final_keys = set(raw_result.keys()) & valid_containers
    for c in list(raw_result.keys()):
        if c not in final_keys:
            del raw_result[c]

    for c in raw_result:
        for k in ["video_encoders", "audio_encoders", "subtitle_encoders"]:
            raw_result[c][k] = sorted(list(set(raw_result[c][k])))
            raw_result[c]["_stream"][k] = sorted(list(set(raw_result[c]["_stream"][k])))

    return raw_result

def _process_mapping_data(raw_payload: Dict[str, Any]) -> Dict[str, Any]:
    """[L1 Processor] 清洗数据"""
    print_flush(f"  [L1] Cleaning mapping data...")
    
    cleaned_data = {}
    
    for c_name, c_data in raw_payload.items():
        if c_name.startswith("_"): continue
        
        new_entry = {k: list(v) for k, v in c_data.items() if k != "_stream"}
        
        # 移除空列表
        for key in list(new_entry.keys()):
            if not new_entry[key]:
                del new_entry[key]
                
        if new_entry:
            cleaned_data[c_name] = new_entry
            
    print_flush(f"  [L1] Process finished.")
    return {"cleaned": cleaned_data, "raw": raw_payload}

# ============================================================================
# 3. 公共 API (新架构封装)
# ============================================================================

_MEMORY_CACHE: Optional[Dict[str, Any]] = None

def get_raw(force_update: bool = False) -> Dict[str, Any]:
    global _MEMORY_CACHE
    if _MEMORY_CACHE is not None and not force_update:
        return _MEMORY_CACHE

    print_flush("Step 1: Checking Environment Context...")
    full_env_pkg = oio_env_detector.EnvironmentDetector().get_brief()
    env_meta = full_env_pkg.get("_meta")
    env_brief = full_env_pkg.get("brief")
    env_hash = env_brief.get("env_hash") if env_brief else None

    cache_mgr = oio_hash_cacher.get_cache_manager(cache_dir=OUTPUT_DIR)

    config = oio_hash_cacher.PipelineConfig(
        core_ns='av_mapping_probe', core_id='raw_scan_v2', core_ver='scan_v2.0',
        final_ns='av_container_encoder_mapper', final_id='main_result', final_ver=f'res_{SCRIPT_VERSION}', # <--- Use incremented version
        core_producer=_produce_raw_mapping,
        post_processor=_process_mapping_data,
        script_name=SCRIPT_NAME,
        script_path=os.path.abspath(__file__), # This path is used for hashing
        script_version=SCRIPT_VERSION,
        modules_map={
            "av_codecs": av_codecs_detector,
            "av_container_detector": av_container_detector,
            "oio_hash_cacher": oio_hash_cacher,
            "oio_env_detector": oio_env_detector,
            "av_container_detector": av_container_detector
        },
        env_hash=env_hash,
        env_brief=env_brief,
        env_meta=env_meta,
        verbose=True
    )

    print_flush("Step 2: Running Pipeline (Cache Check / Regeneration)...")
    result = cache_mgr.get_or_run_pipeline(config)
    
    _MEMORY_CACHE = result
    return result

def get_cleaned() -> Dict[str, Dict]:
    return get_raw().get("cleaned", {})

def get_merged() -> Dict[str, Dict]:
    """简单合并，仅作为兼容接口"""
    return get_cleaned()

def save_json_with_meta(filename: str, data: Any, full_result: Dict):
    full_path = os.path.join(OUTPUT_DIR, filename)
    final_data = {"_meta_data": full_result.get("_meta_data")}
    if isinstance(data, dict): final_data.update(data)
    elif isinstance(data, list): final_data["payload"] = data
    else: final_data["payload"] = data
    with open(full_path, "w", encoding="utf-8") as f:
        json.dump(final_data, f, indent=2, ensure_ascii=False)

def print_detailed_summary(raw_data: Dict[str, Any], cleaned_data: Dict[str, Dict]):
    print_flush("=" * 60)
    print_flush("Report: Scan Summary")
    print_flush("-" * 60)
    
    # 重新定义统计逻辑
    mux_ok = 0
    stream_only_ok = 0

    for c_data in raw_data.values():
        if c_data.get("_stream"):
            for k in ["video_encoders", "audio_encoders", "subtitle_encoders"]:
                stream_only_ok += len(c_data["_stream"].get(k, []))
    
    for c_data in cleaned_data.values():
        for k in ["video_encoders", "audio_encoders", "subtitle_encoders"]:
            mux_ok += len(c_data.get(k, []))

    total_containers = len(cleaned_data)
    
    print_flush(f"  Containers: {total_containers}")
    print_flush(f"  Mux OK: {mux_ok}")
    print_flush(f"  Stream-only OK: {stream_only_ok}")
    print_flush(f"  Total Functional: {mux_ok + stream_only_ok}")
    
    print_flush("-" * 60)
    
    compat_list = []
    for c_name, c_data in cleaned_data.items():
        count = sum([len(c_data[k]) for k in c_data.keys() if not k.startswith('_')])
        compat_list.append((c_name, count))
    
    compat_list.sort(key=lambda x: x[1], reverse=True)
    
    print_flush(f"  TOP 5 Compatible Containers (by Mux OK):")
    for i, (c_name, count) in enumerate(compat_list[:5]):
        print_flush(f"     {i+1}. {c_name:20} : Supports {count} codecs")
        
    print_flush("=" * 60)

def main():
    print_flush("")
    print_flush("="*60)
    print_flush(f"Running {SCRIPT_NAME} {SCRIPT_VERSION}")
    print_flush("="*60)
    
    full_cache = get_raw()
    metadata = full_cache.get("_meta_data", {})
    raw_data = full_cache.get("raw", {})
    cleaned_data = full_cache.get("cleaned", {})
    
    # 1. 控制台统计简报
    print_detailed_summary(raw_data, cleaned_data)
    
    # 2. 导出文件
    print_flush("Exporting data files...")
    save_json_with_meta("container_encoder_mapping_raw.json", raw_data, full_cache) 
    save_json_with_meta("container_encoder_mapping_clean.json", cleaned_data, full_cache) 
    
    print_flush("\nDone!")

if __name__ == "__main__":
    main()