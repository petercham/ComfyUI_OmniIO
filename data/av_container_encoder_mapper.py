#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 容器-编码器映射探测器 v105.26 (Phase 1: Granular Stats & Debug)
- [NEW] Raw JSON 保留所有测试结果（包括失败、仅 stream、仅 mux）
- [NEW] Cleaned JSON 仅保留 demux 成功的情况
"""

import json
import sys
import os
import time
import hashlib
from typing import Any, Dict, Optional, List

import av

# --- OIO 基础模块导入 ---
try:
    import oio_hash_cacher
    import oio_env_detector
except ImportError as e:
    print(f">>> ERROR: Cannot import OIO modules: {e}")
    sys.exit(1)

# --- 业务依赖导入 ---
import av_codecs_detector
import av_container_detector
import av_compatibility_tester

SCRIPT_NAME = "av_container_encoder_mapper"
SCRIPT_VERSION = "v105.26"
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(OUTPUT_DIR, "oio_cache")

if not os.path.exists(CACHE_DIR):
    try:
        os.makedirs(CACHE_DIR)
    except: pass

PROTOCOL_CONTAINERS = {}

def print_flush(msg, **kwargs):
    try:
        print(msg, **kwargs)
    except UnicodeEncodeError:
        safe_msg = msg.encode('ascii', 'ignore').decode('ascii')
        print(safe_msg, **kwargs)
    if hasattr(sys.stdout, 'flush'):
        sys.stdout.flush()

def _get_file_hash(file_path: str) -> str:
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()

def _produce_raw_mapping(current_env_hash: str, current_script_hash: str) -> Dict[str, Any]:
    print_flush(f"  [P1] Starting Basic Compatibility Scan...")

    # --- 0. 断点续传 ---
    json_output_path = os.path.join(OUTPUT_DIR, "av_container_encoder_map_raw.json")
    raw_result = {}
    resume_mode = False

    if os.path.exists(json_output_path):
        print_flush(f"  [P1] Checking existing JSON...")
        try:
            with open(json_output_path, 'r', encoding='utf-8') as f:
                full_json = json.load(f)
            meta = full_json.get("_meta_data", {})
            script_meta = meta.get("script", {})
            env_meta = meta.get("brief", {})

            if (script_meta.get("version") == SCRIPT_VERSION and
                script_meta.get("hash") == current_script_hash and
                env_meta.get("env_hash") == current_env_hash):
                raw_result = {k:v for k,v in full_json.items() if k != "_meta_data"}
                resume_mode = True
            else:
                print_flush(f"  [P1] Version mismatch. Starting fresh.")
                raw_result = {}
        except Exception as e:
            print_flush(f"  [P1] Failed to parse JSON: {e}, starting fresh.")
            raw_result = {}

    # ---1. 获取数据 ---
    try:
        containers_meta = av_container_detector.get_cleaned("is_output")
        encoders_dict = av_codecs_detector.get_encoders()
    except Exception as e:
        print_flush(f"  [P1] Error loading dependencies: {e}")
        return {}

    # --- 2. 准备容器列表 ---
    current_available_containers = []
    for name, c_info in containers_meta.items():
        if name in PROTOCOL_CONTAINERS: continue
        descriptor = c_info.get("descriptor", "").lower()
        if "device" in descriptor or "grab" in descriptor: continue
        current_available_containers.append(name)

    if resume_mode:
        old_containers = list(raw_result.keys())
        new_containers = [c for c in current_available_containers if c not in raw_result]
        valid_old_containers = [c for c in old_containers if c in current_available_containers]
        containers_list = valid_old_containers + new_containers
    else:
        containers_list = current_available_containers
        for container in containers_list:
            # 初始化新数据结构：字典形式，用于存储详细信息
            raw_result[container] = {
                "video_encoders": {},
                "audio_encoders": {},
                "subtitle_encoders": {}
            }

    total_encoders_global = len([k for k, v in encoders_dict.items() if isinstance(v, dict) and v.get("is_encoder")])
    total_containers = len(containers_list)
    print_flush(f"  [P1] Stats: {total_containers} Containers, {total_encoders_global} Unique Encoders")

    # --- 3. 执行 Step 1/2 ---
    import subprocess
    KNOWN_HW_SUFFIXES = {'_nvenc', '_mf', '_amf', '_qsv', '_vaapi', '_d3d12va', '_videotoolbox'}
    try:
        env_pkg = oio_env_detector.EnvironmentDetector().get_brief()
        hw_suffixes = set(env_pkg.get("brief", {}).get("hardware_acceleration", {}).keys())
    except: hw_suffixes = set()
    target_hw_suffixes = hw_suffixes.union(KNOWN_HW_SUFFIXES)

    hw_suffixes_json_str = json.dumps(list(target_hw_suffixes))
    patch_config_json_str = json.dumps(None)
    tester_script_path = os.path.join(OUTPUT_DIR, "av_compatibility_tester.py")

    completed = 0
    successful = 0

    for i, container_name in enumerate(containers_list):
        c_data = raw_result.get(container_name, {})
        
        # 检查是否已有完整数据 (通过检查 video_encoders 是否为非空字典)
        has_complete_data = False
        if isinstance(c_data.get("video_encoders"), dict):
            total_enc = (len(c_data.get("video_encoders", {})) + 
                        len(c_data.get("audio_encoders", {})) + 
                        len(c_data.get("subtitle_encoders", {})))
            if total_enc > 0:
                has_complete_data = True

        if has_complete_data:
            print_flush(f"  [P1] [{i+1}/{total_containers}] {container_name}: Skip ({total_enc} encoders)")
            completed += 1
            continue

        print_flush(f"  [P1] [{i+1}/{total_containers}] {container_name} ... ", end="")

        cmd = [
            sys.executable, tester_script_path,
            "--container-all-encoders",
            container_name, hw_suffixes_json_str, patch_config_json_str
        ]

        t_start = time.time()
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120.0)
            duration = time.time() - t_start

            if result.returncode == 0 and result.stdout:
                lines = [line.strip() for line in result.stdout.split('\n') if line.strip()]
                if lines:
                    try:
                        parsed = json.loads(lines[-1])
                        batch_results = parsed.get("results", [])

                        # 统计
                        m_count = 0
                        d_count = 0
                        s_count = 0
                        f_count = 0
                        demux_fails = []
                        stream_fails = []

                        # Unpack 9 items: c, enc, typ, is_s, is_w, is_d, err, sig, actual_fmt
                        for r in batch_results:
                            c, enc, typ, is_s, is_w, is_d, err, sig, act_fmt = r

                            # 统计
                            if is_w:
                                m_count += 1
                                if not is_d and typ in ["video", "audio"]:
                                    demux_fails.append(f"{c}:{enc}:{typ} (Fmt:{act_fmt}) -> {err}")
                            if is_d:
                                d_count += 1
                            elif is_s:
                                s_count += 1
                            else:
                                f_count += 1
                                if typ in ["video", "audio"]:
                                    stream_fails.append(f"{c}:{enc}:{typ} -> {err}")

                            # [MODIFIED] 存储所有编码器的完整测试结果到 raw
                            if typ in ["video", "audio", "subtitle"]:
                                enc_key = f"{typ}_encoders"
                                if enc_key not in raw_result[c]:
                                    raw_result[c][enc_key] = {}
                                
                                # 保存详细状态，不进行过滤
                                raw_result[c][enc_key][enc] = {
                                    "mux_ok": bool(is_w),
                                    "demux_ok": bool(is_d),
                                    "stream_ok": bool(is_s),
                                    "error": err if err else "",
                                    "signal_format": sig,
                                    "actual_format": act_fmt
                                }

                        # 打印统计
                        print_flush(f"OK M:{m_count} D:{d_count} S:{s_count} F:{f_count} T:{duration:.1f}s")
                        if demux_fails:
                            # 打印前 3 条
                            for fail in demux_fails[:3]:
                                print_flush(f"       [D] FAIL: {fail}")
                            if len(demux_fails) > 3:
                                print_flush(f"       [D] ... and {len(demux_fails)-3} more")
                        if stream_fails:
                            for fail in stream_fails[:2]:
                                print_flush(f"       [S] FAIL: {fail}")

                        successful += 1
                    except Exception as e:
                        print_flush(f"FAIL (JSON Parse: {e})")
                else: print_flush(f"FAIL (No Output)")
            else:
                duration = time.time() - t_start
                stderr_info = result.stderr[-100:] if result.stderr else ""
                print_flush(f"FAIL (Code {result.returncode} T:{duration:.1f}s) {stderr_info}")
        except subprocess.TimeoutExpired:
            print_flush(f"FAIL (Timeout)")
        except Exception as e:
            print_flush(f"FAIL ({e})")

        completed += 1

    print_flush(f"  [P1] Done. Success: {successful}/{total_containers}.")
    return raw_result

def _process_mapping_data(raw_payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    [MODIFIED]
    - raw: 保留所有测试结果（包括失败、仅 stream、仅 mux）
    - cleaned: 仅保留 demux 成功的情况
    """
    print_flush(f"  [Cleaner] Processing data...")
    
    cleaned_data = {}
    
    for c_name, c_data in raw_payload.items():
        if c_name.startswith("_"): continue
        
        cleaned_entry = {}
        
        # 处理每种类型的编码器
        for enc_type in ["video", "audio", "subtitle"]:
            enc_key = f"{enc_type}_encoders"
            enc_dict = c_data.get(enc_key, {})
            
            if not enc_dict:
                continue
            
            # [NEW] cleaned: 仅保留 demux_ok 为 True 的编码器
            cleaned_list = []
            for enc_name, enc_info in enc_dict.items():
                # enc_info 可能是 dict（新格式）或 bool/string（旧格式兼容）
                if isinstance(enc_info, dict):
                    demux_ok = enc_info.get("demux_ok", False)
                elif isinstance(enc_info, bool):
                    # 旧格式：直接表示是否成功
                    demux_ok = enc_info
                else:
                    demux_ok = False
                
                if demux_ok:
                    cleaned_list.append(enc_name)
            
            if cleaned_list:
                cleaned_entry[enc_key] = sorted(list(set(cleaned_list)))
        
        if cleaned_entry:
            cleaned_data[c_name] = cleaned_entry
    
    return {
        "cleaned": cleaned_data,  # 仅保留 demux 成功的
        "raw": raw_payload        # 保留所有测试结果
    }

