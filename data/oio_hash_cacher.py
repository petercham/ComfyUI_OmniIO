#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用缓存管理器 v4.9 (显式依赖传递版)
- [FIX] build_export_metadata 完全信任传入参数，不再自动提取
- [USE] 要求业务层显式提供分离的 env_meta 和 env_brief
"""

import json
import os
import re
import glob
from typing import Any, Dict, Optional, Callable
from datetime import datetime
from dataclasses import dataclass, field

try:
    import xxhash
    XXH_AVAILABLE = True
except ImportError:
    XXH_AVAILABLE = False

__version__ = "v4.9"

class HashUtility:
    # ... (保持 v4.6.1 不变) ...
    @staticmethod
    def build_safe_hash(*args: Any, bits: int = 64) -> str:
        try:
            normalized_parts = []
            for arg in args:
                if isinstance(arg, (str, int, float, bool, bytes, type(None))):
                    normalized_parts.append(str(arg))
                elif isinstance(arg, (list, tuple)):
                    normalized_parts.append(json.dumps([str(x) for x in arg], sort_keys=True))
                elif isinstance(arg, dict):
                    normalized_parts.append(json.dumps(arg, sort_keys=True, default=str))
                elif hasattr(arg, 'name'):
                    normalized_parts.append(str(arg.name))
                else:
                    normalized_parts.append(str(arg))
            normalized = json.dumps(normalized_parts, sort_keys=True, ensure_ascii=False)
            
            if XXH_AVAILABLE:
                hasher_map = {32: xxhash.xxh32, 64: xxhash.xxh64, 128: xxhash.xxh128}
                if bits in hasher_map: 
                    return hasher_map[bits](normalized.encode()).hexdigest()
            
            import hashlib
            if bits == 256: return hashlib.sha256(normalized.encode()).hexdigest()
            elif bits <= 64: return hashlib.md5(normalized.encode()).hexdigest()
            else: return hashlib.sha256(normalized.encode()).hexdigest()
        except Exception: 
            import hashlib
            return hashlib.md5(str(args).encode()).hexdigest()

    @staticmethod
    def build_file_hash(file_path: str, bits: int = 64) -> str:
        try:
            import hashlib
            with open(file_path, 'rb') as f:
                content = f.read()
                if XXH_AVAILABLE:
                    if bits == 32: return xxhash.xxh32(content).hexdigest()
                    if bits == 64: return xxhash.xxh64(content).hexdigest()
                    if bits == 128: return xxhash.xxh128(content).hexdigest()
                if bits == 256: return hashlib.sha256(content).hexdigest()
                return hashlib.md5(content).hexdigest()[:16]
        except Exception: 
            return ""

    @staticmethod
    def build_export_metadata(
        script_meta: dict, 
        env_meta: Optional[Dict[str, Any]] = None,
        env_brief: Optional[Dict[str, Any]] = None,
        extra_deps_map: Optional[Dict[str, object]] = None
    ) -> Dict[str, Any]:
        """
        [Standard] 构建标准化元数据 (完全显式模式)
        直接组装，不做任何智能推断，避免污染
        """
        # 1. 处理外部依赖
        dependencies = {}
        if extra_deps_map:
            for mod_name in sorted(extra_deps_map.keys()):
                mod_obj = extra_deps_map[mod_name]
                mod_file = getattr(mod_obj, '__file__', None)
                mod_ver = getattr(mod_obj, '__version__', 'Unknown')
                if mod_file: mod_hash = HashUtility.build_file_hash(mod_file)
                else: mod_hash = "Unknown"
                dependencies[mod_name] = {"version": mod_ver, "hash": mod_hash}

        # 2. 构建环境块 (显式组装)
        if env_meta and isinstance(env_meta, dict):
            env_final = env_meta.copy()
            if env_brief:
                env_final["brief"] = env_brief
            elif "brief" not in env_final:
                env_final["brief"] = {"status": "unknown"}
        else:
            # 兜底
            env_final = env_brief if env_brief else {"status": "unknown"}

        return {
            "export_time": datetime.now().isoformat(),
            "script": script_meta,
            "environment": env_final,
            "dependencies": dependencies
        }

class EnvHelper:
    @staticmethod
    def detect_safe() -> tuple[str, dict, dict]:
        try:
            import oio_env_detector
            detector = oio_env_detector.EnvironmentDetector()
            # 假设新版 get_brief 返回完整包
            full_pkg = detector.get_brief()
            
            env_meta = full_pkg["_meta"]
            env_brief = full_pkg.get("brief", {})
            env_hash = env_brief.get("env_hash") if env_brief else "unknown"
            
            return env_hash, env_brief, env_meta
        except Exception as e:
            import platform, sys
            basic_hash = HashUtility.build_safe_hash(platform.system(), platform.python_version(), sys.version)
            basic_brief = {"os": platform.system(), "python": platform.python_version(), "status": "fallback"}
            basic_meta = {"name": "fallback_env", "version": "1.0", "hash": basic_hash}
            return basic_hash, basic_brief, basic_meta

@dataclass
class PipelineConfig:
    core_ns: str
    core_id: str
    core_ver: str
    final_ns: str
    final_id: str
    final_ver: str
    core_producer: callable
    post_processor: callable
    script_name: str
    script_path: str
    script_version: str
    modules_map: Dict[str, Any] = field(default_factory=dict)
    env_hash: Optional[str] = None
    env_meta: Optional[Dict] = None
    env_brief: Optional[Dict] = None
    core_deps_modifier: Optional[Callable[[Dict], Dict]] = None
    verbose: bool = False

class CacheManager:
    # ... (保持 v4.6.1 不变) ...
    def __init__(self, cache_dir: str = "./oio_cache", hash_bits: int = 64):
        self.cache_dir = cache_dir
        self.hash_bits = hash_bits
        os.makedirs(cache_dir, exist_ok=True)

    def get_safe_cache_path(self, namespace: str, identifier: str, version: str, suffix: str = "json") -> str:
        safe_ns = re.sub(r'[^\w\-_\.]', '_', namespace)
        safe_id = re.sub(r'[^\w\-_\.]', '_', str(identifier) if identifier else 'default')
        safe_ver = re.sub(r'[^\w\-_\.]', '_', version)
        path_key = HashUtility.build_safe_hash(safe_ns, safe_id, safe_ver, bits=self.hash_bits)[:16]
        filename = f"{safe_ns}_{safe_id}_{safe_ver}_{path_key}.{suffix}"
        return os.path.join(self.cache_dir, filename)

    def should_regenerate(self, namespace: str, identifier: str, version: str, 
                         dependencies: Optional[Dict[str, Any]] = None, 
                         ttl_seconds: Optional[int] = None) -> bool:
        cache_path = self.get_safe_cache_path(namespace, identifier, version)
        if not os.path.exists(cache_path): return True
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            metadata = data.get('_metadata', {})
            if metadata.get('version') != version: return True
            if dependencies:
                stored_deps = metadata.get('dependencies', {})
                for k, v in dependencies.items():
                    if stored_deps.get(k) != v: return True
            if ttl_seconds:
                gen_time = metadata.get('generated_at')
                if gen_time:
                    try:
                        if (datetime.now() - datetime.fromisoformat(gen_time)).total_seconds() > ttl_seconds:
                            return True
                    except: pass
            return False
        except: return True

    def save_cache(self, namespace: str, identifier: str, version: str, 
                   data: dict, dependencies: Optional[Dict] = None):
        metadata = {
            'version': version,
            'generated_at': datetime.now().isoformat(),
            'dependencies': dependencies or {}
        }
        payload = {'_metadata': metadata, **data}
        cache_path = self.get_safe_cache_path(namespace, identifier, version)
        with open(cache_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def load_cache(self, namespace: str, identifier: str, version: str) -> Optional[dict]:
        cache_path = self.get_safe_cache_path(namespace, identifier, version)
        if not os.path.exists(cache_path): return None
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                data.pop('_metadata', None)
                return data
        except: return None

    def get_or_run_pipeline(self, config: PipelineConfig) -> dict:
        # 智能补全
        if config.env_hash is None and config.env_brief:
            config.env_hash = config.env_brief.get('env_hash')
        if config.env_hash is None:
            if config.verbose: print("[Pipeline] Auto-detecting environment context...")
            config.env_hash, config.env_brief, config.env_meta = EnvHelper.detect_safe()

        script_hash = HashUtility.build_file_hash(config.script_path)
        modules_map = config.modules_map or {}
        full_deps = {'env_hash': config.env_hash, 'script_hash': script_hash}
        
        for name, mod_obj in modules_map.items():
            mod_file = getattr(mod_obj, '__file__', None)
            if mod_file:
                full_deps[f'mod_{name}'] = HashUtility.build_file_hash(mod_file)

        core_deps = config.core_deps_modifier(full_deps) if config.core_deps_modifier else full_deps
        if core_deps is None: core_deps = {}

        if config.verbose: print(f"[Pipeline] Checking Final Cache ({config.final_ns}/{config.final_id})...")
        if not self.should_regenerate(config.final_ns, config.final_id, config.final_ver, full_deps):
            try:
                data = self.load_cache(config.final_ns, config.final_id, config.final_ver)
                if data:
                    if config.verbose: print("[Pipeline] Final Cache Hit.")
                    return data
            except: pass
        
        if config.verbose: print("[Pipeline] Final Cache Miss.")
        
        raw_payload = None
        if config.verbose: print(f"[Pipeline] Checking Core Cache ({config.core_ns}/{config.core_id})...")
        
        if not self.should_regenerate(config.core_ns, config.core_id, config.core_ver, core_deps):
            try:
                raw_payload = self.load_cache(config.core_ns, config.core_id, config.core_ver)
                if raw_payload:
                    if config.verbose: print("[Pipeline] Core Cache Hit.")
            except: pass
        
        if raw_payload is None:
            if config.verbose: print("[Pipeline] Core Cache Miss. Running Producer...")
            try:
                raw_payload = config.core_producer()
                if config.verbose: print("[Pipeline] Saving Core Payload...")
                self.save_cache(config.core_ns, config.core_id, config.core_ver, raw_payload, core_deps)
            except Exception as e:
                print(f"[Pipeline] Error in Producer: {e}")
                raise

        if config.verbose: print("[Pipeline] Running Post-Processor...")
        processed_data = config.post_processor(raw_payload)

        script_meta = {
            "name": config.script_name,
            "version": config.script_version,
            "path": config.script_path,
            "hash": script_hash
        }
        if config.verbose: print("[Pipeline] Building Export Metadata...")
        
        metadata = HashUtility.build_export_metadata(
            script_meta=script_meta,
            env_meta=config.env_meta,
            env_brief=config.env_brief,
            extra_deps_map=modules_map
        )
        
        export_data = {"_meta_data": metadata, **processed_data}
        if config.verbose: print("[Pipeline] Saving Final Payload...")
        try:
            self.save_cache(config.final_ns, config.final_id, config.final_ver, export_data, full_deps)
        except Exception as e:
            print(f"[Pipeline] Warning: Failed to save final cache: {e}")

        return export_data

    def clear_namespace(self, namespace: str):
        pattern = os.path.join(self.cache_dir, f"{namespace}_*.json")
        for f in glob.glob(pattern):
            try: os.remove(f)
            except: pass

_cache_manager_instances = {}
def get_cache_manager(cache_dir: str = "./oio_cache") -> CacheManager:
    key = os.path.abspath(cache_dir)
    if key not in _cache_manager_instances:
        _cache_manager_instances[key] = CacheManager(cache_dir)
    return _cache_manager_instances[key]

__all__ = [
    'HashUtility', 
    'DependencyValidator', 
    'CacheManager', 
    'get_cache_manager',
    'PipelineConfig',
    'EnvHelper'
]
