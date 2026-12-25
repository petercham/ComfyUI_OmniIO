#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Omni Cache System v3.34 (True Refactor - Logic Corrected)
- [KEEP] 保留精简的代码风格和列表推导式。
- [KEEP] 保留 _get_owning_class 的 inspect.unwrap 健壮性。
- [KEEP] 保留完整的 Debug 诊断报告。
- [FIX] 恢复 _normalize_prefix，保证与旧缓存的兼容性。
- [FIX] 修复 context_objects 分配的 elif Bug，改为双重 if 判断。
"""

import json
import os
import re
import glob
import inspect
import platform
import sys
from typing import Any, Dict, Optional, Callable, TypedDict, List, Union, Set
from datetime import datetime, timedelta

from .common_utils import Hasher, clean_nulls

# ============================================================================
# 0. 极简元数据结构
# ============================================================================

class CacheMetadata(TypedDict, total=False):
    name: str
    hash: str
    pre_hash: str
    core_hash: str
    environment: Dict[str, Any]
    dependencies: Dict[str, str]
    generate_time: str
    path: str
    version: Optional[str]

# ============================================================================
# 1. 核心缓存管理器
# ============================================================================

class CacheManager:
    def __init__(self, cache_dir: str = "./oio_cache"):
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self._detector_func: Optional[Callable[[], Dict]] = None
        self._env_cache: Optional[Dict] = None

    def register_env_detector(self, detector_func: Callable[[], Dict]):
        self._detector_func = detector_func

    def _get_builtin_env_package(self) -> Dict:
        basic_info = {
            "system": platform.system(),
            "arch": platform.machine(),
            "python": platform.python_version()
        }
        return {
            "name": "cache_system",
            "info": basic_info,
            "brief": basic_info
        }

    def _get_env_package(self) -> Dict:
        if self._env_cache is not None:
            return self._env_cache
        result = None
        if self._detector_func is not None:
            try: result = self._detector_func()
            except Exception as e: print(f"[OmniCache] Injected detector failed: {e}")
        if result is None:
            result = self._get_builtin_env_package()
        self._env_cache = result
        return result

    def _get_safe_cache_path(self, namespace: str, identifier: str, suffix: str = "json") -> str:
        safe_ns = re.sub(r'[^\w\-_\.]', '_', namespace)
        safe_id = re.sub(r'[^\w\-_\.]', '_', str(identifier) if identifier else 'default')
        return os.path.join(self.cache_dir, f"{safe_ns}_{safe_id}.{suffix}")

    def _cleanup_stale_cache(self, namespace: str, current_meta_hash: str):
        pattern = os.path.join(self.cache_dir, f"{namespace}_*.json")
        now = datetime.now()
        threshold = now - timedelta(days=7)
        for filepath in glob.glob(pattern):
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                meta_block = data.get('_metadata') or data.get('_meta_data') or {}
                file_hash = meta_block.get('hash')
                if file_hash and file_hash != current_meta_hash:
                    gen_time_str = meta_block.get('generate_time')
                    if gen_time_str and datetime.fromisoformat(gen_time_str) < threshold:
                        os.remove(filepath)
            except: pass

    def _save_cache(self, namespace: str, identifier: str, data: dict, meta_dict: dict):
        self._cleanup_stale_cache(namespace, meta_dict.get("hash"))
        with open(self._get_safe_cache_path(namespace, identifier), 'w', encoding='utf-8') as f:
            json.dump({'_metadata': meta_dict, **data}, f, indent=2, ensure_ascii=False)

    def _load_cache(self, namespace: str, identifier: str) -> Optional[dict]:
        cache_path = self._get_safe_cache_path(namespace, identifier)
        if not os.path.exists(cache_path): return None
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except: return None

    def _check_cache(self, namespace: str, identifier: str, meta_hash: str) -> bool:
        cache_path = self._get_safe_cache_path(namespace, identifier)
        if not os.path.exists(cache_path): return False
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            stored_hash = (data.get('_metadata') or data.get('_meta_data') or {}).get('hash')
            return stored_hash == meta_hash
        except: return False

    def _scan_namespace_meta(self, namespace: str) -> Optional[CacheMetadata]:
        files = sorted(glob.glob(os.path.join(self.cache_dir, f"{namespace}_*.json")), key=os.path.getmtime, reverse=True)
        for filepath in files:
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                meta = data.get('_metadata') or data.get('_meta_data')
                if meta: return meta
            except: continue
        return None

    def _get_func_code(self, func: Optional[Callable]) -> Optional[str]:
        if func is None: return None
        try:
            return inspect.getsource(func)
        except Exception:
            return None

    def _get_code_from_objects(self, objs: Set[Union[type, Callable]]) -> str:
        sorted_objs = sorted(objs, key=lambda x: getattr(x, '__qualname__', getattr(x, '__name__', str(x))))
        codes = []
        for obj in sorted_objs:
            try:
                codes.append(inspect.getsource(obj))
            except Exception: pass
        return "\n".join(codes)

    def _get_owning_class(self, func: Callable, frame_globals: Dict) -> Optional[type]:
        # [OPT] Robust unwrap with exception handling
        try: func = inspect.unwrap(func)
        except Exception: pass
        
        if inspect.ismethod(func):
            owner = func.__self__
            if inspect.isclass(owner): return owner
            elif hasattr(owner, '__class__'): return owner.__class__
        
        qualname = getattr(func, '__qualname__', '')
        if '.' in qualname:
            return frame_globals.get(qualname.split('.')[0])
        return None

    @staticmethod
    def _normalize_prefix(name: str) -> str:
        # [FIX] Restored for backward compatibility
        parts = name.split('_')
        if len(parts) >= 3: return "_".join(parts[:2])
        return name

    def run(self, func_pre: Callable, func_core: Callable, 
            func_post: Optional[Callable] = None, 
            dep_filepaths: list = None, 
            script_version: str = None,
            name: str = None,        
            core_name: str = None,   
            verbose: bool = False,
            debug: bool = False,
            context_objects: Optional[List[Union[type, Callable]]] = None) -> dict:

        # --- 0. 基础信息准备 ---
        frame = inspect.currentframe().f_back
        caller_file = None
        while frame:
            cf = frame.f_globals.get('__file__')
            if cf and not cf.endswith('__init__.py'):
                caller_file = cf
                break
            frame = frame.f_back
        if not caller_file: raise RuntimeError("Cannot determine script file.")

        is_top_level_script = (os.path.abspath(caller_file) == os.path.abspath(sys.argv[0]))
        effective_verbose = verbose and is_top_level_script
        effective_debug = debug and is_top_level_script

        script_name = os.path.basename(caller_file).replace('.py', '')
        base_ns = name or core_name or self._normalize_prefix(script_name)

        # --- 1. 获取历史元数据 ---
        old_meta = self._scan_namespace_meta(base_ns)

        # --- 2. 计算指纹数据 ---
        env_pkg = self._get_env_package()
        current_env_hash = Hasher.build_safe_hash(json.dumps(env_pkg, sort_keys=True, ensure_ascii=False))

        if dep_filepaths:
            dep_map = {os.path.basename(fp): Hasher.build_file_hash(fp) for fp in dep_filepaths if os.path.exists(fp)}
        else:
            dep_map = {}
            for name_key, obj in inspect.currentframe().f_back.f_globals.items():
                if inspect.ismodule(obj) and hasattr(obj, '__file__') and obj.__file__:
                    if name_key.startswith('oio_') or name_key == 'av':
                        dep_map[os.path.basename(obj.__file__)] = Hasher.build_file_hash(obj.__file__)
        sorted_deps = {k: dep_map[k] for k in sorted(dep_map.keys())}
        current_deps_hash = Hasher.build_safe_hash(json.dumps(sorted_deps, sort_keys=True, ensure_ascii=False))

        # --- 2.5 智能上下文分配 (CORRECTED LOGIC v3.35) ---
        auto_pre_class = self._get_owning_class(func_pre, inspect.currentframe().f_back.f_globals)
        auto_core_class = self._get_owning_class(func_core, inspect.currentframe().f_back.f_globals)
        auto_post_class = self._get_owning_class(func_post, inspect.currentframe().f_back.f_globals) if func_post else None
        
        pre_ctx_set, core_ctx_set, post_ctx_set = set(), set(), set()
        if auto_pre_class: pre_ctx_set.add(auto_pre_class)
        if auto_core_class: core_ctx_set.add(auto_core_class)
        if auto_post_class: post_ctx_set.add(auto_post_class)

        if context_objects:
            for obj in context_objects:
                is_pre = (obj == auto_pre_class)
                is_core = (obj == auto_core_class)
                is_post = (obj == auto_post_class)
                
                if is_pre:
                    pre_ctx_set.add(obj)
                if is_core:
                    core_ctx_set.add(obj)
                if is_post:
                    post_ctx_set.add(obj)
                
                if not is_pre and not is_core and not is_post:
                    pre_ctx_set.add(obj)
                    core_ctx_set.add(obj)
                    post_ctx_set.add(obj)

        # --- 3. 计算 Hash (CORRECTED) ---
        pre_code = self._get_func_code(func_pre)
        full_pre_code = f"{pre_code}\n{self._get_code_from_objects(pre_ctx_set)}" if pre_ctx_set else pre_code
        
        core_code = self._get_func_code(func_core)
        full_core_code = f"{core_code}\n{self._get_code_from_objects(core_ctx_set)}" if core_ctx_set else core_code
        
        post_code = self._get_func_code(func_post) if func_post else ""
        full_post_code = f"{post_code}\n{self._get_code_from_objects(post_ctx_set)}" if post_ctx_set else post_code

        current_pre_hash = Hasher.build_safe_hash({"env": current_env_hash, "deps": current_deps_hash, "code": Hasher.build_safe_hash(full_pre_code or "")})
        current_core_hash = Hasher.build_safe_hash({"pre": current_pre_hash, "code": Hasher.build_safe_hash(full_core_code or "")})
        current_post_hash = Hasher.build_safe_hash({"core": current_core_hash, "code": Hasher.build_safe_hash(full_post_code or "")}) if func_post else current_core_hash
        
        current_final_hash = Hasher.build_safe_hash({
            "env": current_env_hash, 
            "deps": current_deps_hash, 
            "pre": current_pre_hash,
            "core": current_core_hash,
            "post": current_post_hash
        })

        # --- 4. 校验与诊断 (CORRECTED) ---
        old_final_hash = (old_meta or {}).get("hash")
        old_pre_hash = (old_meta or {}).get("pre_hash")
        old_core_hash = (old_meta or {}).get("core_hash")
        old_post_hash = (old_meta or {}).get("post_hash")
        old_env_hash = (old_meta or {}).get("environment", {}).get("hash")
        old_deps_map = (old_meta or {}).get("dependencies") or {}
        old_deps_hash = Hasher.build_safe_hash(json.dumps(old_deps_map, sort_keys=True, ensure_ascii=False)) if old_deps_map else ""

        run_phase_pre = run_phase_core = run_phase_post = False

        if current_final_hash == old_final_hash:
            if effective_verbose:
                print(f"\n[{base_ns}] 校验报告: [FINAL] PASS")
        else:
            if effective_verbose:
                print(f"\n[{base_ns}] 校验报告: [FINAL] DIFF")

            if effective_debug:
                print(f"  -> 详细诊断")
                match_env = (current_env_hash == old_env_hash)
                print(f"     [ENV]   Cur: {current_env_hash[:8]} | Old: {old_env_hash[:8] if old_env_hash else 'None'} | Match: {match_env}")
                
                if not match_env:
                    run_phase_pre = run_phase_core = run_phase_post = True
                else:
                    match_deps = (current_deps_hash == old_deps_hash)
                    print(f"     [DEPS]  Cur: {current_deps_hash[:8]} | Old: {old_deps_hash[:8] if old_deps_hash else 'None'} | Match: {match_deps}")
                    
                    if not match_deps:
                        changed_files = []
                        for k, v in sorted_deps.items():
                            old_v = old_deps_map.get(k)
                            if old_v is None: changed_files.append(f"+{k}")
                            elif old_v != v: changed_files.append(f"*{k}")
                        for k in old_deps_map:
                            if k not in sorted_deps: changed_files.append(f"-{k}")
                        print(f"           -> 变更项: {', '.join(changed_files) if changed_files else 'Unknown'}")
                        run_phase_pre = run_phase_core = run_phase_post = True
                    else:
                        match_pre = (current_pre_hash == old_pre_hash)
                        print(f"     [PRE]   Cur: {current_pre_hash[:8]} | Old: {old_pre_hash[:8] if old_pre_hash else 'None'} | Match: {match_pre}")
                        
                        if not match_pre:
                            print(f"           -> Pre 代码或上下文变更")
                            run_phase_pre = run_phase_core = run_phase_post = True
                        else:
                            match_core = (current_core_hash == old_core_hash)
                            print(f"     [CORE]  Cur: {current_core_hash[:8]} | Old: {old_core_hash[:8] if old_core_hash else 'None'} | Match: {match_core}")
                            
                            if not match_core:
                                print(f"           -> Core 代码或上下文变更")
                                run_phase_core = run_phase_post = True
                            else:
                                if func_post:
                                    match_post = (current_post_hash == old_post_hash)
                                    print(f"     [POST]  Cur: {current_post_hash[:8]} | Old: {old_post_hash[:8] if old_post_hash else 'None'} | Match: {match_post}")
                                    
                                    if not match_post:
                                        print(f"           -> Post 代码或上下文变更")
                                        run_phase_post = True
                                    else:
                                        print(f"           -> 文件格式/注释变更 (无逻辑变更)")
                                else:
                                    print(f"           -> 文件格式/注释变更 (无逻辑变更)")
            else:
                if current_pre_hash != old_pre_hash:
                    run_phase_pre = run_phase_core = run_phase_post = True
                elif current_core_hash != old_core_hash:
                    run_phase_core = run_phase_post = True
                elif func_post and current_post_hash != old_post_hash:
                    run_phase_post = True
                else:
                    run_phase_post = True

        if effective_verbose and (run_phase_pre or run_phase_core or run_phase_post):
            actions = [phase for phase, flag in [("Pre ", run_phase_pre), ("Core ", run_phase_core), ("Post", run_phase_post)] if flag]
            print(f"  [ACTION] 执行: {''.join(actions)}")

        # --- 5. 执行管线 ---
        if not (run_phase_pre or run_phase_core or run_phase_post):
            if self._check_cache(base_ns, current_final_hash[:8], current_final_hash):
                data = self._load_cache(base_ns, current_final_hash[:8])
                if data:
                    data["__from_cache__"] = True
                    return data
            else:
                run_phase_pre = run_phase_core = run_phase_post = True

        raw_pre_payload = raw_core_payload = final_data = None

        if run_phase_pre:
            if effective_verbose: print(f"  [EXEC] 执行 func_pre...")
            raw_pre_payload = func_pre()
            self._save_cache(f"{base_ns}_pre", current_pre_hash[:8], {"data": raw_pre_payload}, {"hash": current_pre_hash, "pre_hash": current_pre_hash})
        else:
            if effective_verbose: print(f"  [LOAD] 复用 Pre 缓存...")
            pre_data = self._load_cache(f"{base_ns}_pre", current_pre_hash[:8])
            if pre_data is None:
                print(f"  [WARN] Pre 缓存文件丢失，强制重新执行...")
                raw_pre_payload = func_pre()
                self._save_cache(f"{base_ns}_pre", current_pre_hash[:8], {"data": raw_pre_payload}, {"hash": current_pre_hash, "pre_hash": current_pre_hash})
            else:
                raw_pre_payload = pre_data.get("data")

        if run_phase_core:
            if effective_verbose: print(f"  [EXEC] 执行 func_core...")
            raw_core_payload = func_core(raw_pre_payload)
            self._save_cache(f"{base_ns}_core", current_core_hash[:8], {"data": raw_core_payload}, {"hash": current_core_hash, "pre_hash": current_pre_hash, "core_hash": current_core_hash})
        else:
            if effective_verbose: print(f"  [LOAD] 复用 Core 缓存...")
            core_data = self._load_cache(f"{base_ns}_core", current_core_hash[:8])
            if core_data is None:
                print(f"  [WARN] Core 缓存文件丢失，强制重新执行...")
                raw_core_payload = func_core(raw_pre_payload)
                self._save_cache(f"{base_ns}_core", current_core_hash[:8], {"data": raw_core_payload}, {"hash": current_core_hash, "pre_hash": current_pre_hash, "core_hash": current_core_hash})
            else:
                raw_core_payload = core_data.get("data")

        if run_phase_post:
            if func_post is not None:
                if effective_verbose: print(f"  [EXEC] 执行 func_post...")
                final_data = func_post(raw_core_payload)
            else:
                if effective_verbose: print(f"  [EXEC] 无 func_post，直接使用 func_core 结果...")
                final_data = raw_core_payload
        else:
            final_data = raw_core_payload

        # --- 6. 保存最终结果 ---
        env_to_store = env_pkg
        if "brief" in env_pkg:
            env_to_store = {
                "name": env_pkg.get("name"),
                "hash": current_env_hash,
                "brief": env_pkg.get("brief")
            }

        final_meta = clean_nulls({
            "name": script_name,
            "hash": current_final_hash,
            "pre_hash": current_pre_hash,
            "core_hash": current_core_hash,
            "post_hash": current_post_hash if func_post else None,
            "version": script_version, 
            "path": caller_file,
            "generate_time": datetime.now().isoformat(),
            "environment": env_to_store,
            "dependencies": sorted_deps
        })

        export_data = {"_metadata": final_meta, "__from_cache__": False, **final_data}
        
        if effective_verbose: print(f"  [SAVE] 保存最终缓存 ({current_final_hash[:8]})...")
        self._save_cache(base_ns, current_final_hash[:8], export_data, final_meta)

        return export_data

# ============================================================================
# 2. 数据导出管理器
# ============================================================================

class ExportManager:
    def __init__(self, module_prefix: str, output_dir: str, auto_register: bool = True, suffix: str = ""):
        self.prefix = module_prefix
        self.output_dir = output_dir
        self.auto_register = auto_register
        self.suffix = suffix 
        os.makedirs(self.output_dir, exist_ok=True)

    def export(self, data: dict, filename: str, verbose: bool = True):
        path = os.path.join(self.output_dir, filename)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        if verbose: print(f"  💾 已导出数据到: {filename}")

    def export_all(self, data: dict, meta_arg: dict = None, verbose: bool = True, custom_keys: list = None):
        target_keys = custom_keys if custom_keys is not None else ["raw", "cleaned", "structure", "index"]
        meta = meta_arg or data.get("_metadata") or data.get("_meta_data")
        exported_count = 0
        for key in target_keys:
            if key in data and data[key] is not None:
                filename = f"{self.prefix}_{key}{self.suffix}.json"
                content = {"_metadata": meta, **data[key]} if isinstance(data[key], dict) else {"_metadata": meta, "value": data[key]}
                self.export(content, filename, verbose=verbose)
                exported_count += 1
        if verbose and exported_count == 0:
            print(f"  [WARN] 数据中未包含目标导出 Key ({', '.join(target_keys)})，跳过导出。")

    def get_filepath(self, filename: str) -> str:
        return os.path.join(self.output_dir, filename)

# ============================================================================
# 3. 全局单例
# ============================================================================

_cache_manager_instances = {}
def get_cache_manager(cache_dir: str = "./oio_cache") -> CacheManager:
    key = os.path.abspath(cache_dir)
    if key not in _cache_manager_instances:
        _cache_manager_instances[key] = CacheManager(cache_dir)
    return _cache_manager_instances[key]

# ============================================================================
# 4. LRU
# ============================================================================
from collections import OrderedDict
from typing import Any, Optional, Generic, TypeVar
K = TypeVar('K')
V = TypeVar('V')

class LRUCache(Generic[K, V]):
    def __init__(self, maxsize: int):
        if maxsize <= 0: raise ValueError("maxsize must be a positive integer")
        self.maxsize = maxsize
        self._cache: OrderedDict[K, V] = OrderedDict()
    def get(self, key: K) -> Optional[V]:
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        return None
    def put(self, key: K, value: V) -> None:
        if key in self._cache:
            self._cache.move_to_end(key)
        elif len(self._cache) >= self.maxsize:
            self._cache.popitem(last=False)
        self._cache[key] = value
    def remove(self, key: K) -> bool:
        if key in self._cache:
            del self._cache[key]
            return True
        return False
    def clear(self) -> None: self._cache.clear()
    def __len__(self) -> int: return len(self._cache)
    def __contains__(self, key: K) -> bool: return key in self._cache
    def keys(self): return self._cache.keys()
    def values(self): return self._cache.values()
