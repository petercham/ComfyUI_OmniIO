#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zhenghe 核心包初始化 v8.9 (适配 v3.17 Cache System)
- [FIX] 修正 func_producer/func_processor 参数名为 func_pre/func_core
- [NEW] 增加可选 func_post 参数透传
"""

import os
import sys
import inspect
import importlib
import json

# ============================================================================
# 1. 统一路径定义
# ============================================================================

PKG_ROOT = os.path.dirname(os.path.abspath(__file__))
PATHS = {
    "root": PKG_ROOT,
    "data": os.path.join(PKG_ROOT, "data"),
    "cache": os.path.join(PKG_ROOT, "oio_cache"),
}
for d in PATHS.values():
    if d != PATHS["root"]: os.makedirs(d, exist_ok=True)

parent_dir = os.path.dirname(PKG_ROOT)
if parent_dir not in sys.path: sys.path.insert(0, parent_dir)
if PKG_ROOT not in sys.path: sys.path.insert(0, PKG_ROOT)

# ============================================================================
# 2. 导入业务模块
# ============================================================================

from omni import cache_system, object_destructor, common_utils

# ============================================================================
# 3. 注册环境探测器
# ============================================================================

try:
    import oio_env_detector
    # print(f"[DEBUG] Loading env_detector from: {inspect.getfile(oio_env_detector)}")
    _env_detector_instance = oio_env_detector.EnvironmentDetector()
    _cache_mgr = cache_system.get_cache_manager(cache_dir=PATHS["cache"])
    _cache_mgr.register_env_detector(_env_detector_instance.get_env_package)
except ImportError:
    print("[Zhenghe Init] Warning: oio_env_detector not found.")
except Exception as e:
    print(f"[Zhenghe Init] Warning: Failed to register env detector ({e}).")

# ============================================================================
# 业务层：导出管理器
# ============================================================================

class ExportManager:
    DEFAULT_PIPELINE_KEYS = ["raw", "cleaned", "structure", "index"]
    def __init__(self, prefix: str, data_dir: str, suffix: str = ""):
        self.prefix = prefix
        self.data_dir = data_dir
        self.suffix = suffix
    def export(self, data: dict, filename: str = None, verbose: bool = True):
        if not filename: filename = f"{self.prefix}_custom{self.suffix}.json"
        target_path = os.path.join(self.data_dir, filename)
        try:
            with open(target_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            if verbose: print(f"  💾 已导出数据到: {filename}")
        except Exception as e:
            print(f"  [ERROR] 导出文件失败 ({filename}): {e}")
    def export_all(self, data: dict, meta_arg: dict = None, keys: list = None, verbose: bool = True):
        if keys is None: keys = data.get("_export_schema")
        if keys is None: keys = self.DEFAULT_PIPELINE_KEYS
        meta = meta_arg or data.get("_metadata")
        exported_count = 0
        for key in keys:
            if key.startswith("_"): continue
            if key in data and data[key] is not None:
                filename = f"{self.prefix}_{key}{self.suffix}.json"
                payload = {"_metadata": meta}
                if isinstance(data[key], dict):
                    payload.update(data[key])
                else:
                    payload["value"] = data[key]
                self.export(payload, filename, verbose=verbose)
                exported_count += 1
        if verbose and exported_count == 0:
            print(f"  [WARN] 数据中未包含指定的 Key ({', '.join(keys)})，跳过导出。")

# ============================================================================
# 4. 暴露接口
# ============================================================================

def get_cache_manager():
    return cache_system.get_cache_manager(cache_dir=PATHS["cache"])

def get_export_manager(prefix: str = None, target_dir: str = None, suffix: str = "") -> ExportManager:
    if prefix is None:
        frame = inspect.currentframe().f_back
        if frame and frame.f_globals.get('__file__'):
            filepath = frame.f_globals['__file__']
            name = os.path.basename(filepath).replace('.py', '')
            parts = name.split('_')
            if len(parts) > 2: prefix = "_".join(parts[:2]) 
            else: prefix = name
        else: prefix = "unknown_module"
    if not prefix: prefix = "unknown"
    use_dir = target_dir if target_dir is not None else PATHS["data"]
    return ExportManager(prefix, use_dir, suffix=suffix)

# ============================================================================
# 5. Pipeline 扩展：基于 Hash 的增量判断
# ============================================================================

DEBUG_REPORT = True

def run_with_meta_check(prefix: str, 
                        func_pre,
                        func_core,
                        func_post=None,
                        script_version: str = None, 
                        verbose: bool = True,
                        context_objects=None, # <--- 关键修改：新增 context_objects 参数
                        ):
    """
    [STD] 执行 Pre-Core-Post 管线。
    [FIX] 参数名修正以适配 cache_system v3.28。
    [NEW] 增加 context_objects 支持传入类对象以检测上下文变更。
    """
    meta_file = os.path.join(PATHS["data"], f"{prefix}_meta.json")
    
    last_hash = None
    # 尝试读取旧的 meta 文件（仅用于兼容性，实际上主要依赖 __from_cache__ 标志）
    try:
        if os.path.exists(meta_file):
            with open(meta_file, 'r', encoding='utf-8') as f:
                old_meta = json.load(f)
                last_hash = old_meta.get('hash')
    except Exception:
        pass

    def _resolve_module_path(module_name):
        mod = sys.modules.get(module_name)
        if mod and hasattr(mod, '__file__'):
            path = os.path.abspath(mod.__file__)
            if os.path.exists(path): return path
        try:
            mod = importlib.import_module(module_name)
            if mod and hasattr(mod, '__file__'):
                path = os.path.abspath(mod.__file__)
                if os.path.exists(path): return path
        except: pass
        return None

    deps = []
    core_deps = get_core_dependencies()
    if core_deps: deps.extend(core_deps)
    
    if hasattr(func_pre, '__self__') and hasattr(func_pre.__self__, 'DEPENDENCIES'):
        module_deps = func_pre.__self__.DEPENDENCIES
        print(f"  [Dep] 检测到业务模块显式依赖: {module_deps}")
        for dep_name in module_deps:
            dep_path = _resolve_module_path(dep_name)
            if dep_path: deps.append(dep_path)
            elif verbose: print(f"  [Dep] Warning: 无法解析依赖模块 -> {dep_name}")

    caller_frame = inspect.currentframe().f_back
    caller_file = caller_frame.f_globals.get('__file__') if caller_frame else None
    
    cache_mgr = cache_system.get_cache_manager(cache_dir=PATHS["cache"])
    
    # [NEW] 调用底层 run，透传 context_objects
    data = cache_mgr.run(
        func_pre=func_pre,
        func_core=func_core,
        func_post=func_post,
        dep_filepaths=deps,
        script_version=script_version,
        name=prefix,
        verbose=verbose,
        context_objects=context_objects, # <--- 关键修改：透传上下文对象
        debug=DEBUG_REPORT,  # <--- 关键：透传下去
    )
    
    if caller_file and isinstance(data.get('_metadata'), dict):
        meta = data['_metadata']
        meta['name'] = os.path.basename(caller_file).replace('.py', '')
        meta['path'] = caller_file

    meta = data.get('_metadata') or data.get('_meta_data')
    
    # [FIX] 优化更新判断逻辑：直接使用底层返回的 __from_cache__ 标志
    # 这样避免了磁盘 meta 文件不同步导致的问题
    is_from_cache = data.get('__from_cache__', False)
    is_updated = not is_from_cache

    if is_updated:
        try:
            with open(meta_file, 'w', encoding='utf-8') as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)
            if verbose: print(f"  📝 已更新 Meta 文件 ({os.path.basename(meta_file)}).")
        except Exception as e:
            print(f"  [ERROR] 保存 Meta 文件失败: {e}")

    return data, meta, is_updated

def get_core_dependencies():
    core_files = []
    base_dir = os.path.dirname(os.path.abspath(__file__))
    core_files.append(os.path.abspath(__file__))
    def add_module_file(module_name):
        try:
            mod = sys.modules.get(module_name)
            if mod and hasattr(mod, '__file__'):
                f_path = os.path.abspath(mod.__file__)
                if os.path.exists(f_path): core_files.append(f_path)
        except: pass
    add_module_file('omni.cache_system')
    add_module_file('oio_env_detector')
    return core_files

Destructor = object_destructor.Destructor
clean_nulls = common_utils.clean_nulls
