# ==========================================
# 区域 3: utils/path - 路径处理系统
# 依赖: core.cache.LRUCache, core.types.PathPlan, core.utils.logger
# ==========================================

import uuid
import stat
from threading import Lock
import re
import os
import time
from pathlib import Path
from typing import Union, List, Literal, Dict, Any, Optional, Tuple

from ..core.types import PathPlan
from ..core.cache import LRUCache
from ..utils.logger import logger

# 路径类型常量
STREAMING_PROTOCOLS = {'rtsp', 'rtmp', 'http', 'https', 'udp', 'tcp', 'rtp', 'srtp', 'mms', 'hls'}
DEVICE_PATTERNS = [
    re.compile(r'^/dev/video\d+$'), re.compile(r'^/dev/audio\d+$'),
    re.compile(r'^\d+$'), re.compile(r'^video=.+', re.I), re.compile(r'^audio=.+', re.I),
    re.compile(r'^:dev:\d+$')
]
CLOUD_PATTERNS = [re.compile(r'^s3://.+'), re.compile(r'^gs://.+'), re.compile(r'^obs://.+'), re.compile(r'^cos://.+')]

def is_streaming_protocol(path: Union[str, Path]) -> bool:
    """判断是否为流媒体协议"""
    path_str = str(path)
    if '://' not in path_str: return False
    return path_str.split('://', 1)[0].lower() in STREAMING_PROTOCOLS

def is_device_path(path: Union[str, Path]) -> bool:
    """判断是否为设备路径"""
    return any(p.match(str(path)) for p in DEVICE_PATTERNS)

def is_cloud_storage(path: Union[str, Path]) -> bool:
    """判断是否为云存储路径"""
    return any(p.match(str(path)) for p in CLOUD_PATTERNS)

def get_path_type(path: Union[str, Path]) -> str:
    """获取路径类型"""
    path_str = str(path).strip()
    if is_streaming_protocol(path_str): return path_str.split('://')[0].lower()
    if is_device_path(path_str): return "device"
    if is_cloud_storage(path_str): return "cloud"
    if path_str.startswith('[') and path_str.endswith(']'): return "file_list"
    return "file"

def contains_symlink(path: Path) -> bool:
    """检查路径是否包含符号链接"""
    try:
        for p in [path, *path.parents]:
            if p.is_symlink():
                return True
        return False
    except OSError:
        return True


def safe_resolve_path(path: Path, base_dir: Path) -> Path:
    """安全路径解析（防穿越）"""
    if ".." in path.parts or path.is_absolute():
        raise ValueError(f"Path traversal detected: {path}")
    full_path = (base_dir / path).resolve(strict=False)
    try:
        full_path.relative_to(base_dir.resolve())
    except ValueError:
        raise ValueError(f"Path escapes base directory: {path} → {full_path}")
    return full_path

class PathInspector:
    """路径信息检查器"""
    _stat_cache: LRUCache[Dict[str, Any]] = LRUCache(maxsize=500, name="path_stat", ttl=10)
    _cache_lock = Lock()
    
    @staticmethod
    def get_stat(path: Union[str, Path]) -> Optional[Dict[str, Any]]:
        cache_key = str(path)
        with PathInspector._cache_lock:
            cached = PathInspector._stat_cache.get(cache_key)
            if cached is not None: return cached
        
        try:
            stat_result = os.lstat(path)
            if stat.S_ISLNK(stat_result.st_mode):
                logger.warning(f"Symbolic link detected: {path}")
                return None
            
            info = {
                "exists": True, "size": stat_result.st_size, "mtime": stat_result.st_mtime,
                "is_file": stat.S_ISREG(stat_result.st_mode), "is_dir": stat.S_ISDIR(stat_result.st_mode),
            }
            
            with PathInspector._cache_lock:
                PathInspector._stat_cache.set(cache_key, info)
            return info
        except FileNotFoundError:
            return {"exists": False}
        except OSError as e:
            logger.warning(f"Failed to stat path {path}: {e}")
            return None
    
    @staticmethod
    def check_size_warning(path: Union[str, Path], threshold_gb: float = 2.0) -> bool:
        info = PathInspector.get_stat(path)
        if info and info["exists"] and info["is_file"]:
            size_gb = info["size"] / (1024**3)
            if size_gb > threshold_gb:
                logger.warning(f"Large file detected: {path} ({size_gb:.2f}GB > {threshold_gb}GB)")
                return True
        return False
    
    @staticmethod
    def is_local_path(path: Union[str, Path]) -> bool:
        return get_path_type(path) in {"file", "file_list"}

