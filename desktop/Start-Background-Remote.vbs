Option Explicit
Dim shell, fso, scriptDir, bgScript
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
bgScript = scriptDir & "\background_remote.py"
shell.Run "pyw -3 """ & bgScript & """ start", 0, False
