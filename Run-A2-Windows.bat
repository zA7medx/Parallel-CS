@echo off
rem Assignment 2: runs every experiment (races 1, 2, 3; critical, atomic, lock, reduction; 1-8 threads). About 15 minutes.
rem Needs Python 3 (python.org). Close other programs and plug in the charger first.
rem At the end it zips the results, copies the CPU summary (run_a2.py) for the hub form, and opens the zip folder and the hub form.
cd /d "%~dp0"
where python >nul 2>nul || (echo Python 3 is not installed. Get it from python.org and tick "Add python.exe to PATH". & pause & exit /b 1)
set /p MEMBER=Type your name (English, no spaces) and press Enter:
python "%~dp0tools\run_a2.py" --bin "%~dp0bin\windows-x64" --out "%~dp0results-a2\%MEMBER%"
if errorlevel 1 (echo. & echo The run stopped with an error. Send a screenshot of this window to the leader. & pause & exit /b 1)
powershell -NoProfile -Command "$d='%~dp0results-a2\%MEMBER%'; Compress-Archive -Path $d -DestinationPath ($d+'.zip') -Force"
echo.
echo ================================================================
echo  Done. Two steps left (5 minutes):
echo   1) DRIVE: upload  results-a2\%MEMBER%.zip  to the results folder
echo      (the zip folder and the Drive folder open now)
echo   2) SITE: the "A2 kit result" form opens now. Choose your name, paste (Ctrl+V)
echo      into "Kit summary" (the fields fill themselves), tick "I uploaded", Save kit result.
echo   Also fill your A2 form on the hub (tab "A2 now") if you have not yet.
echo ================================================================
explorer /select,"%~dp0results-a2\%MEMBER%.zip"
start "" "https://drive.google.com/drive/folders/1dDLe6DLR68CJbNULgFoq2-4xR-ZIZb7F?usp=sharing"
pause