class BatchPathResolver:
    """批量路径解析器"""
    @staticmethod
    def expand_paths(
        pattern_or_dir: Union[str, Path],
        extensions: Optional[set] = None,
        max_files: int = 10000,
        recursive: bool = False,
        base_dir: Optional[str] = None
    ) -> List[str]:
        if base_dir:
            base = Path(base_dir).resolve()
            path = base / pattern_or_dir
            try:
                path.resolve().relative_to(base)
            except ValueError:
                raise ValueError(f"Path escapes base: {path}")
        else:
            path = Path(pattern_or_dir)
        
        if path.is_dir() and recursive:
            count = sum(1 for _ in path.rglob('*'))
            if count > max_files:
                raise ValueError(f"Too many files (> {max_files})")
        
        if '*' in str(path) or '?' in str(path):
            files = sorted(path.parent.glob(path.name))
        elif path.is_dir():
            files = sorted(path.glob('**/*' if recursive else '*'))
        else:
            files = [path] if path.exists() else []
        
        if extensions:
            files = [f for f in files if f.suffix.lower().lstrip('.') in extensions]
        
        unique = []
        seen = set()
        for f in files:
            if not f.is_file(): continue
            try:
                resolved = f.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    unique.append(str(resolved))
            except (OSError, ValueError):
                continue
        
        if len(unique) > max_files:
            raise ValueError(f"Too many files matched: {len(unique)} > {max_files}")
        
        return unique

