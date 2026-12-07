@REM Go to the project directory 
cd C:\00_dev\unity\etc\dtools_extract\

@REM Run the pipeline app from the environment 
.venv\Scripts\python.exe extract.py all --include-imported --no-mark-imported --limit 5

