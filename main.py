#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
DEM 3D 地形模型生成器
从高程图(TIFF)生成 3D 地形模型，支持导出 STL/STEP 用于 3D 打印
"""

import sys
import os
from PyQt5.QtWidgets import QApplication

from dem_app import DEMApp

def main():
    app = QApplication(sys.argv)
    app.setApplicationName("DEM 3D 地形模型生成器")
    window = DEMApp()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
