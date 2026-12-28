Option Explicit
Dim shell, fso, scriptDir, appScript
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
appScript = scriptDir & "\PiScaleMC.pyw"
shell.Run "pyw -3 """ & appScript & """", 0, False
