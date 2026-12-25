#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
环境探测器 v3.2.9 (完整记录版)
- [ADD] 输出结构增加 raw 字段，保留完整探测原始结果
- [ADD] 确保缓存文件包含 brief (业务简报) 和 raw (原始探测数据)
"""

import json
import os
import platform
import re
import subprocess
from typing import Any, Dict

import av
import oio_hash_cacher

__version__ = "v3.2.9"

class EnvironmentDetector:
    """环境探测器 (单例)"""
    _instance = None

    HW_BACKEND_DETAILS = {
        '_nvenc': {'vendor': 'NVIDIA', 'tech': 'NVENC', 'full_name': 'NVIDIA NVENC', 'encode': True, 'decode': False, 'description': 'Nvidia 独立的编码电路，高画质'},
        '_cuvid': {'vendor': 'NVIDIA', 'tech': 'CUVID', 'full_name': 'NVIDIA NVCUVID', 'encode': False, 'decode': True, 'description': 'Nvidia 老牌解码接口，现多被 nvdec 取代'},
        '_nvdec': {'vendor': 'NVIDIA', 'tech': 'NVDEC', 'full_name': 'NVIDIA NVDEC', 'encode': False, 'decode': True, 'description': 'Nvidia 基于 CUDA 的通用解码加速'},
        '_qsv': {'vendor': 'Intel', 'tech': 'QuickSync', 'full_name': 'Intel Quick Sync', 'encode': True, 'decode': True, 'description': 'Intel 核显/集显的"转核"神器，显存零拷贝'},
        '_vaapi': {'vendor': 'Intel/AMD', 'tech': 'VAAPI', 'full_name': 'Video Acceleration API', 'encode': True, 'decode': True, 'platforms': ['Linux'], 'description': 'Linux 系统的标准硬件加速接口'},
        '_amf': {'vendor': 'AMD', 'tech': 'AMF', 'full_name': 'AMD Advanced Media Framework', 'encode': True, 'decode': False, 'platforms': ['Windows', 'Linux'], 'description': 'AMD 的 SDK，对应显卡是 Radeon'},
        '_mf': {'vendor': 'Microsoft', 'tech': 'Media Foundation', 'full_name': 'Microsoft Media Foundation', 'encode': True, 'decode': True, 'platforms': ['Windows'], 'description': 'Windows 系统自带框架，自动调用底层显卡硬件'},
    }

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(EnvironmentDetector, cls).__new__(cls)
            cls._instance._initialize()
        return cls._instance

    def _initialize(self):
        self.cache_manager = oio_hash_cacher.get_cache_manager(
            cache_dir=os.path.join(os.path.dirname(__file__), "oio_cache")
        )
        self.hash_utility = oio_hash_cacher.HashUtility()
        self._probe_script_path = os.path.abspath(__file__)

    # ============================================================================
    # 1. 预探测
    # ============================================================================

    def _get_probe_hash(self) -> str:
        """快速计算环境指纹，打破流水线递归"""
        try:
            proc = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True, timeout=5, 
                                 env={k:v for k,v in os.environ.items() if k in ['PATH', 'SYSTEMROOT']})
            if proc.returncode == 0:
                match = re.search(r'ffmpeg version ([^ ]+)', proc.stdout)
                ff_ver = match.group(1) if match else "unknown"
            else:
                ff_ver = "error"
        except:
            ff_ver = "missing"

        probe_str = f"{platform.system()}_{ff_ver}_PyAV_{av.__version__}"
        return self.hash_utility.build_safe_hash(probe_str)

    # ============================================================================
    # 2. 核心生产者
    # ============================================================================

    def _produce_env_raw(self) -> Dict[str, Any]:
        """[L2 Producer] 获取原始环境数据"""
        return {
            "dependencies": {"pyav": self._get_pyav_version(), "ffmpeg": self._get_ffmpeg_full_info()},
            "hardware": {"cpu_arch": self._get_cpu_architecture(), "gpu_backends": self._get_gpu_backends()},
            "system": {"os": self._get_os_info()},
            "av_state": {"codec_count": len(getattr(av, 'codecs_available', [])), "library_versions": self._get_av_library_versions()}
        }

    # ============================================================================
    # 3. 后处理
    # ============================================================================

    def _process_env_data(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """[L1 Processor] 处理原始数据，生成 Brief 和 Raw"""
        
        # 1. 计算 Runtime Hash
        clean_context = {
            "hardware": raw_data["hardware"],
            "dependencies": {
                "pyav_config": raw_data["dependencies"]["pyav"],
                "ffmpeg_config": raw_data["dependencies"]["ffmpeg"].get("configuration", ""),
                "ffmpeg_version": raw_data["dependencies"]["ffmpeg"].get("version", "")
            }
        }
        context_bytes = json.dumps(clean_context, sort_keys=True, ensure_ascii=False).encode('utf-8')
        runtime_hash = self.hash_utility.build_safe_hash(context_bytes)

        # 2. 计算 Script Hash
        script_hash = self.hash_utility.build_file_hash(self._probe_script_path, bits=64)

        # 3. 生成最终 OIO 环境哈希 (Runtime + Script)
        final_hash_input = f"{runtime_hash}_{script_hash}".encode('utf-8')
        oio_env_hash = self.hash_utility.build_safe_hash(final_hash_input)

        # 4. 构建 Brief (业务数据)
        gpu_raw = raw_data["hardware"]["gpu_backends"]
        gpu_info: Dict[str, Dict[str, Any]] = {}
        
        if isinstance(gpu_raw, dict) and gpu_raw.get("supported_suffixes"):
            for suffix in gpu_raw["supported_suffixes"]:
                if suffix in self.HW_BACKEND_DETAILS:
                    details = self.HW_BACKEND_DETAILS[suffix]
                    suffix_lower = suffix.lower()
                    is_encoder = 'enc' in suffix_lower
                    is_decoder = 'dec' in suffix_lower or 'cuvid' in suffix_lower
                    
                    if suffix in ['_qsv', '_vaapi', '_mf']:
                        is_encoder = True
                        is_decoder = True
                        
                    gpu_data = {
                        "full_name": details["full_name"],
                        "encode": is_encoder,
                        "decode": is_decoder,
                        "description": details["description"]
                    }
                    gpu_data = {k: v for k, v in gpu_data.items() if v is not False}
                    gpu_info[suffix] = gpu_data

        sw_deps = raw_data["dependencies"]
        pyav_raw = sw_deps.get("pyav", {})
        pyav_data = {"version": pyav_raw} if isinstance(pyav_raw, str) else pyav_raw if isinstance(pyav_raw, dict) else {}
        
        ff_raw = sw_deps.get("ffmpeg", {})
        if isinstance(ff_raw, dict):
            ff_data = {"version": ff_raw.get("version"), "compiler": ff_raw.get("compiler")}
        elif isinstance(ff_raw, str):
            ff_data = {"version": ff_raw}
        else:
            ff_data = {}

        brief_data = {
            "system": {
                "os": f"{raw_data['system']['os']['system']} {raw_data['system']['os']['release']}",
                "arch": raw_data["hardware"]["cpu_arch"]
            },
            "hardware_acceleration": gpu_info,
            "ffmpeg_system": ff_data,
            "pyav": pyav_data,
            "env_hash": oio_env_hash
        }
        
        # [NEW] 返回结构包含 raw，确保完整探测结果被持久化
        return {
            "brief": brief_data,
            "raw": raw_data
        }

    # ============================================================================
    # 4. 公共 API
    # ============================================================================

    def get_brief(self) -> dict:
        """
        [API] 获取环境完整数据包
        Returns: Dict { "_meta": {...}, "brief": {...}, "raw": {...} }
        """
        # 预计算哈希
        env_hash = self._get_probe_hash()
        
        config = oio_hash_cacher.PipelineConfig(
            core_ns='oio_env_core', core_id='raw_probe', core_ver='scan_v1.0',
            final_ns='oio_env_brief', final_id='final_brief', final_ver='sum_v3.2.9',
            core_producer=self._produce_env_raw,
            post_processor=self._process_env_data,
            script_name="oio_env_detector",
            script_path=self._probe_script_path,
            script_version=__version__,
            modules_map={"oio_hash_cacher": oio_hash_cacher},
            env_hash=env_hash,
            env_brief=None,
            env_meta=None,
            core_deps_modifier=lambda deps: {k:v for k,v in deps.items() if k != 'script_hash'},
            verbose=False
        )
        
        full_result = self.cache_manager.get_or_run_pipeline(config)
        
        # 提取数据
        # 注意：full_result 现在可能包含 "brief" 和 "raw" (作为业务数据的直接键)
        # 也可能只包含 "system" 等键 (如果被老缓存污染，但我们升级了版本号应该避免)
        
        # 为了安全起见，如果检测到 "brief" 键，说明是新格式
        if "brief" in full_result:
            pipeline_brief = full_result["brief"]
            pipeline_raw = full_result.get("raw", {})
        else:
            # 兼容性处理（理论上不应发生，因为版本号变了）
            pipeline_brief = {k: v for k, v in full_result.items() if k != "_metadata"}
            pipeline_raw = {}

        # 防御性清洗
        if "_meta_data" in pipeline_brief: del pipeline_brief["_meta_data"]
        if "_meta" in pipeline_brief: del pipeline_brief["_meta"]
        
        final_env_hash = pipeline_brief.get("env_hash")
        
        detector_meta = {
            "name": "oio_env_detector",
            "version": __version__,
            "hash": final_env_hash
        }
        
        # [NEW] 返回完整包，包含 raw
        return {
            "_meta": detector_meta,
            "brief": pipeline_brief,
            "raw": pipeline_raw
        }

    # -------------------------------------------------------------------------
    # 辅助探测逻辑
    # -------------------------------------------------------------------------
    def _get_gpu_backends(self) -> Dict[str, Any]:
        try:
            available_codecs = getattr(av, 'codecs_available', set())
            supported_suffixes = []
            for suffix in self.HW_BACKEND_DETAILS.keys():
                if any(codec_name.endswith(suffix) for codec_name in available_codecs):
                    supported_suffixes.append(suffix)
            return {"supported_suffixes": sorted(supported_suffixes)}
        except Exception as e:
            return {"error": str(e)}

    def _get_ffmpeg_full_info(self) -> Dict[str, Any]:
        try:
            env = {k: v for k, v in os.environ.items() if k in ["PATH", "SYSTEMROOT"]}
            proc = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True, timeout=10, env=env)
            if proc.returncode != 0:
                return {"error": "ffmpeg command failed", "stderr": proc.stderr}

            lines = [line.strip() for line in proc.stdout.split('\n') if line.strip()]
            if not lines: return {"raw": "empty output"}

            info = {"version": "unknown", "compiler": "", "configuration": "", "libraries": {}}
            version_match = re.search(r'ffmpeg version ([^ ]+)', lines[0])
            if version_match: info["version"] = version_match.group(1)

            for line in lines[1:]:
                if line.startswith('built with'):
                    info["compiler"] = line.split('built with', 1)[1].strip()
                elif line.startswith('configuration:'):
                    config_str = line.split('configuration:', 1)[1].strip()
                    keywords = ['--enable-', '--disable-', '--arch=', '--target-os=']
                    key_configs = [c for c in config_str.split() if any(k in c for k in keywords)]
                    info["configuration"] = " ".join(key_configs)
                elif line.startswith('lib'):
                    parts = line.split()
                    if len(parts) >= 3:
                        lib_name = parts[0]
                        version_part = " ".join(parts[1:3]) 
                        info["libraries"][lib_name] = version_part

            return info
        except FileNotFoundError:
            return {"error": "ffmpeg executable not found in PATH"}
        except Exception as e:
            return {"error": str(e)}

    def _get_pyav_version(self) -> str:
        return av.__version__

    def _get_cpu_architecture(self) -> str:
        return platform.machine().lower()

    def _get_os_info(self) -> Dict[str, str]:
        return {"system": platform.system(), "release": platform.release(), "version": platform.version(), "machine": platform.machine()}

    def _get_av_library_versions(self) -> Dict[str, str]:
        try:
            if hasattr(av, 'library_versions'):
                return {k.decode(): v.decode() for k, v in av.library_versions.items()}
        except Exception: pass
        return {}

def print_environment_brief():
    print("=" * 60)
    print("OIO 环境简报")
    print("=" * 60)
    
    env = EnvironmentDetector()
    full_pkg = env.get_brief()
    brief = full_pkg.get("brief", {})
    meta = full_pkg.get("_meta", {})
    raw = full_pkg.get("raw", {})
    
    print(f"🌐 环境模块指纹: {meta.get('hash')}")
    print(f"📝 探测器版本:   {meta.get('version')}")
    print("-" * 60)
    
    sys_info = brief.get("system", {})
    print(f"💻 系统:   {sys_info.get('os', 'Unknown')}")
    print(f"🖥️  架构:   {sys_info.get('arch', 'Unknown')}")
    
    hw_info = brief.get("hardware_acceleration", {})
    print(f"\n⚡ 硬件加速能力:")
    if not hw_info: print("  (未检测到特定硬件后端)")
    else:
        for suffix, info in hw_info.items():
            caps = []
            if info.get('encode'): caps.append("编码")
            if info.get('decode'): caps.append("解码")
            caps_str = " / ".join(caps)
            print(f"  [{suffix.lstrip('_')}] {info.get('full_name')} ({caps_str})")
            print(f"      {info.get('description', '')}")
            
    print(f"\n🔧 软件栈:")
    ffmpeg = brief.get("ffmpeg_system", {})
    if ffmpeg: print(f"  - FFmpeg: {ffmpeg.get('version', 'Unknown')}")
    pyav = brief.get("pyav", {})
    if pyav: print(f"  - PyAV:   {pyav.get('version', 'Unknown')}")
    
    print(f"\n📄 原始数据键: {list(raw.keys())}")
        
    print("=" * 60)

if __name__ == "__main__":
    print_environment_brief()
