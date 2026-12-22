@echo off
rem Double-click to update CloseDesk to the newest version. Your mail and settings are kept, and the files
rem it replaces are put in .previous. Then double-click CloseDesk as usual.
rem This file is replaced by the update too, so the update is one block, read whole before it starts. CloseDesk.bat is
rem named by its whole path and goes into its folder itself (a folder on a network share too, which cmd can't be in).
if not exist "%~dp0CloseDesk.bat" goto :alone
rem Through a variable: written out after call, a % or ^ in the folder's name would be lost.
set "CLOSEDESK_BAT=%~dp0CloseDesk.bat"
(
  call "%%CLOSEDESK_BAT%%" --update
  exit /b
)
rem Outside any block: an exit code given inside one can get lost on the way out.
:alone
echo CloseDesk's other files aren't beside this one.
echo If you opened it inside the ZIP it was downloaded in: right-click the ZIP, choose Extract All, then open it
echo from the extracted folder. If you moved this file, put it back in CloseDesk's folder.
echo.
pause
exit /b 1