# ============================================================================
# 3. 公共 API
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

    script_path = os.path.abspath(__file__)
    script_hash = _get_file_hash(script_path)

    cache_mgr = oio_hash_cacher.get_cache_manager(cache_dir=CACHE_DIR)

    config = oio_hash_cacher.PipelineConfig(
        core_ns='av_mapping_probe', core_id='raw_scan_v105_26_p1', core_ver='scan_v105.26',
        final_ns='av_container_encoder_mapper', final_id='main_result', final_ver=f'res_{SCRIPT_VERSION}',
        core_producer=lambda: _produce_raw_mapping(env_hash, script_hash),
        post_processor=_process_mapping_data,
        script_name=SCRIPT_NAME,
        script_path=script_path,
        script_version=SCRIPT_VERSION,
        modules_map={
            "av_codecs": av_codecs_detector,
            "av_container_detector": av_container_detector,
            "av_compatibility_tester": av_compatibility_tester,
            "oio_hash_cacher": oio_hash_cacher,
            "oio_env_detector": oio_env_detector,
        },
        env_hash=env_hash,
        env_brief=env_brief,
        env_meta=env_meta,
        verbose=True
    )

    print_flush("Step 2: Running Pipeline (Phase 1)...")
    result = cache_mgr.get_or_run_pipeline(config)
    _MEMORY_CACHE = result
    return result

def save_json_with_meta(filename: str, data: Any, full_result: Dict):
    full_path = os.path.join(OUTPUT_DIR, filename)
    final_data = {"_meta_data": full_result.get("_meta_data")}
    if isinstance(data, dict): final_data.update(data)
    elif isinstance(data, list): final_data["payload"] = data
    else: final_data["payload"] = data
    with open(full_path, "w", encoding="utf-8") as f:
        json.dump(final_data, f, indent=2, ensure_ascii=False)

def main():
    print_flush("")
    print_flush("="*60)
    print_flush(f"Running {SCRIPT_NAME} {SCRIPT_VERSION} (Phase 1)")
    print_flush("="*60)

    full_cache = get_raw()
    raw_data = full_cache.get("raw", {})
    cleaned_data = full_cache.get("cleaned", {})

    # [MODIFIED] 输出文件名
    save_json_with_meta("av_container_encoder_map_raw.json", raw_data, full_cache)
    save_json_with_meta("av_container_encoder_map_cleaned.json", cleaned_data, full_cache)

    print_flush("\nPhase 1 Done!")
    print_flush("Run 'av_format_probe.py' to perform deep format testing.")

if __name__ == "__main__":
    main()
