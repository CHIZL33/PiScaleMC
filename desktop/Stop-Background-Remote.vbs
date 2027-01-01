Option Explicit
Dim shell, fso, scriptDir, bgScript
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
bgScript = scriptDir & "\background_remote.py"

shell.Run "pyw -3 """ & bgScript & """ stop", 0, True
MsgBox "PiScaleMC Background Phone Remote and any managed server have been stopped.", 64, "PiScaleMC Background Remote"
