@echo off
rem Stage 3: the final benchmark kit (strong and weak scaling, synchronisation, false sharing, loop schedules). About 3 to 8 minutes.
rem Needs Python 3.8 or newer (python.org). Close other programs and plug in the charger first.
rem At the end it zips the results, copies the summary (run_s3.py does that) and opens the zip folder, the Drive results folder
rem and the hub form (A3 + S3 now, S3 kit result). The Arabic line is printed by Python from escapes, so this file stays ASCII.
cd /d "%~dp0"
if not exist "%~dp0bin\windows-x64\nbody-omp.exe" (echo The kit is not extracted. Close this window, right-click nbody-s3-kit.zip, choose Extract All, then double-click Run-S3-Windows.bat inside the extracted folder. & pause & exit /b 1)
if not exist "%~dp0tools\run_s3.py" (echo The kit is not extracted. Close this window, right-click nbody-s3-kit.zip, choose Extract All, then double-click Run-S3-Windows.bat inside the extracted folder. & pause & exit /b 1)
rem Python: "python" first; then the py launcher (python.org installs it even when "Add python.exe to PATH" was not ticked).
rem The test runs Python, so the Microsoft Store placeholder (which only opens the Store) does not count as Python.
set "PY="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=python"
if not defined PY (py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=py -3")
if not defined PY (echo Python 3.8 or newer is needed. Get it from python.org, tick "Add python.exe to PATH" in the installer, then run this again. & pause & exit /b 1)
echo Stage 3 kit: about 3 to 8 minutes. Plug in the charger, close other programs, and do not use the computer while it runs.
:askname
set "MEMBER="
set /p "MEMBER=Type your name (English, no spaces) and press Enter: "
if not defined MEMBER goto askname
set "MEMBER=%MEMBER: =%"
if not defined MEMBER goto askname
%PY% "%~dp0tools\run_s3.py" --bin "%~dp0bin\windows-x64" --out "%~dp0results-s3\%MEMBER%"
if errorlevel 1 (echo. & echo The run stopped with an error. Send a screenshot of this window to the leader. & pause & exit /b 1)
set "S3DIR=%~dp0results-s3\%MEMBER%"
powershell -NoProfile -Command "Compress-Archive -LiteralPath $env:S3DIR -DestinationPath ($env:S3DIR + '.zip') -Force"
if not exist "%~dp0results-s3\%MEMBER%.zip" echo The zip was not made: right-click the folder results-s3\%MEMBER%, Send to, Compressed folder, and upload that zip.
echo.
echo ================================================================
echo  Done. Two steps left (about 2 minutes), by Thu 10 Dec, 10 pm:
echo   1) HUB: the S3 kit result form opens now (tab A3 + S3 now).
echo      Choose your name, click in the Summary box and paste (Ctrl+V):
echo      the summary is already copied. Press Save my result.
echo   2) DRIVE: upload  results-s3\%MEMBER%.zip  to the results folder
echo      (the zip folder and the Drive folder open now), then tick
echo      I also uploaded the zip to the Drive folder  on the hub.
echo  Paste is empty? Open results-s3\%MEMBER%\summary.txt, Ctrl+A, Ctrl+C.
%PY% -c "print('\u0628\u0627\u0644\u0639\u0631\u0628\u064a: \u0627\u0644\u0645\u0644\u062e\u0635 \u0645\u0646\u0633\u0648\u062e\u060c \u0627\u0644\u0635\u0642\u0647 \u0641\u064a \u0627\u0644\u0645\u0648\u0642\u0639 \u0648\u0627\u0636\u063a\u0637 Save my result\u060c \u0648\u0627\u0631\u0641\u0639 \u0645\u0644\u0641 \u0627\u0644\u0640 zip \u0641\u064a \u0627\u0644\u062f\u0631\u0627\u064a\u0641 \u0642\u0628\u0644 \u0627\u0644\u062e\u0645\u064a\u0633 10 \u062f\u064a\u0633\u0645\u0628\u0631 \u0627\u0644\u0633\u0627\u0639\u0629 10 \u0628\u0627\u0644\u0644\u064a\u0644.')" 2>nul
echo ================================================================
explorer /select,"%~dp0results-s3\%MEMBER%.zip"
pause
