Option Explicit
Dim fso, shell, root, pythonw, pythonExe, batPath, f
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = root
pythonw = root & "\.venv\Scripts\pythonw.exe"
pythonExe = root & "\.venv\Scripts\python.exe"
If fso.FileExists(pythonw) Then
    shell.Run """" & pythonw & """ -m app.main", 0, False
ElseIf fso.FileExists(pythonExe) Then
    shell.Run """" & pythonExe & """ -m app.main", 0, False
Else
    batPath = ""
    For Each f In fso.GetFolder(root).Files
        If LCase(fso.GetExtensionName(f.Name)) = "bat" Then batPath = f.Path
    Next
    If batPath <> "" Then shell.Run "cmd /c """ & batPath & """ --hidden-setup", 0, False
End If
