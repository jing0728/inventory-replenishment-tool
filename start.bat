@echo off
echo Installing dependencies...
pip install flask openpyxl -q
echo.
echo Starting Inventory Replenishment Tool...
echo Open your browser to: http://localhost:5000
echo Press Ctrl+C to stop.
echo.
python app.py
pause
