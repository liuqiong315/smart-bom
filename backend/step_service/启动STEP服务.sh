#!/bin/bash
# STEP文件解析服务启动脚本

echo "============================================"
echo "    STEP文件解析服务 (pythonOCC)"
echo "============================================"
echo ""

# 激活conda环境
source ~/miniforge3/etc/profile.d/conda.sh
conda activate occ

# 检查依赖
echo "[1/2] 检查依赖..."
pip show flask > /dev/null 2>&1
if [ $? -ne 0 ]; then
    echo "安装Flask..."
    pip install flask -q
fi

# 启动服务
echo "[2/2] 启动服务..."
echo ""
echo "服务地址: http://localhost:5001"
echo ""
cd "$(dirname "$0")"
python step_server.py
