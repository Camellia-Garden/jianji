"""Portable Node location for the optional browser checks."""
import os
import shutil


def node_binary():
    binary = os.environ.get('FENJING_NODE') or shutil.which('node')
    if not binary:
        raise RuntimeError('请先安装 Node.js，或用 FENJING_NODE 指定 node 路径')
    return binary
