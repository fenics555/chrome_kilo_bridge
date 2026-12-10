@echo off
rem chrome_kilo_bridge: regular Chrome main profile with CDP port 9222.
rem Works only when NO existing Chrome instance is running on the main profile
rem (Chrome attaches flags only at fresh start, one instance per user-data-dir).
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="C:\Users\User\AppData\Local\Google\Chrome\User Data" --restore-last-session
