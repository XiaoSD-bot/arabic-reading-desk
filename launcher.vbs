Option Explicit

Dim shell, fso, project, pythonw, app
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

project = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = project & "\.venv\Scripts\pythonw.exe"
app = project & "\app.py"

shell.CurrentDirectory = project
shell.Environment("Process").Item("PYTHONUTF8") = "1"
shell.Environment("Process").Item("PYTHONIOENCODING") = "utf-8"
shell.Run """" & pythonw & """ """ & app & """", 0, False
