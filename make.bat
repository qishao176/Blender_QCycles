@echo off
REM The default QCycles build updates build/bin/Release inside this checkout.
REM This is for users who like to configure & build Blender with a single command.
setlocal EnableDelayedExpansion
setlocal ENABLEEXTENSIONS
set BLENDER_DIR=%~dp0

call "%BLENDER_DIR%\build_files\windows\reset_variables.cmd"

call "%BLENDER_DIR%\build_files\windows\check_spaces_in_path.cmd"
if errorlevel 1 goto EOF

call "%BLENDER_DIR%\build_files\windows\parse_arguments.cmd" %*
if errorlevel 1 goto EOF

call "%BLENDER_DIR%\build_files\windows\find_dependencies.cmd"
if errorlevel 1 goto EOF

REM if it is one of the convenience targets and BLENDER_BIN is set
REM skip compiler detection
if "%ICONS%%ICONS_GEOM%%DOC_PY%" == "1" (
	if EXIST "%BLENDER_BIN%" (
		goto convenience_targets
	)
)

if "%BUILD_SHOW_HASHES%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\show_hashes.cmd"
	goto EOF
)

if "%SHOW_HELP%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\show_help.cmd"
	goto EOF
)

if "%FORMAT%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\format.cmd"
	goto EOF
)

if "%LICENSE%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\license.cmd"
	goto EOF
)

call "%BLENDER_DIR%\build_files\windows\detect_architecture.cmd"
if errorlevel 1 goto EOF

REM Only compatible x64 VS 2022 configurations share the branch-local release tree.
if /I "%BUILD_ARCH%" == "x64" if "%TARGET%%BUILD_WITH_NINJA%%BUILD_DIR_OVERRRIDE%%BUILD_CMAKE_ARGS%%WITH_CLANG%%WITH_ASAN%" == "" (
	if "%BUILD_VS_YEAR%" == "" set BUILD_VS_YEAR=2022
	if "!BUILD_VS_YEAR!" == "2022" set "BUILD_DIR_OVERRRIDE=%BLENDER_DIR%build"
)

REM Enforce the default compiler to be clang on ARM64
if "%BUILD_ARCH%" == "arm64" (
	if not "%WITH_CLANG%" == "1" (
		if "%WITH_MSVC%" == "1" (
			echo WARNING, MSVC compilation on Windows ARM64 is unsupported, and errors may occur.
		) else (
			echo Windows ARM64 builds with clang by default, enabling. If you wish to use MSVC ^(unsupported^), please use the msvc switch.
			set WITH_CLANG=1
		)
	)
)

if "%BUILD_VS_YEAR%" == "" (
	call "%BLENDER_DIR%\build_files\windows\autodetect_msvc.cmd"
	if errorlevel 1 (
		echo Visual Studio not found ^(try with the 'verbose' switch for more information^)
		goto EOF
	)
) else (
	call "%BLENDER_DIR%\build_files\windows\detect_msvc%BUILD_VS_YEAR%.cmd"
	if errorlevel 1 (
		echo Visual Studio %BUILD_VS_YEAR% not found ^(try with the 'verbose' switch for more information^)
		goto EOF
	)
)

if "%BUILD_VS_YEAR%"=="2026" (
	set VS_SLN_EXT=slnx
) else (
	set VS_SLN_EXT=sln
)

if "%BUILD_UPDATE%" == "1" (
	REM First see if the SVN libs are there and check them out if they are not.
	call "%BLENDER_DIR%\build_files\windows\check_libraries.cmd"
	if errorlevel 1 goto EOF
	if "%BUILD_UPDATE_SVN%" == "1" (
		REM Then update SVN platform libraries, since updating python while python is
		REM running tends to be problematic. The python script that update_sources
		REM calls later on may still try to switch branches and run into trouble,
		REM but for *most* people this will side step the problem.
		call "%BLENDER_DIR%\build_files\windows\lib_update.cmd"
	)
	REM Finally call the python script shared between all platforms that updates git
	REM and does any other SVN work like update the tests or branch switches
	REM if required.
	call "%BLENDER_DIR%\build_files\windows\update_sources.cmd"
	goto EOF
)

call "%BLENDER_DIR%\build_files\windows\set_build_dir.cmd"

:convenience_targets

if "%ICONS_GEOM%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\icons_geom.cmd"
	goto EOF
)

if "%DOC_PY%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\doc_py.cmd"
	goto EOF
)

if "%CMAKE%" == "" (
	echo Cmake not found in path, required for building, exiting...
	exit /b 1
)

if "%WITH_CLANG%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\find_llvm.cmd"
	if errorlevel 1 (
		echo LLVM/Clang not found ^(try with the 'verbose' switch for more information^)
		goto EOF
	)
)

echo Building blender with VS%BUILD_VS_YEAR% for %BUILD_ARCH% in %BUILD_DIR%

call "%BLENDER_DIR%\build_files\windows\check_libraries.cmd"
if errorlevel 1 goto EOF

if "%TEST%" == "1" (
	call "%BLENDER_DIR%\build_files\windows\test.cmd"
	goto EOF
)

REM A normal optimized build is not a distribution build.
if "%TARGET%" == "" (
	if /I "%BUILD_ARCH%" == "x64" (
		set BUILD_CMAKE_ARGS=%BUILD_CMAKE_ARGS% -DQCYCLES_RELEASE_KERNELS=OFF -C"%BLENDER_DIR%\build_files\cmake\config\blender_gz_windows.cmake"
	) else (
		set BUILD_CMAKE_ARGS=%BUILD_CMAKE_ARGS% -C"%BLENDER_DIR%\build_files\cmake\config\blender_gz_dlss.cmake"
	)
	set MUST_CONFIGURE=1
)
if /I "%BUILD_ARCH%" == "x64" for %%T in (Full Release) do if /I "%TARGET%" == "%%T" (
	set BUILD_CMAKE_ARGS=!BUILD_CMAKE_ARGS! -DQCYCLES_RELEASE_KERNELS=ON -C"%BLENDER_DIR%\build_files\cmake\config\blender_gz_windows.cmake"
	set MUST_CONFIGURE=1
)

if "%BUILD_WITH_NINJA%" == "" (
	call "%BLENDER_DIR%\build_files\windows\configure_msbuild.cmd"
	if errorlevel 1 goto EOF

	call "%BLENDER_DIR%\build_files\windows\build_msbuild.cmd"
	if errorlevel 1 goto EOF
) else (
	call "%BLENDER_DIR%\build_files\windows\configure_ninja.cmd"
	if errorlevel 1 goto EOF

	call "%BLENDER_DIR%\build_files\windows\build_ninja.cmd"
	if errorlevel 1 goto EOF
)

:EOF
if errorlevel 1 exit /b %errorlevel%
