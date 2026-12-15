Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
serverScript = baseDir & "\server.py"
shell.CurrentDirectory = baseDir

' Ensure UTF-8 I/O on Chinese Windows locales
Set env = shell.Environment("PROCESS")
env("PYTHONUTF8") = "1"

launched = False
candidates = Array("pythonw.exe", "pyw.exe", "python.exe", "py.exe")
For Each pyExe In candidates
    On Error Resume Next
    Err.Clear
    If InStr(LCase(pyExe), "w.exe") > 0 Then
        shell.Run pyExe & " """ & serverScript & """", 0, False
    Else
        shell.Run pyExe & " """ & serverScript & """", 0, False
    End If
    If Err.Number = 0 Then
        launched = True
        On Error GoTo 0
        Exit For
    End If
    On Error GoTo 0
Next

If Not launched Then
    MsgBox "未检测到 Python 3.11+ 运行环境。" & vbCrLf & vbCrLf & "请先安装 Python 3.11 或更高版本（勾选 Add Python to PATH），然后再双击启动 Codex Switch Studio。", vbExclamation, "Codex Switch Studio"
End If