class PathHook:
    """路径规划与预占"""
    _BASE_NAME = "MediaIO"
    _NAME_PATTERN = re.compile(r'^[a-zA-Z0-9_-]+$')
    _VALID_NAME_CACHE: LRUCache[bool] = LRUCache(maxsize=1000, name="name_validation", ttl=60)
    _UNSAFE_PREFIXES = ["/", "\\", "."]
    _RETRY_MAX = 3
    _TTL = 7200
    _WIN_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    _scan_cache: LRUCache[Tuple[int, float]] = LRUCache(maxsize=2000, name="scan_counter", ttl=5)
    _scan_cache_lock = Lock()

    def __init__(self, output_base_dir: Optional[str] = None, placeholder_ttl: int = 7200):
        if output_base_dir is None:
            output_base_dir = str(Path.cwd() / "output")
        
        self.output_base_dir = Path(output_base_dir).resolve()
        self._TTL = placeholder_ttl
        self._instance_id = str(uuid.uuid4())[:8]
        self._placeholder_suffix = f"{self._instance_id}.tmp"
        self._ts_lock = Lock()
        self._last_ts = 0
        self._last_rnd = 0
        self._placeholder_lock = Lock()
        self._my_placeholders: Dict[str, float] = {}

    @staticmethod
    def _validate_name_part(name: str, field: str) -> str:
        is_valid = PathHook._VALID_NAME_CACHE.get(name)
        if is_valid is not None: return name
        
        if not name or '.' in name or not PathHook._NAME_PATTERN.fullmatch(name):
            raise ValueError(f"Invalid {field}: '{name}'")
        
        PathHook._VALID_NAME_CACHE.set(name, True)
        return name

    def plan_path(self, filename_prefix: str, suffix: Optional[List[str]] = None, 
                 timefolder: Literal[0, 1, 2, 3] = 0) -> PathPlan:
        """增强路径规划（防穿越+Windows保留名）"""
        if not filename_prefix:
            raise ValueError("filename_prefix must be non-empty")
        
        if any(filename_prefix.startswith(p) for p in self._UNSAFE_PREFIXES):
            raise ValueError(f"Unsafe path prefix: '{filename_prefix}'")
        
        prefix_path = Path(filename_prefix)
        if prefix_path.is_absolute() or ".." in prefix_path.parts:
            raise ValueError(f"Path traversal detected: '{filename_prefix}'")
        
        base_dir = self.output_base_dir.resolve()
        if contains_symlink(base_dir):
            raise ValueError("Base directory contains symbolic links")
        
        if contains_symlink(prefix_path):
            raise ValueError(f"Symbolic links not allowed: '{filename_prefix}'")
        
        full_path = safe_resolve_path(prefix_path, base_dir)
        subfolder_raw = str(prefix_path.parent) if prefix_path.parent != Path("") else ""
        basename = prefix_path.name or self._BASE_NAME
        basename = self._validate_name_part(basename, "basename")
        
        if subfolder_raw:
            for part in Path(subfolder_raw).parts:
                if part == ".": raise ValueError(f"Path traversal in subfolder: '{subfolder_raw}'")
                self._validate_name_part(part, "subfolder part")
        
        if suffix:
            filename = "_".join([basename] + [self._validate_name_part(s, "suffix") for s in suffix])
        else:
            filename = basename
        
        time_sub = ""
        if timefolder > 0:
            now = time.localtime()
            parts = [str(now.tm_year)]
            if timefolder >= 2: parts.append(f"{now.tm_mon:02d}")
            if timefolder >= 3: parts.append(f"{now.tm_mday:02d}")
            time_sub = str(Path(*parts))
        
        subfolder = str(Path(subfolder_raw, time_sub).as_posix()) if subfolder_raw or time_sub else ""
        full_output_folder = self.output_base_dir / subfolder
        
        if os.name == 'nt':
            for p in [filename, *Path(subfolder_raw).parts]:
                if Path(p).stem.upper() in self._WIN_RESERVED_NAMES:
                    raise ValueError(f"Windows reserved name detected: '{p}'")
        
        for _ in range(self._RETRY_MAX):
            try:
                full_output_folder.mkdir(parents=True, exist_ok=True)
                break
            except PermissionError:
                time.sleep(0.001)
        else:
            raise RuntimeError(f"Failed to create directory: {full_output_folder}")
        
        return PathPlan(full_output_folder=full_output_folder, filename=filename, subfolder=subfolder)

    def _generate_timestamp(self) -> str:
        with self._ts_lock:
            now_ms = time.time_ns() // 1_000_000
            if now_ms < self._last_ts: now_ms = self._last_ts + 1
            
            if now_ms == self._last_ts:
                self._last_rnd = (self._last_rnd + 1) % 1000
                if self._last_rnd == 0:
                    now_ms += 1
                    self._last_ts = now_ms
            else:
                self._last_ts = now_ms
                self._last_rnd = 0
            
            return f"{now_ms:013d}{self._last_rnd:03d}"

    def get_full_paths(self, path_plan: PathPlan, extension: str, *, 
                      batch_size: int = 1, timestamp: bool = False, 
                      counter_digits: int = 5) -> List[str]:
        final_paths, placeholder_paths = [], []
        
        try:
            if timestamp:
                for _ in range(batch_size):
                    ts = self._generate_timestamp()
                    filename = f"{path_plan.filename}_{ts}{extension}"
                    final_path = path_plan.full_output_folder / filename
                    placeholder_path = final_path.with_suffix(f"{final_path.suffix}{self._placeholder_suffix}")
                    
                    fd = os.open(str(placeholder_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                    os.close(fd)
                    
                    placeholder_paths.append(placeholder_path)
                    final_paths.append(str(final_path))
            else:
                final_paths, placeholder_paths = self._pregenerate_counter_paths_with_placeholder(path_plan, extension, batch_size, counter_digits)
        except Exception:
            for p in placeholder_paths: p.unlink(missing_ok=True)
            raise
        
        with self._placeholder_lock:
            for p in placeholder_paths:
                self._my_placeholders[str(p)] = time.time()
        
        return final_paths

    def _pregenerate_counter_paths_with_placeholder(self, path_plan: PathPlan, extension: str, 
                                                   batch_size: int, counter_digits: int) -> Tuple[List[str], List[Path]]:
        cache_key = f"{path_plan.full_output_folder}:{path_plan.filename}:{extension}:{counter_digits}"

        with PathHook._scan_cache_lock:
            cached = PathHook._scan_cache.get(cache_key)
            if cached and time.time() - cached[1] < 5.0:
                max_counter = cached[0]
            else:
                max_counter = self._scan_existing_counters(path_plan, extension, counter_digits)
                PathHook._scan_cache.set(cache_key, (max_counter, time.time()))

        final_paths, placeholder_paths = [], []

        for i in range(batch_size):
            counter = max_counter + 1 + i
            if counter >= 10 ** counter_digits:
                raise RuntimeError(f"Counter overflow: {counter}")

            filename = f"{path_plan.filename}_{counter:0{counter_digits}d}{extension}"
            final_path = path_plan.full_output_folder / filename
            placeholder_path = final_path.with_suffix(f"{final_path.suffix}{self._placeholder_suffix}")

            fd = os.open(str(placeholder_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            os.close(fd)

            placeholder_paths.append(placeholder_path)
            final_paths.append(str(final_path))

        return final_paths, placeholder_paths

    def _scan_existing_counters(self, path_plan: PathPlan, extension: str, counter_digits: int) -> int:
        pattern = re.compile(rf"^{re.escape(path_plan.filename)}_(\d{{{counter_digits}}}){re.escape(extension)}$")
        max_counter = 0
        
        try:
            for entry in os.scandir(path_plan.full_output_folder):
                if entry.is_file() and (match := pattern.match(entry.name)):
                    max_counter = max(max_counter, int(match.group(1)))
        except OSError:
            pass
        
        return max_counter

    def cleanup_placeholders(self, ttl_multiplier: float = 1.0) -> int:
        cleaned = 0
        cutoff = time.time() - self._TTL * ttl_multiplier

        with self._placeholder_lock:
            expired = [p for p, t in self._my_placeholders.items() if t < cutoff]
            for p in expired:
                Path(p).unlink(missing_ok=True)
                cleaned += 1
                self._my_placeholders.pop(p, None)

        if cleaned > 0:
            logger.warning(f"Cleaned {cleaned} stale placeholders (instance: {self._instance_id})")
        return cleaned