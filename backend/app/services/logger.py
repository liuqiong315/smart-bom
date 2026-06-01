"""
日志配置模块
"""

import logging
import os
from pathlib import Path
from logging.handlers import RotatingFileHandler

# 日志目录
LOG_DIR = Path(__file__).parent.parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

# 日志文件路径
LOG_FILE = LOG_DIR / "bom_system.log"

# 日志配置
def setup_logger():
    """配置日志系统"""
    # 创建logger
    logger = logging.getLogger("bom_system")
    logger.setLevel(logging.INFO)
    
    # 避免重复添加handler
    if logger.handlers:
        return logger
    
    # 格式化器
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s'
    )
    
    # 文件handler
    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=5
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    
    # 控制台handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    
    # 添加handler
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    
    return logger


# 全局logger实例
logger = setup_logger()


# 装饰器：错误处理和日志记录
def error_handler(logger=None):
    """错误处理和日志记录装饰器"""
    def decorator(func):
        def wrapper(*args, **kwargs):
            log = logger or setup_logger()
            try:
                return func(*args, **kwargs)
            except Exception as e:
                log.error(f"Error in {func.__name__}: {e}", exc_info=True)
                raise
        return wrapper
    return decorator


# 异步装饰器：错误处理和日志记录
def async_error_handler(logger=None):
    """异步错误处理和日志记录装饰器"""
    def decorator(func):
        async def wrapper(*args, **kwargs):
            log = logger or setup_logger()
            try:
                return await func(*args, **kwargs)
            except Exception as e:
                log.error(f"Error in async {func.__name__}: {e}", exc_info=True)
                raise
        return wrapper
    return decorator