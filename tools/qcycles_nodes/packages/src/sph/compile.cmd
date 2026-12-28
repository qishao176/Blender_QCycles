@echo off
setlocal
cd /d "%~dp0"
set TEMP=%CD%
set TMP=%CD%
if not defined VSCMD_VER call "C:\Program Files\Microsoft Visual Studio\2022\Professional\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 -no_logo || exit /b 1
cl /nologo /MD /std:c++17 /O2 /openmp /EHsc /DNDEBUG /DWIN32 /utf-8 /DUSE_CompactNSearch /DEIGEN_DISABLE_UNALIGNED_ARRAY_ASSERT /D_SILENCE_CXX17_ITERATOR_BASE_CLASS_DEPRECATION_WARNING /I upstream /I upstream\extern\eigen /I b\extern\install\GenericParameters\include /I b\extern\install\NeighborhoodSearch\include /I b\extern\install\Discregrid\include worker.cc /Fe:worker.exe /link /LIBPATH:b\lib SPlisHSPlasH.lib Utilities.lib MD5.lib tinyexpr.lib partio.lib zlib.lib b\extern\install\NeighborhoodSearch\lib\CompactNSearch.lib b\extern\install\Discregrid\lib\Discregrid.lib > worker.log 2>&1 || exit /b 1
dumpbin /dependents worker.exe > dlls.log
worker.exe --check > check.log
exit /b %errorlevel%
