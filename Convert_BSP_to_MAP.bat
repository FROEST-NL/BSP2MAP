@echo off
rem Drag one or more .bsp files (from an extracted .pk3, from the "maps"
rem folder) onto this .bat file. Each .bsp gets decompiled to a .map you
rem can open and edit in GtkRadiant / NetRadiant-custom. q3map2 always
rem writes its result right next to the source .bsp, as "name_converted.map".

set "Q3MAP2=C:\Path\To\netradiant-custom\q3map2.exe"
rem Set to "ja" for Jedi Academy, "jk2" for Jedi Outcast - they're similar
rem but not identical BSP formats, using the wrong one produces broken
rem geometry/textures.
set "GAME=ja"
rem Set to 1 = skip texture alignment reconstruction (faster, uglier UVs).
set "FAST=0"
rem Set to 1 = try to read broken/unsupported BSPs too (q3map2 may crash).
set "FORCE=0"
set "FASTFLAG="
if "%FAST%"=="1" set "FASTFLAG=-fast"
set "FORCEFLAG="
if "%FORCE%"=="1" set "FORCEFLAG=-force"

if not exist "%Q3MAP2%" (
    echo Can't find q3map2.exe at: %Q3MAP2%
    echo Fix the Q3MAP2 path in this .bat file - it ships with GtkRadiant or NetRadiant-custom.
    pause
    exit /b 1
)

if "%~1"=="" (
    echo Drag one or more .bsp files onto this .bat file.
    pause
    exit /b 1
)

for %%F in (%*) do (
    echo.
    echo === %%~nxF ===
    "%Q3MAP2%" -game %GAME% %FASTFLAG% %FORCEFLAG% -convert -format map "%%~F"
)

echo.
echo Done. Each .map landed next to its .bsp, named "name_converted.map".
echo Press any key to close this window.
pause >nul
