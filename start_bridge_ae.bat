@echo off
rem Start the Video Agent Bridge for After Effects too (0.9): start_bridge.bat, and the After Effects plugin loaded
rem into After Effects (Beta) 27.1 every time it starts. Use it in place of start_bridge.bat, not beside it.
call "%~dp0start_bridge.bat" --load-ae
