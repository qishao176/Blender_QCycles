@echo off
setlocal
call "C:\Program Files\Microsoft Visual Studio\2022\Professional\Common7\Tools\VsDevCmd.bat" -no_logo -arch=amd64
if errorlevel 1 exit /b 1
set "CUDA=C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.9"
set "OUT=%~dp0..\..\..\build\validation\sparse_vc\activity"
set "EXTRA="
if /i "%~1"=="glass" (
  set "OUT=%~dp0..\..\..\build\validation\sparse_vc\glass_activity"
  set "EXTRA=/DGLASS_STAGES"
)
if not exist "%OUT%" mkdir "%OUT%"
cd /d "%OUT%" || exit /b 1
cl /nologo /MD /EHsc /std:c++17 /O2 /LD %EXTRA% /I"%CUDA%\include" /I"%CUDA%\extras\CUPTI\include" "%~dp0gpu_activity.cpp" /link /LIBPATH:"%CUDA%\extras\CUPTI\lib64" cupti.lib /out:gpu_activity.dll
exit /b %errorlevel%
