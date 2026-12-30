@echo off
rem Double-click to read the drop folder, let the local model read, write today's digest,
rem and open the dashboard.
rem
rem The first run sets everything up, and every start checks the set-up and puts right what isn't (after an
rem update, a moved or replaced folder, a Python that went away).
rem
rem Python 3.11 or newer is the one thing CloseDesk needs on the computer. The Python that is there is used;
rem none is ever installed unasked. Where there is none, CloseDesk says so and how to get it.
rem
rem   CloseDesk.bat               start CloseDesk
rem   CloseDesk.bat --check       say what is and isn't in order, without starting it
rem   CloseDesk.bat --update      fetch the newest CloseDesk (mail and settings are kept)
rem   CloseDesk.bat --shortcut    add the CloseDesk shortcut (Desktop and Start menu) again
rem   CloseDesk.bat --get-python  only when asked: download a Python for CloseDesk alone into your user
rem                               folder (no admin rights; nothing is installed on the computer), and use it
setlocal EnableExtensions
rem Into CloseDesk's folder. With pushd, not cd: cmd can't work in a folder on a network share (\\server\share, which
rem is how Windows names a mapped drive such as H: to CloseDesk's shortcut and window), and pushd lends it a drive
rem letter meanwhile. Every way out of this file gives the letter back (popd).
pushd "%~dp0"

rem Opened inside the downloaded ZIP, this file is alone: File Explorer takes only it out. An older CloseDesk's update,
rem stopped half way, can have left no scripts here either: they go back from .previous, with the word on which version
rem this is, so that the update isn't taken for done.
if exist "scripts\launch.py" goto :have_files
if not exist ".previous\scripts\launch.py" goto :no_files
xcopy ".previous\scripts" "scripts" /e /i /q /y /h /r >nul 2>&1
if exist ".previous\.git_archival.txt" copy /y ".previous\.git_archival.txt" ".git_archival.txt" >nul 2>&1
if not exist "scripts\launch.py" goto :no_files
:have_files

rem Where --get-python keeps the one tool it downloads (uv, which fetches Python): in your own folder.
set "TOOLS=%LOCALAPPDATA%\CloseDesk"
set "UV="
set "PY="
set /a TRIES=0
rem Windows' Python install manager downloads a Python by itself when asked to run one and it has none: not unasked here.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"

rem --get-python is for this file, not for CloseDesk: it comes first on the line when used. Asked for, the
rem environment is made again, with the downloaded Python.
set "GETPY="
if /i "%~1"=="--get-python" set "GETPY=1"

rem A --get-python closed half way left the set-up there was beside its own: it goes back.
if not exist ".venv\Scripts\python.exe" if exist ".venv-before\Scripts\python.exe" if exist ".venv" rmdir /s /q ".venv"
if not exist ".venv" if exist ".venv-before" ren ".venv-before" ".venv" >nul 2>&1

:again
set /a TRIES+=1
if %TRIES% GTR 3 goto :gave_up
set "PY="
if defined GETPY goto :get_python
if exist ".venv\Scripts\python.exe" call :try ".venv\Scripts\python.exe"
if defined PY goto :start

rem No environment, or one whose Python is gone (it was removed, upgraded, or made on another computer).
call :find_python
if not defined PY goto :no_python
if not exist ".venv" goto :start
rem In a folder two people can write in, it can be the other one's, whose Python this one can't run.
call %PY% scripts\launch.py --whose-environment
if "%ERRORLEVEL%"=="78" goto :another_persons
set "CLOSEDESK_AGAIN=1"
rmdir /s /q ".venv" >nul 2>&1
goto :start

:get_python
call :managed
if defined PY goto :start
if defined THEIRS goto :another_persons
echo.
if defined BUSY echo Close CloseDesk first: it is open, and its set-up can't be replaced meanwhile.
if defined BUSY goto :get_failed
echo The download didn't work. Check the internet connection, and that the disk isn't full, then try again.
:get_failed
echo Nothing was changed.
pause
popd
exit /b 1

rem launch.py said whose set-up it is.
:another_persons
echo.
pause
popd
exit /b 1

:start
if defined UV set "CLOSEDESK_UV=%UV%"
if defined GETPY goto :start_plain
rem An update replaces this file while it runs, so that one is run from a block read whole beforehand. With
rem call, a Python that is a .bat file comes back here too. (In a block, the exit code is kept with call set and
rem given back after popd as a number: a bare exit /b gives cmd /c the last command's own code, not this one. The
rem block was read before CODE was set, so it is read with delayed expansion.)
if /i "%~1"=="--update" (
  call %PY% scripts\launch.py %*
  call set "CODE=%%ERRORLEVEL%%"
  echo.
  pause
  popd
  setlocal EnableDelayedExpansion
  exit /b !CODE!
)
call %PY% scripts\launch.py %*
goto :ran

rem After --get-python: the rest of the line is passed on, without it.
:start_plain
if /i "%~2"=="--update" (
  call %PY% scripts\launch.py %2 %3 %4 %5 %6 %7 %8 %9
  call set "CODE=%%ERRORLEVEL%%"
  echo.
  pause
  popd
  setlocal EnableDelayedExpansion
  exit /b !CODE!
)
call %PY% scripts\launch.py %2 %3 %4 %5 %6 %7 %8 %9

:ran
set "CODE=%ERRORLEVEL%"
if "%CODE%"=="0" (popd & exit /b 0)
if "%CODE%"=="130" (popd & exit /b 0)
rem 75: Settings' Update button. CloseDesk stopped so that its newest version can be fetched and started.
if "%CODE%"=="75" goto :update_and_reopen
rem 76: launch.py says the environment is beyond repair; it is made again, once.
if "%CODE%"=="76" set "CLOSEDESK_REBUILT=1"
if "%CODE%"=="76" goto :remake
rem 77: an update runs in this folder now; launch.py said so, and nothing was started.
if "%CODE%"=="77" goto :updating
rem 79: launch.py said what stands in the way and what to do about it; an update wouldn't help.
if "%CODE%"=="79" goto :said
goto :fail

:remake
if exist ".venv" rmdir /s /q ".venv" >nul 2>&1
goto :again

rem Settings' Update button: fetch the newest CloseDesk (mail and settings are kept), then start the new one.
rem The update replaces this file while it runs, and cmd reads a .bat from the disk as it goes, so the update
rem and the start of the new file are one block, read whole before it runs. The environment is there now and
rem stays, so the new start is without --get-python. The page that asked for the update is still open and
rem reloads itself, so no second one is opened (CLOSEDESK_REOPEN). The new file goes into the folder itself (popd
rem first: it lends itself a drive letter of its own where it needs one).
:update_and_reopen
if exist ".venv\Scripts\python.exe" set PY=".venv\Scripts\python.exe"
set "CLOSEDESK_REOPEN=1"
echo.
rem This file's own name, for call: call reads its line a second time, and a name written out there lost a % or ^ in the
rem folder's. From a variable (%%...%%) it is kept.
set "CLOSEDESK_BAT=%~f0"
if defined GETPY (
  call %PY% scripts\launch.py --update
  popd
  call "%%CLOSEDESK_BAT%%" %2 %3 %4 %5 %6 %7 %8 %9
  exit /b
)
(
  call %PY% scripts\launch.py --update
  popd
  call "%%CLOSEDESK_BAT%%" %*
  exit /b
)

rem Sets PY to the command given when it is a Python 3.11 or newer that runs. (The "python" Windows offers
rem before one is installed only points at the Store; it fails this, and nothing opens.) Only an exit of exactly 0
rem counts: the "py" of Windows' Python install manager ends below 0 for a version it hasn't got ("No runtime
rem installed that matches 3.12"). A name (py, python) is run with call, so one that is a .bat file (pyenv-win's)
rem comes back here; a path to an .exe is run as it is, so a % or ^ in it is kept.
:try
if defined PY exit /b 0
set "RUNPY=call"
if /i "%~x1"==".exe" set "RUNPY="
%RUNPY% %* -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" set PY=%*
exit /b 0

rem A Python 3.11 or newer already on this computer.
:find_python
set "PY="
if defined CLOSEDESK_PYTHON call :try "%CLOSEDESK_PYTHON%"
call :try py -3.12
call :try py -3.11
call :try py -3.13
call :try py -3.14
call :try py -3
call :try python
call :try python3
exit /b 0

rem uv: already installed, already fetched, or fetched now from its GitHub releases (one file, no installer).
:get_uv
set "UV="
for %%I in (uv.exe) do if not "%%~$PATH:I"=="" set "UV=%%~$PATH:I"
if defined UV exit /b 0
if exist "%TOOLS%\uv.exe" set "UV=%TOOLS%\uv.exe"
if defined UV exit /b 0
where curl >nul 2>&1 || exit /b 0
where tar >nul 2>&1 || exit /b 0
set "ASSET=uv-x86_64-pc-windows-msvc"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "ASSET=uv-aarch64-pc-windows-msvc"
set "UVURL=https://github.com/astral-sh/uv/releases/latest/download"
if defined CLOSEDESK_UV_URL set "UVURL=%CLOSEDESK_UV_URL%"
set "TMPUV=%TEMP%\closedesk-uv-%RANDOM%"
mkdir "%TMPUV%" >nul 2>&1
curl -fsSL --retry 2 -o "%TMPUV%\uv.zip" "%UVURL%/%ASSET%.zip" >nul 2>&1
if exist "%TMPUV%\uv.zip" tar -xf "%TMPUV%\uv.zip" -C "%TMPUV%" >nul 2>&1
if not exist "%TOOLS%" mkdir "%TOOLS%" >nul 2>&1
if exist "%TMPUV%\uv.exe" move /y "%TMPUV%\uv.exe" "%TOOLS%\uv.exe" >nul 2>&1
if exist "%TMPUV%\%ASSET%\uv.exe" move /y "%TMPUV%\%ASSET%\uv.exe" "%TOOLS%\uv.exe" >nul 2>&1
rmdir /s /q "%TMPUV%" >nul 2>&1
if exist "%TOOLS%\uv.exe" set "UV=%TOOLS%\uv.exe"
exit /b 0

rem --get-python: a Python for CloseDesk alone, in your user folder. Nothing is installed on the computer and
rem no rights are asked. Never done unasked.
:managed
set "PY="
set "BUSY="
set "THEIRS="
rem The environment there is isn't replaced under a CloseDesk that runs from it.
if exist ".venv\Scripts\python.exe" ".venv\Scripts\python.exe" -c "import sys; from controller_inbox import doctor; sys.exit(3 if doctor.open_here() else 0)" >nul 2>&1
if exist ".venv\Scripts\python.exe" if "%ERRORLEVEL%"=="3" set "BUSY=1"
if defined BUSY exit /b 0
call :get_uv
if not defined UV exit /b 0
echo Downloading a Python for CloseDesk into your user folder, no admin rights needed. This takes a minute...
rem The computer's own certificates, so a company proxy's is trusted as it is by the browser.
set "UV_SYSTEM_CERTS=1"
set "UV_NATIVE_TLS=1"
set "UV_PYTHON_PREFERENCE=only-managed"
rem One elsewhere first: it fetches all that is needed, so a download that fails leaves the environment there is.
set "TMPENV=%TEMP%\closedesk-env-%RANDOM%"
"%UV%" venv --quiet --seed --python 3.12 "%TMPENV%" >nul 2>&1
if exist "%TMPENV%\Scripts\python.exe" call :try "%TMPENV%\Scripts\python.exe"
rem Another person's set-up isn't replaced, even when asked for a Python.
if defined PY if exist ".venv" "%TMPENV%\Scripts\python.exe" scripts\launch.py --whose-environment
if defined PY if exist ".venv" if "%ERRORLEVEL%"=="78" set "THEIRS=1"
if defined THEIRS set "PY="
if exist "%TMPENV%" rmdir /s /q "%TMPENV%"
if not defined PY exit /b 0
set "PY="
rem The one there is steps aside until the new one is made (a full disk can stop it), and comes back if it isn't.
if exist ".venv-before" rmdir /s /q ".venv-before"
if exist ".venv" ren ".venv" ".venv-before" >nul 2>&1
if exist ".venv" set "BUSY=1"
if exist ".venv" exit /b 0
"%UV%" venv --quiet --seed --python 3.12 .venv >nul 2>&1
set "UV_PYTHON_PREFERENCE="
if exist ".venv\Scripts\python.exe" call :try ".venv\Scripts\python.exe"
if not defined PY if exist ".venv" rmdir /s /q ".venv"
if not defined PY if exist ".venv-before" ren ".venv-before" ".venv" >nul 2>&1
if defined PY if exist ".venv-before" rmdir /s /q ".venv-before"
exit /b 0

:no_python
echo.
echo CloseDesk needs Python 3.11 or newer (3.12 is the best choice), and this computer has none it can use.
echo.
echo Install Python from https://www.python.org/downloads/release/python-31210/ and tick "Add python.exe to PATH".
echo "Install for me only" needs no admin rights. Then double-click CloseDesk again.
echo.
echo If you can't install it, CloseDesk can download a copy of Python for itself into your own folder instead,
echo with nothing installed on the computer. For that, press Y. To close, press N.
rem choice takes one key and nothing else. With no window to answer in it fails, and nothing is downloaded.
choice /c YN /n >nul 2>&1
if "%ERRORLEVEL%"=="1" goto :asked_for_python
rem Not answered at all (choice is blocked, say): the window stays, so that the message can be read.
if not "%ERRORLEVEL%"=="2" pause
popd
exit /b 1

rem Asked for just now: this file again with --get-python, in one block read whole beforehand (as after an update).
:asked_for_python
set "CLOSEDESK_BAT=%~f0"
popd
(
  call "%%CLOSEDESK_BAT%%" --get-python %*
  exit /b
)

:no_files
echo.
echo CloseDesk's other files aren't beside this one.
echo If you opened it inside the ZIP it was downloaded in: right-click the ZIP, choose Extract All, then open CloseDesk
echo from the extracted folder. If you moved this file, put it back in CloseDesk's folder.
echo.
pause
popd
exit /b 1

:gave_up
echo.
echo CloseDesk couldn't finish setting up. Double-click CloseDesk-Update.bat in this folder, then open CloseDesk again.
pause
popd
exit /b 1

:fail
echo.
echo CloseDesk stopped. The message above says why.
if not "%~1"=="" goto :fail_end
rem Not where the folder takes no files (said above): an update couldn't write there either.
( type nul > ".closedesk-write-test" ) >nul 2>&1
if not exist ".closedesk-write-test" goto :fail_end
del ".closedesk-write-test" >nul 2>&1
echo If opening it again doesn't help, double-click CloseDesk-Update.bat in this folder: it gets the newest version,
echo and your mail and settings are kept.
:fail_end
pause
popd
exit /b 1

:said
echo.
echo CloseDesk stopped. The message above says what to do.
pause
popd
exit /b 1

:updating
echo.
pause
popd
exit /b 77
