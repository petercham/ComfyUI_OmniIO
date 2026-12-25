#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
环境探测器 v3.6.2 (基于完整数据指纹的缓存)
- [FIX] 修改 Hash 生成逻辑：基于完整的 raw_data (排除 OS Version) 进行计算
- [FIX] 确保硬件后端变化 或 FFmpeg 编译配置变化 时能触发缓存更新
"""

import json
import os
import platform
import re
import subprocess
import copy
from typing import Any, Dict
import av

from omni.common_utils import Hasher

__version__ = "v3.6.2"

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
        self.cache_dir = os.path.join(os.path.dirname(__file__), "oio_cache")
        os.makedirs(self.cache_dir, exist_ok=True)
        self._probe_script_path = os.path.abspath(__file__)

    # -------------------------------------------------------------------------
    # 探测逻辑
    # -------------------------------------------------------------------------

    def _produce_raw_data(self) -> Dict[str, Any]:
        """获取原始环境数据"""
        return {
            "dependencies": {"pyav": self._get_pyav_version(), "ffmpeg": self._get_ffmpeg_full_info()},
            "hardware": {"cpu_arch": self._get_cpu_architecture(), "gpu_backends": self._get_gpu_backends()},
            "system": {"os": self._get_os_info()},
            "av_state": {"codec_count": len(getattr(av, 'codecs_available', [])), "library_versions": self._get_av_library_versions()}
        }

    def _get_brief_data(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """从原始数据生成简报"""
        gpu_raw = raw_data["hardware"]["gpu_backends"]
        gpu_info: Dict[str, Dict[str, Any]] = {}
        
        if isinstance(gpu_raw, dict) and gpu_raw.get("supported_suffixes"):
            for suffix in gpu_raw["supported_suffixes"]:
                if suffix in self.HW_BACKEND_DETAILS:
                    details = self.HW_BACKEND_DETAILS[suffix]
                    suffix_lower = suffix.lower()
                    is_encoder = 'enc' in suffix_lower
                    is_decoder = 'dec' in suffix_lower or 'cuvid' in suffix_lower
                    if suffix in ['_qsv', '_vaapi', '_mf']: is_encoder = is_decoder = True
                        
                    gpu_data = {
                        "full_name": details["full_name"],
                        "encode": is_encoder,
                        "decode": is_decoder,
                        "description": details["description"]
                    }
                    gpu_info[suffix] = {k: v for k, v in gpu_data.items() if v is not False}

        sw_deps = raw_data["dependencies"]
        pyav_data = {"version": sw_deps["pyav"]} if isinstance(sw_deps["pyav"], str) else sw_deps["pyav"]
        ff_raw = sw_deps.get("ffmpeg", {})
        if isinstance(ff_raw, dict):
            ff_data = {"version": ff_raw.get("version"), "compiler": ff_raw.get("compiler")}
        elif isinstance(ff_raw, str):
            ff_data = {"version": ff_raw}
        else:
            ff_data = {}

        return {
            "system": {
                "os": f"{raw_data['system']['os']['system']} {raw_data['system']['os']['release']}",
                "arch": raw_data["hardware"]["cpu_arch"]
            },
            "ffmpeg": ff_data,
            "pyav": pyav_data,
            "hardware_acceleration": gpu_info
        }

    # -------------------------------------------------------------------------
    # 通用接口
    # -------------------------------------------------------------------------

    def get_env_package(self) -> Dict:
        """
        [API] 获取环境数据包，供 CacheManager 调用
        Returns: {
            "name": "oio_env_detector",
            "info": {...}, # 完整的原始数据，用于计算Hash
            "brief": {...} # 精简数据，用于展示
        }
        """
        # 1. 计算脚本自身的 Hash
        script_hash = Hasher.build_file_hash(self._probe_script_path)

        # 2. [FIX] 先执行完整探测获取 raw_data
        # 为了计算包含硬件能力变化的精确 Hash，我们需要完整的数据
        raw_data = self._produce_raw_data()

        # 3. [FIX] 构建 Hash 数据源：移除 OS Version，保留其他所有信息
        data_for_hash = copy.deepcopy(raw_data)
        if 'system' in data_for_hash and 'os' in data_for_hash['system']:
            # 移除详细的补丁版本号，避免 Windows 频繁的小版本更新导致缓存失效
            data_for_hash['system']['os'].pop('version', None)
            # 也可以考虑移除 'release'，但 release 通常区分大版本 (如 Win10 vs Win11)，建议保留
        
        # 将字典转为字符串并计算 Hash
        probe_hash = Hasher.build_safe_hash(json.dumps(data_for_hash, sort_keys=True))

        # 4. 尝试加载缓存
        cache_filename = f"env_pkg_{script_hash[:8]}_{probe_hash[:8]}.json"
        cache_path = os.path.join(self.cache_dir, cache_filename)

        if os.path.exists(cache_path):
            try:
                with open(cache_path, 'r', encoding='utf-8') as f:
                    pkg = json.load(f)
                if "info" in pkg and "brief" in pkg:
                    # [DEBUG] 可选：打印加载信息
                    # print(f"[EnvDetector] Cache hit: {cache_filename}")
                    return pkg
            except Exception as e:
                print(f"[EnvDetector] Cache load failed: {e}")

        # 5. 如果未命中，使用刚才已经探测好的 raw_data 构建新包
        print(f"[EnvDetector] Running probe & generating package...")
        brief_data = self._get_brief_data(raw_data)

        pkg = {
            "name": "oio_env_detector",
            "info": raw_data,
            "brief": brief_data
        }

        # 保存
        try:
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(pkg, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[EnvDetector] Save cache failed: {e}")

        return pkg

    # -------------------------------------------------------------------------
    # 辅助函数
    # -------------------------------------------------------------------------

    def _get_gpu_backends(self) -> Dict[str, Any]:
        try:
            available_codecs = getattr(av, 'codecs_available', set())
            # 这里的逻辑会检测显卡驱动更新带来的新编解码器
            supported_suffixes = [s for s in self.HW_BACKEND_DETAILS.keys() if any(c.endswith(s) for c in available_codecs)]
            return {"supported_suffixes": sorted(supported_suffixes)}
        except Exception as e: return {"error": str(e)}

    def _get_ffmpeg_full_info(self) -> Dict[str, Any]:
        try:
            env = {k: v for k, v in os.environ.items() if k in ["PATH", "SYSTEMROOT"]}
            proc = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True, timeout=10, env=env)
            if proc.returncode != 0: return {"error": "ffmpeg command failed", "stderr": proc.stderr}
            lines = [line.strip() for line in proc.stdout.split('\n') if line.strip()]
            if not lines: return {"raw": "empty output"}

            info = {"version": "unknown", "compiler": "", "configuration": "", "libraries": {}}
            version_match = re.search(r'ffmpeg version ([^ ]+)', lines[0])
            if version_match: info["version"] = version_match.group(1)

            for line in lines[1:]:
                if line.startswith('built with'): info["compiler"] = line.split('built with', 1)[1].strip()
                elif line.startswith('configuration:'):
                    config_str = line.split('configuration:', 1)[1].strip()
                    keywords = ['--enable-', '--disable-', '--arch=', '--target-os=']
                    key_configs = [c for c in config_str.split() if any(k in c for k in keywords)]
                    info["configuration"] = " ".join(key_configs)
                elif line.startswith('lib'):
                    parts = line.split()
                    if len(parts) >= 3: info["libraries"][parts[0]] = " ".join(parts[1:3])

            return info
        except FileNotFoundError: return {"error": "ffmpeg executable not found in PATH"}
        except Exception as e: return {"error": str(e)}

    def _get_pyav_version(self) -> str: return av.__version__
    def _get_cpu_architecture(self) -> str: return platform.machine().lower()
    def _get_os_info(self) -> Dict[str, str]: return {"system": platform.system(), "release": platform.release(), "version": platform.version(), "machine": platform.machine()}
    def _get_av_library_versions(self) -> Dict[str, str]:
        try:
            if hasattr(av, 'library_versions'): return {k.decode(): v.decode() for k, v in av.library_versions.items()}
        except Exception: pass
        return {}

def print_environment_brief():
    print("=" * 60)
    print("OIO 环境简报")
    print("=" * 60)
    env = EnvironmentDetector()
    pkg = env.get_env_package()
    brief = pkg.get("brief", {})
    detector_name = pkg.get("name", "unknown")
    
    print(f"🌐 探测器名称: {detector_name}")
    print(f"📝 探测器版本:   {__version__}")
    print("-" * 60)
    sys_info = brief.get("system", {})
    print(f"💻 系统:   {sys_info.get('os', 'Unknown')}")
    print(f"🖥️  架构:   {sys_info.get('arch', 'Unknown')}")
    hw_info = brief.get("hardware_acceleration", {})
    print(f"\n⚡ 硬件加速能力:")
    if not hw_info: print("  (未检测到特定硬件后端)")
    else:
        for suffix, info in hw_info.items():
            caps = [k for k, v in {"encode": info.get('encode'), "decode": info.get('decode')}.items() if v]
            print(f"  [{suffix.lstrip('_')}] {info.get('full_name')} ({' / '.join(caps)})")
            if info.get('description'): print(f"      {info.get('description')}")
    print(f"\n🔧 核心依赖软件栈:")
    ff = brief.get("ffmpeg", {})
    if ff: print(f"  - FFmpeg: {ff.get('version', 'Unknown')}")
    pyav = brief.get("pyav", {})
    if pyav: print(f"  - PyAV:   {pyav.get('version', 'Unknown')}")
    print("=" * 60)

if __name__ == "__main__":
    print_environment_brief()
