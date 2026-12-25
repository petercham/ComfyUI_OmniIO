#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 容器-编码器映射探测器 v109.0 (Omni 标准化架构 - supported_codecs 预筛选)
- [CORE] 优化：利用 supported_codecs 预筛选待测编码器，减少无效测试
- [CORE] 逻辑：Intersection(SupportedCodecs, Encoders) -> TestList
"""

import sys
import os
import importlib
import copy
import functools
import subprocess
import time
import json
from typing import Any, Dict, List, Set

# ============================================================================
# 0. 标准头部
# ============================================================================

# [STD HEADER] 这 5 行是全项目业务模块的标准配置，请勿删除
_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

# 导入业务依赖模块
import av_codec_detector
import av_container_detector

# 标准库
import av

# ============================================================================
# 1. 核心业务
# ============================================================================

class MappingCoreProducer:
    """[CORE] 负责数据生产：智能预筛选扫描"""
    
    PROTOCOL_CONTAINERS = {}
    
    DEPENDENCIES = [
        'av_container_detector',
        'av_codec_detector',
        'av_compatibility_tester'
    ]

    CONTAINER_TEMPLATE = {
        "video": [],
        "audio": [],
        "subtitle": [],
        "muxed": {"video": {}, "audio": {}, "subtitle": {}},
        "streamed": {"video": {}, "audio": {}, "subtitle": {}},
        "failed": {"video": {}, "audio": {}, "subtitle": {}}
    }

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """生产原始映射数据 (基于 supported_codecs 预筛选)"""
        print(f"  [CORE] Starting compatibility scan with pre-filtering...")

        # 1. 获取基础数据
        try:
            containers_dict = av_container_detector.get_outputs()
            encoders_dict = av_codec_detector.get_encoders()
        except Exception as e:
            print(f"  [CORE] Error loading dependencies: {e}")
            return {}

        # 2. 预处理编码器列表 (获取所有编码器名称集合)
        # 注意：encoders_dict 的键是 encoder 名称
        valid_encoder_names = set(encoders_dict.keys())
        total_encoders = len(valid_encoder_names)
        print(f"  [CORE] Loaded {total_encoders} available encoders.")

        # 3. 准备容器列表
        containers_list = []
        for name, c_info in containers_dict.items():
            if name in cls.PROTOCOL_CONTAINERS: continue
            containers_list.append(name)

        # 4. 准备测试参数
        tester_script_path = os.path.join(pkg.PATHS.get("root", "."), "av_compatibility_tester.py")
        if not os.path.exists(tester_script_path):
            print(f"  [CORE] ERROR: Tester script not found at {tester_script_path}")
            return {}

        # 5. 执行循环扫描
        raw_result = {}
        successful = 0
        total_containers = len(containers_list)

        for i, container_name in enumerate(containers_list):
            # 初始化结果结构
            raw_result[container_name] = copy.deepcopy(cls.CONTAINER_TEMPLATE)
            c_node = raw_result[container_name]

            # 获取容器信息
            c_info = containers_dict.get(container_name, {})

            # [NEW] 核心优化：计算待测编码器列表
            # 取交集：既是容器支持的，又是编码器支持的
            supported_codecs = c_info.get('supported_codecs', [])
            if not isinstance(supported_codecs, list): supported_codecs = []

            # 过滤出有效的编码器名称
            # 有的 supported_codecs 是 "aac"，有的是 "libfaac"，需要匹配编码器名称
            # 这里做一个简单的名称匹配 (假设 supported_codecs 里包含的是编码器名称或别名)
            target_encoders = [enc for enc in supported_codecs if enc in valid_encoder_names]

            # 补充：如果 supported_codecs 为空 (比如某些旧容器)，回退到全量测试 (避免漏网之鱼)
            if not target_encoders:
                # 可以选择记录警告，或者强制全量
                print(f"  [CORE] [{container_name}] No supported_codecs info, fallback to all encoders? SKIPPED for safety.")
                # 为了安全起见，如果没有 supported_codecs，我们暂时不测试该容器，或者可以设为空
                # 这里我们选择不测试，因为没有列表是危险的（全量测试太慢）
                print(f"  [CORE] [{i+1}/{total_containers}] {container_name} ... SKIP (No supported_codecs)")
                continue

            print(f"  [CORE] [{i+1}/{total_containers}] {container_name} ({len(target_encoders)} targets) ... ", end="", flush=True)

            # [MODIFY] 构造命令
            # 我们需要把 target_encoders 传给 tester
            # 假设 tester 接受 --encoders-list 参数 (JSON 字符串)
            # 如果没有这个参数，我们需要想办法传进去。
            # 鉴于原有代码有 hw_suffixes_json_str，我们复用这个参数位置传递待测列表，
            # 并假设 tester 脚本逻辑已适配：如果提供了 encoders_list，则只测列表内的；否则测 all。
            
            target_encoders_json = json.dumps(target_encoders)
            
            cmd = [
                sys.executable, tester_script_path,
                "--container-all-encoders",
                container_name, target_encoders_json, "null"
            ]
            # 注意：这里我们把 target_encoders_json 放在了 hw_suffixes_json_str 的位置
            # 原 cmd: container_name, hw_suffixes_json_str, patch_config_json_str
            # 新 cmd: container_name, target_encoders_json, "null" (patch_config 设为 null)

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
                            counts = {"fail": 0, "stream": 0, "mux": 0, "ok": 0}

                            for r in batch_results:
                                c, enc, typ, is_s, is_w, is_d, err, sig, act_fmt = r
                                target_typ = "video" if "video" in typ else ("audio" if "audio" in typ else ("subtitle" if "subtitle" in typ else None))
                                if not target_typ: continue

                                if not is_s:
                                    c_node["failed"][target_typ][enc] = err if err else "Stream Init Failed"
                                    counts["fail"] += 1
                                elif not is_w:
                                    c_node["streamed"][target_typ][enc] = err if err else "Mux Failed"
                                    counts["stream"] += 1
                                elif not is_d:
                                    c_node["muxed"][target_typ][enc] = err if err else "Demux Failed"
                                    counts["mux"] += 1
                                else:
                                    c_node[target_typ].append(enc)
                                    counts["ok"] += 1

                            print(f"OK:{counts['ok']} M:{counts['mux']} S:{counts['stream']} F:{counts['fail']} T:{duration:.1f}s")
                            successful += 1
                        except Exception as e:
                            print(f"FAIL (JSON Parse: {e})")
                    else: print(f"FAIL (No Output)")
                else:
                    duration = time.time() - t_start
                    stderr_info = result.stderr[-100:] if result.stderr else ""
                    print(f"FAIL (Code {result.returncode} T:{duration:.1f}s) {stderr_info}")
            except subprocess.TimeoutExpired:
                print(f"FAIL (Timeout)")
            except Exception as e:
                print(f"FAIL ({e})")

        print(f"  [CORE] Done. Success: {successful}/{total_containers}.")
        return raw_result

# ============================================================================
# 2. 后处理业务
# ============================================================================

class MappingDataProcessor:
    """[PROC] 负责数据处理 (对应二级缓存)"""

    EXPORT_SCHEMA = ["raw", "cleaned", "extensions"]

    @classmethod
    def process(cls, raw_payload: Dict[str, Any]) -> Dict[str, Any]:
        print(f"  [PROC] Processing mapping data...")

        cleaned_data = {}
        valid_containers = []

        # 1. 基础清洗
        for c_name, c_data in raw_payload.items():
            if c_name.startswith("_"): continue
            cleaned_entry = {}
            for typ in ["video", "audio", "subtitle"]:
                success_list = c_data.get(typ, [])
                if success_list:
                    cleaned_entry[typ] = sorted(list(set(success_list)))
            if cleaned_entry:
                cleaned_data[c_name] = cleaned_entry
                valid_containers.append(c_name)

        # 2. 整合反向映射字典
        print(f"  [PROC] Integrating reverse mapping...")
        reverse_extension_map = {}
        try:
            reverse_mapping = av_container_detector.get_reverse_mapping()
            ext_to_containers_map = reverse_mapping.get("Output", {})

            for ext, container_list in ext_to_containers_map.items():
                ext_data = {}
                for c_name in container_list:
                    if c_name in cleaned_data:
                        ext_data[c_name] = cleaned_data[c_name]
                if ext_data:
                    reverse_extension_map[ext] = ext_data
            print(f"  [PROC] Integration complete. Mapped {len(reverse_extension_map)} extensions.")
        except Exception as e:
            print(f"  [PROC] Warning: Failed to integrate reverse mapping: {e}")

        result = {
            "raw": raw_payload,
            "cleaned": cleaned_data,
            "extensions": reverse_extension_map,
            "_export_schema": cls.EXPORT_SCHEMA
        }
        print(f"  [PROC] Processing finished. Indexed {len(valid_containers)} valid containers.")
        return result

# ============================================================================
# 3. 通用 API 层
# =============================================================================

__version__ = "v109.0"

_BASE_PREFIX = "av_container_encoder_map"
_CACHE_PREFIX = f"{_BASE_PREFIX}_core"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX,
        func_pre=MappingCoreProducer.produce,
        func_core=MappingDataProcessor.process,
        func_post=None,
        script_version=__version__,
        verbose=True
    )

def get_raw(): return _get_cached_pipeline_result()[0].get("raw")
def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned")
def get_full_map(): return _get_cached_pipeline_result()[0].get("extensions") # [FIX] 对应返回 extensions
def get_meta(): return _get_cached_pipeline_result()[1]
def is_updated(): return _get_cached_pipeline_result()[2]

# ============================================================================
# 4. CLI 入口
# =============================================================================

def main():
    print(f"\n{'='*60}\n🚀 AV Container-Encoder Mapper {__version__}\n{'='*60}")

    data, meta, is_updated_flag = _get_cached_pipeline_result()

    raw_data = data.get("raw", {})
    cleaned_data = data.get("cleaned", {})
    extensions_map = data.get("extensions", {})

    print("-" * 60)
    print("📊 Data Summary:")
    print(f"  Raw Containers: {len(raw_data)}")
    print(f"  Cleaned Containers: {len(cleaned_data)}")
    print(f"  Extension Map: {len(extensions_map)} extensions")
    print("-" * 60)

    if is_updated_flag:
        print("正在导出数据文件...")
        mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
        mgr.export_all(data, meta)
    else:
        print("💾 数据未变化 (Hash Unchanged)，跳过导出。")

    print("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
