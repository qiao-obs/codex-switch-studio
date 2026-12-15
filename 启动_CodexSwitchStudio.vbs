' Codex Switch Studio - Zero-Console-Flash Silent Launcher (Pure ASCII for all Windows locales)
Option Explicit

Dim fso, shell, baseDir, serverScript, env, candidates, pyExe, launched
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
serverScript = baseDir & "\server.py"
shell.CurrentDirectory = baseDir

Set env = shell.Environment("PROCESS")
env("PYTHONUTF8") = "1"

launched = False
candidates = Array("pythonw.exe", "pyw.exe", "python.exe", "py.exe")
For Each pyExe In candidates
    On Error Resume Next
    Err.Clear
    shell.Run pyExe & " """ & serverScript & """", 0, False
    If Err.Number = 0 Then
        launched = True
        On Error GoTo 0
        Exit For
    End If
    On Error GoTo 0
Next

If Not launched Then
    MsgBox "Python 3.11+ was not found on PATH." & vbCrLf & vbCrLf & _
           "Please install Python 3.11+ (with 'Add Python to PATH' checked) and launch Codex Switch Studio again.", _
           vbExclamation, "Codex Switch Studio"
End If
