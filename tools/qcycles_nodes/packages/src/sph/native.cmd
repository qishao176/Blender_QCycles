@echo off
setlocal
cd /d "%~dp0"
set TEMP=%CD%
set TMP=%CD%
set CMAKE_BUILD_PARALLEL_LEVEL=4
if not defined VSCMD_VER call "C:\Program Files\Microsoft Visual Studio\2022\Professional\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 -no_logo || exit /b 1
cmake -S upstream -B b -G Ninja -DCMAKE_BUILD_TYPE=Release -DSPH_LIBS_ONLY=ON -DUSE_AVX=OFF -DUSE_THIRD_PARTY_METHODS=OFF -DUSE_OpenMP=ON -DUSE_PYTHON_BINDINGS=OFF -DEIGEN3_INCLUDE_DIR="%CD%\upstream\extern\eigen" > configure.log 2>&1 || exit /b 1
cmake --build b --target SPlisHSPlasH -j 5 > build.log 2>&1
exit /b %errorlevel%
