@echo off
cd /d "%~dp0"

echo ========================================
echo   DEM 3D Terrain Generator - Build EXE
echo ========================================
echo.

py -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --windowed ^
  --name "DEM_3D_Terrain_Generator" ^
  --collect-all rasterio ^
  --collect-all scipy ^
  --collect-all PyOpenGL ^
  --collect-all PyQt5 ^
  --hidden-import scipy.spatial._qhull ^
  --hidden-import scipy.interpolate._rbfinterp_pythran ^
  main.py

echo.
echo Build finished. Open:
echo dist\DEM_3D_Terrain_Generator\DEM_3D_Terrain_Generator.exe
echo.
pause
