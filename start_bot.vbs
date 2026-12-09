Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "D:\cinepulse-bot"
WshShell.Run "cmd /c ""D:\cinepulse-bot\.venv\Scripts\python.exe"" ""D:\cinepulse-bot\main.py"" >> ""D:\cinepulse-bot\bot.log"" 2>&1", 0, False