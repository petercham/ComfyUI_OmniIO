"# OmniTools" 
"""
Omni 通用工具包
===============

一套用于 Python 的高效缓存管理、深度对象结构分析与标准化数据导出的工具集。

核心模块概览
------------

1. cache_system (缓存与导出系统)
   - **核心类**：
     - :class:`CacheManager`: 核心缓存管理器，实现基于脚本环境与依赖的智能缓存管线。
     - :class:`ExportManager`: 数据导出管理器，负责将数据拆分并注入元数据导出。
   - **主要职责**：
     - 提供两级缓存策略（Core Cache 与 Final Cache），最大化脚本执行效率。
     - 自动计算文件哈希、环境哈希与依赖哈希，确保缓存有效性。
     - 支持按标准键（raw, cleaned, structure, index）或**自定义键**拆分导出数据。
   - **使用方法**：
     .. code-block:: python
        from omni_cache import get_cache_manager, ExportManager
        
        # 1. 定义生产与处理函数
        def producer(): return {"data": 123}
        def processor(raw): return {"cleaned": raw["data"] * 2}
        
        # 2. 运行缓存管线
        mgr = get_cache_manager(cache_dir="./oio_cache")
        result = mgr.run(
            func_producer=producer,
            func_processor=processor,
            name="my_task",
            verbose=True
        )
        
        # 3. 导出数据 (支持自定义键 custom_keys)
        export_mgr = ExportManager(module_prefix="my_task", output_dir="./data")
        export_mgr.export_all(result, custom_keys=["cleaned"])  # 使用方案 B 的特性

2. object_destructor (结构探测器)
   - **核心类**：
     - :class:`Destructor`: 通用结构探测器。
   - **主要职责**：
     - 深度扫描任意 Python 对象（包括自定义类、容器）。
     - 自动推断并合并数据 Schema（支持 Union, List 等复杂类型）。
     - 提取原始数据快照，智能处理循环引用与递归深度限制。
   - **使用方法**：
     .. code-block:: python
        from omni_cache import Destructor
        
        dest = Destructor(max_depth=6)
        analysis = dest.run_analysis(
            samples=[my_obj],
            skip_types=["PIL.Image"],
            skip_keys={"_private"}
        )
        # 获取结构定义
        schema = Destructor.get_schema(analysis)

3. common_utils (通用工具)
   - **核心组件**：
     - :func:`Hasher`: 哈希生成工具。
     - :func:`clean_nulls`: 数据清洗工具。
   - **主要职责**：
     - 提供高性能的内容哈希计算（优先使用 xxhash）和文件哈希计算。
     - 清洗无效数据（None, False, 0, 空字符串/容器），净化数据结构。
   - **使用方法**：
     .. code-block:: python
        from omni_cache import Hasher, clean_nulls
        
        h = Hasher.build_safe_hash({"a": 1})
        clean_data = clean_nulls(raw_dict)
"""

__version__ = "v3.3"
"# OmniTools" 
